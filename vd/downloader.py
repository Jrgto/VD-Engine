"""Descarga genérica de video/audio mediante yt-dlp.

Todo lo que construye opciones de yt-dlp son funciones puras para poder
probarlas sin red. La interacción con el usuario vive en `prompt_download`.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yt_dlp
from yt_dlp.utils import DownloadError

from .config import DOWNLOADS_DIR, ensure_dirs
from .cookies import cookie_preset_for_url, prompt_cookie_file
from .history import record_download, resolve_media_file
from .metadata import embed_if_supported
from .models import (
    SubtitleChoice,
    SubtitleOptions,
    automatic_subtitle_languages,
    manual_subtitle_languages,
    normalize_subtitle_tracks,
    subtitle_format_value,
    subtitle_languages,
)
from .util import (
    format_duration,
    format_size,
    max_filename_length,
    sanitize_filename,
    unique_path,
    ytdlp_trim_length,
)

GENERIC_TEMPLATE = "%(title)s - %(uploader)s.%(ext)s"
ARCHIVE_FILENAME = ".vd-archive.txt"

if TYPE_CHECKING:
    from .sites.registry import SiteRegistry


def _default_site_registry() -> SiteRegistry:
    """Registro por defecto para llamadas históricas sin inyección explícita."""
    from .site_setup import build_site_registry

    return build_site_registry()


def archive_path(downloads_dir: Path | str = DOWNLOADS_DIR) -> Path:
    """Archivo de descargas de yt-dlp dentro de la carpeta de salida.

    Guarda los identificadores ya descargados para que una lista o un canal
    solo baje lo nuevo. Se mantiene junto a los archivos para que cada carpeta
    tenga su propio historial.
    """
    return Path(downloads_dir).expanduser() / ARCHIVE_FILENAME


def output_template(stem: str) -> str:
    """Plantilla de yt-dlp para un nombre ya saneado.

    El nombre se inserta literalmente, así que los `%` del título deben
    escaparse para que yt-dlp no los interprete como campos de plantilla.
    """
    return f"{stem.replace('%', '%%')}.%(ext)s"


def retry_delay(*, n: int) -> float:
    """Espera creciente entre reintentos: 1, 2, 4, 8 y 10 s como máximo."""
    return min(10.0, 2.0 ** min(n, 4))


# Idiomas automáticos que se ofrecen (YouTube puede exponer cientos).
AUTO_SUBTITLE_LANGS = ("en", "es", "ja")

# Versión mínima recomendada para resolver los retos actuales de YouTube.
MIN_YTDLP = (2026, 11, 23)
MIN_YTDLP_LABEL = "2026.11.23"


class InfoError(RuntimeError):
    """No se pudo obtener la información del medio."""


def version_tuple(value: str) -> tuple[int, ...]:
    """Convierte '2026.11.23' o '2026.11.23.232705.dev0' en una tupla numérica."""
    parts: list[int] = []
    for chunk in value.split("."):
        digits = ""
        for char in chunk:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def ytdlp_version_ok(value: str) -> bool:
    """Indica si la versión instalada de yt-dlp cumple el mínimo recomendado."""
    parsed = version_tuple(value)
    return bool(parsed) and parsed >= MIN_YTDLP


def error_hint(message: str) -> str | None:
    """Sugerencia en español para errores conocidos de yt-dlp/YouTube."""
    text = message.lower()
    if "not a bot" in text or "sign in to confirm" in text:
        return (
            "YouTube ha pedido verificación de cuenta. Reexporta las cookies desde "
            "una sesión iniciada y evita IPs de servidor o VPN."
        )
    if "page needs to be reloaded" in text:
        return (
            "YouTube ha cambiado su reproductor. Actualiza yt-dlp y yt-dlp-ejs "
            "(`pip install -U yt-dlp yt-dlp-ejs`)."
        )
    if "requested format is not available" in text or "sabr" in text:
        return (
            "YouTube no ha ofrecido formatos normales (SABR). Actualiza yt-dlp y "
            "yt-dlp-ejs e instala Node.js 20+."
        )
    if "n challenge solving failed" in text or "javascript runtime" in text or "ejs" in text:
        return "Faltan el solver EJS o un runtime de JavaScript. Instala yt-dlp-ejs y Node.js 20+."
    if "cookie" in text and any(word in text for word in ("expired", "invalid", "caduc")):
        return "Las cookies han caducado o no son válidas; vuelve a exportarlas."
    return None


def with_hint(message: str) -> str:
    """Añade la sugerencia al mensaje cuando el error es reconocido."""
    hint = error_hint(message)
    return f"{message}\n\nSugerencia: {hint}" if hint else message


_COOKIE_ERROR_MARKERS = (
    "not a bot",
    "sign in",
    "log in",
    "login",
    "authentication",
    "authorization",
    "unauthorized",
    "forbidden",
    "http error 401",
    "http error 403",
    "cookies",
    "age-restricted",
    "age restricted",
    "members-only",
    "members only",
    "private video",
    "this video is private",
    "sensitive content",
    "nsfw",
)


def looks_like_cookie_error(message: str | None) -> bool:
    """Indica si el error suele resolverse con cookies de una sesión válida."""
    text = (message or "").lower()
    return any(marker in text for marker in _COOKIE_ERROR_MARKERS)


def missing_cookie_message(label: str, alias: str, path: Path) -> str:
    """Mensaje cuando el sitio requiere cookies y no hay archivo disponible."""
    return (
        f"\nEste enlace de {label} necesita cookies de una sesión iniciada.\n"
        f"Guarda un cookies.txt en: {path}\n"
        f"O vuelve a intentarlo con: --cookies {alias}"
    )


@dataclass(frozen=True)
class Quality:
    height: int
    codec: str
    fps: float
    filesize: int | None

    @property
    def label(self) -> str:
        parts = [f"{self.height}p"]
        if self.codec:
            parts.append(f"({self.codec})")
        if self.fps:
            parts.append(f"{self.fps:g}fps")
        parts.append(f"~{format_size(self.filesize)}")
        return " ".join(parts)


def _js_runtimes() -> dict[str, dict]:
    """yt-dlp solo debe pedir Node si está instalado."""
    if shutil.which("node"):
        return {"node": {}}
    return {}


def base_config(cookiefile: Path | str | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {"quiet": True, "no_warnings": True}
    js = _js_runtimes()
    if js:
        config["js_runtimes"] = js
    if cookiefile:
        config["cookiefile"] = str(cookiefile)
    return config


def first_entry(info: dict | None) -> dict:
    """Si la URL es una lista de reproducción, usa el primer elemento."""
    if not isinstance(info, dict):
        raise InfoError("yt-dlp no devolvió información válida.")
    if info.get("_type") in {"playlist", "multi_video"}:
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        if entries:
            return entries[0]
    return info


def playlist_entries(info: dict | None) -> list[dict]:
    """Elementos válidos de una lista de reproducción (vacío si es un vídeo)."""
    if not isinstance(info, dict) or info.get("_type") not in {"playlist", "multi_video"}:
        return []
    return [entry for entry in (info.get("entries") or []) if isinstance(entry, dict)]


def playlist_summary(info: dict | None) -> dict[str, Any] | None:
    """Resumen serializable de una lista: título, número y entradas."""
    if not isinstance(info, dict):
        return None
    entries = playlist_entries(info)
    if not entries:
        return None
    return {
        "title": info.get("title") or "Lista",
        "count": len(entries),
        "entries": [
            {
                "index": index,
                "title": entry.get("title") or f"Entrada {index}",
                "url": entry.get("webpage_url") or entry.get("url"),
                "duration": entry.get("duration"),
                "uploader": entry.get("uploader") or entry.get("channel"),
            }
            for index, entry in enumerate(entries, start=1)
        ],
    }


def playlist_output_template() -> str:
    """Plantilla que separa cada lista en su carpeta y numera las entradas."""
    return "%(playlist_title)s/%(playlist_index)02d - %(title)s - %(uploader)s.%(ext)s"


def iter_formats(info: dict) -> list[dict]:
    formats = info.get("formats")
    if formats:
        return [f for f in formats if isinstance(f, dict)]
    if info.get("url"):
        return [info]
    return []


def list_qualities(info: dict) -> list[Quality]:
    """Alturas disponibles, sin duplicados engañosos por códec/fps."""
    best_by_height: dict[int, Quality] = {}
    for fmt in iter_formats(info):
        vcodec = fmt.get("vcodec") or ""
        height = fmt.get("height")
        if not height or vcodec == "none":
            continue
        if fmt.get("format_note") == "storyboard":
            continue

        height = int(height)
        codec = vcodec.split(".")[0] if "." in vcodec else vcodec
        fps = float(fmt.get("fps") or 0)
        filesize = fmt.get("filesize") or fmt.get("filesize_approx")
        candidate = Quality(height=height, codec=codec, fps=fps, filesize=filesize)

        current = best_by_height.get(height)
        if current is None or _quality_score(candidate) > _quality_score(current):
            best_by_height[height] = candidate

    return sorted(best_by_height.values(), key=lambda q: (q.height, q.fps), reverse=True)


def _quality_score(q: Quality) -> tuple[float, float, float]:
    return (q.fps, q.filesize or 0, 1 if q.codec.startswith("h264") else 0)


def normalize_subtitles(info: dict) -> dict[str, bool]:
    """Devuelve {idioma: es_automatico}."""
    subtitles: dict[str, bool] = {}
    for lang in info.get("subtitles") or {}:
        subtitles[lang] = False
    for lang in info.get("automatic_captions") or {}:
        if lang in AUTO_SUBTITLE_LANGS and lang not in subtitles:
            subtitles[lang] = True
    return subtitles


def build_format_selector(kind: str = "video", height: int | None = None) -> str:
    """Selector de formato de yt-dlp.

    El límite se aplica también al fallback (antes el `/best` final lo
    ignoraba). Se mantiene un `/best` como último recurso para enlaces
    directos que solo ofrecen una resolución mayor: mejor descargar algo que
    fallar con "Requested format is not available".
    """
    if kind == "audio":
        return "bestaudio/best"
    if height:
        return f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"
    return "bestvideo+bestaudio/best"


def build_download_config(
    *,
    kind: str = "video",
    height: int | None = None,
    subtitle: str | None = None,
    automatic_subtitle: bool = False,
    subtitles: SubtitleOptions | None = None,
    cookiefile: Path | str | None = None,
    downloads_dir: Path | str = DOWNLOADS_DIR,
    template: str = GENERIC_TEMPLATE,
    extra_headers: dict[str, str] | None = None,
    hls: bool = False,
    quiet: bool = False,
    concurrent_fragments: int = 2,
    archive: Path | str | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "paths": {"home": str(downloads_dir)},
        "outtmpl": template,
        "windowsfilenames": True,
        "trim_file_name": ytdlp_trim_length(downloads_dir),
        "merge_output_format": "mp4",
        "concurrent_fragment_downloads": max(1, concurrent_fragments),
        "retries": 10,
        "fragment_retries": 20,
        "retry_sleep_functions": {"http": retry_delay, "fragment": retry_delay},
        "quiet": quiet,
        "no_warnings": quiet,
        "format": build_format_selector(kind, height),
    }

    js = _js_runtimes()
    if js:
        config["js_runtimes"] = js
    if cookiefile:
        config["cookiefile"] = str(cookiefile)
    if extra_headers:
        config["http_headers"] = dict(extra_headers)
    if hls:
        config["hls_use_mpegts"] = True
    if archive:
        config["download_archive"] = str(Path(archive).expanduser())

    if kind == "audio":
        config["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]

    tracks = normalize_subtitle_tracks(subtitles.tracks) if subtitles is not None else ()
    if not tracks and subtitle:
        tracks = normalize_subtitle_tracks(
            (SubtitleChoice(language=subtitle, automatic=automatic_subtitle),)
        )
    embed = bool(tracks) and subtitles is not None and subtitles.embed and kind != "audio"
    if tracks:
        manual = manual_subtitle_languages(tracks)
        automatic = automatic_subtitle_languages(tracks)
        config["subtitleslangs"] = list(subtitle_languages(tracks))
        config["subtitlesformat"] = (
            "srt"
            if embed
            else subtitle_format_value(subtitles.format if subtitles is not None else "best")
        )
        if manual:
            config["writesubtitles"] = True
        if automatic:
            config["writeautomaticsub"] = True
        if embed:
            config["embedsubtitles"] = True
            config.setdefault("postprocessors", []).extend(
                [
                    {
                        "key": "FFmpegSubtitlesConvertor",
                        "format": "srt",
                        "when": "before_dl",
                    },
                    {
                        "key": "FFmpegEmbedSubtitle",
                        "already_have_subtitle": False,
                    },
                ]
            )

    return config


def fetch_info(url: str, cookiefile: Path | str | None = None) -> dict:
    try:
        with yt_dlp.YoutubeDL(base_config(cookiefile)) as ydl:
            return ydl.extract_info(url, download=False) or {}
    except DownloadError as exc:
        raise InfoError(str(exc)) from exc


def download_media_result(url: str, config: dict[str, Any]) -> tuple[bool, str | None]:
    """Descarga y devuelve también el error para poder dar una sugerencia."""
    try:
        with yt_dlp.YoutubeDL(config) as ydl:
            ydl.download([url])
        return True, None
    except DownloadError as exc:
        message = str(exc)
        print(f"\nError durante la descarga:\n{with_hint(message)}")
        return False, message
    except Exception as exc:  # noqa: BLE001 - queremos seguir vivo tras un fallo
        message = str(exc)
        print(f"\nError inesperado durante la descarga:\n{message}")
        return False, message


def download_media(url: str, config: dict[str, Any]) -> bool:
    ok, _error = download_media_result(url, config)
    return ok


def _subtitle_formats(value: object) -> list[str]:
    """Extensiones disponibles de una pista de subtítulos."""
    if not isinstance(value, list):
        return []
    formats: list[str] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        ext = item.get("ext")
        if isinstance(ext, str) and ext and ext not in formats:
            formats.append(ext)
    return formats


def subtitle_tracks_info(info: dict) -> list[dict[str, Any]]:
    """Pistas de subtítulos enriquecidas para el probe de la web."""
    tracks: list[dict[str, Any]] = []
    manual = info.get("subtitles")
    if isinstance(manual, dict):
        for language, formats in manual.items():
            if not isinstance(language, str) or not language:
                continue
            name = None
            forced = False
            if isinstance(formats, list):
                for item in formats:
                    if not isinstance(item, dict):
                        continue
                    candidate = item.get("name")
                    if isinstance(candidate, str) and candidate.strip() and name is None:
                        name = candidate.strip()
                    if item.get("forced") is True or (
                        isinstance(candidate, str) and "forc" in candidate.casefold()
                    ):
                        forced = True
            tracks.append(
                {
                    "language": language,
                    "name": name,
                    "automatic": False,
                    "forced": forced,
                    "formats": _subtitle_formats(formats),
                }
            )
    automatic = info.get("automatic_captions")
    if isinstance(automatic, dict):
        for language, formats in automatic.items():
            if language not in AUTO_SUBTITLE_LANGS:
                continue
            if any(track["language"] == language and not track["automatic"] for track in tracks):
                continue
            tracks.append(
                {
                    "language": language,
                    "name": None,
                    "automatic": True,
                    "forced": False,
                    "formats": _subtitle_formats(formats),
                }
            )
    return sorted(tracks, key=lambda track: (str(track["language"]), bool(track["automatic"])))


def info_to_dict(info: dict, url: str | None = None) -> dict[str, Any]:
    """Resumen serializable de la información de yt-dlp."""
    playlist = playlist_summary(info)
    target = first_entry(info) if playlist is not None else info
    qualities = list_qualities(target)
    formats: list[dict[str, Any]] = [
        {
            "height": quality.height,
            "codec": quality.codec,
            "fps": quality.fps,
            "filesize": quality.filesize,
            "label": quality.label,
        }
        for quality in qualities
    ]
    # Enlaces directos (un MP4 suelto, por ejemplo) no traen una lista de
    # formatos con resolución. Se ofrece al menos la información del archivo.
    vcodec = target.get("vcodec")
    if not formats and target.get("url") and vcodec != "none":
        formats.append(
            {
                "height": target.get("height"),
                "codec": vcodec,
                "fps": target.get("fps"),
                "filesize": target.get("filesize") or target.get("filesize_approx"),
                "label": target.get("format")
                or target.get("format_id")
                or target.get("ext")
                or "desconocido",
            }
        )

    return {
        "url": url or info.get("webpage_url"),
        "title": target.get("title"),
        "uploader": target.get("uploader") or target.get("channel"),
        "duration": target.get("duration"),
        "formats": formats,
        "subtitles": sorted((target.get("subtitles") or {}).keys()),
        "automatic_captions": sorted((target.get("automatic_captions") or {}).keys()),
        "subtitle_tracks": subtitle_tracks_info(target),
        "playlist": playlist,
    }


def _specialized_provider_failed(error: Exception | None = None) -> None:
    """Avisa de que se recurre al descargador genérico tras fallar un proveedor."""
    print("\nEl proveedor especializado falló.")
    if error is not None:
        print(f"  {error}")
    print("Intentando con el descargador genérico...")


def probe_formats(
    url: str,
    *,
    cookiefile: Path | str | None = None,
    server: str | None = None,
    auto_cookies: bool = True,
    registry: SiteRegistry | None = None,
) -> dict[str, Any]:
    """Metadatos y calidades para `probe --json`, sin descargar."""
    if cookiefile is None and auto_cookies:
        preset = cookie_preset_for_url(url)
        if preset is not None and preset[2].is_file():
            cookiefile = preset[2]

    provider = (registry or _default_site_registry()).get_provider(url)
    if provider is not None:
        try:
            return provider.probe(url, cookiefile=cookiefile, server=server)
        except Exception as exc:  # noqa: BLE001 - fallback al descargador genérico
            _specialized_provider_failed(exc)
    return info_to_dict(fetch_info(url, cookiefile), url)


def build_history_hook(
    *,
    url: str,
    kind: str,
    height: int | None,
    subtitle: str | None,
    automatic_subtitle: bool,
    server: str | None,
    genre: str | None,
    tags: Sequence[str] | None,
    embed_tags: bool,
    subtitles: Sequence[SubtitleChoice] | None = None,
) -> Any:
    """Devuelve un hook de yt-dlp que registra cada entrada terminada.

    Se usa al descargar listas completas para guardar una fila por vídeo en el
    historial, en lugar de una sola fila para toda la lista.
    """
    seen: set[str] = set()

    def hook(data: dict[str, Any]) -> None:
        if data.get("status") != "finished":
            return
        filename = data.get("filename")
        if not filename:
            return
        candidate = Path(str(filename))
        media_path = resolve_media_file(candidate) or candidate
        key = str(media_path).casefold()
        if key in seen or not media_path.is_file():
            return
        seen.add(key)
        info = data.get("info_dict") or {}
        title = str(info.get("title") or media_path.stem)
        if embed_tags:
            embed_if_supported(media_path, title=title, genre=genre, tags=tags)
        download_url = str(info.get("webpage_url") or info.get("url") or url)
        record_download(
            url=download_url,
            title=title,
            site=info.get("extractor_key") or info.get("extractor"),
            path=media_path,
            kind=kind,
            height=info.get("height") or height,
            subtitle=subtitle,
            automatic_subtitle=automatic_subtitle,
            subtitles=subtitles,
            server=server,
            duration=info.get("duration"),
            genre=genre,
            tags=tags,
            embed_tags=embed_tags,
        )

    return hook


def _prompt(text: str, default: str = "") -> str:
    try:
        value = input(text).strip()
    except EOFError:
        return default
    return value or default


def _select_subtitle(subtitles: dict[str, bool]) -> tuple[str | None, bool]:
    if not subtitles:
        return None, False

    print("\n=== SUBTÍTULOS DISPONIBLES ===")
    print("0 - Ninguno")
    indexed: dict[str, tuple[str, bool]] = {}
    for index, (lang, automatic) in enumerate(subtitles.items(), start=1):
        kind = "automático" if automatic else "manual"
        print(f"{index} - {lang} ({kind})")
        indexed[str(index)] = (lang, automatic)

    choice = _prompt("\nSeleccione subtítulo [0]: ", "0")
    return indexed.get(choice, (None, False))


def _select_quality(qualities: Iterable[Quality]) -> int | None:
    qualities = list(qualities)
    print("\n=== CALIDADES DISPONIBLES ===")
    print("0 - Mejor calidad disponible")
    indexed: dict[str, int] = {}
    for index, quality in enumerate(qualities, start=1):
        print(f"{index} - {quality.label}")
        indexed[str(index)] = quality.height
    choice = _prompt("\nSeleccione calidad [0]: ", "0")
    return indexed.get(choice)


def prompt_download(
    url: str | None = None,
    *,
    cookiefile: Path | str | None = None,
    ask_cookies: bool = True,
    assume_yes: bool = False,
    audio: bool = False,
    height: int | None = None,
    subtitle: str | None = None,
    automatic_subtitle: bool = False,
    subtitles: SubtitleOptions | None = None,
    best: bool = False,
    server: str | None = None,
    list_formats: bool = False,
    tags: Sequence[str] | None = None,
    genre: str | None = None,
    embed_tags: bool = False,
    playlist: str = "ask",
    playlist_items: Sequence[str] | None = None,
    downloads_dir: Path = DOWNLOADS_DIR,
    auto_cookies: bool = True,
    archive: Path | str | None = None,
    registry: SiteRegistry | None = None,
) -> int:
    """Flujo interactivo (o rápido con `best`/`assume_yes`). Devuelve código de salida."""
    ensure_dirs(downloads_dir)
    if archive is not None:
        ensure_dirs(Path(archive).expanduser().parent)

    url = (url or _prompt("URL: ")).strip()
    if not url:
        print("No se indicó ninguna URL.")
        return 2
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url

    cookie_site = cookie_preset_for_url(url)
    if cookiefile is None and auto_cookies and cookie_site is not None:
        label, _alias, preset_path = cookie_site
        if preset_path.is_file():
            cookiefile = preset_path
            print(f"\nCookies de {label}: {preset_path}")

    # Sitios con lógica propia: el registro decide el adaptador.
    provider = (registry or _default_site_registry()).get_provider(url)
    if provider is not None:
        if (
            provider.name == "wrapped-hls"
            and cookiefile is None
            and ask_cookies
            and not assume_yes
            and not best
            and not list_formats
            and sys.stdin.isatty()
        ):
            cookiefile = prompt_cookie_file()
        try:
            provider_code = provider.download(
                url,
                cookiefile=cookiefile,
                downloads_dir=downloads_dir,
                interactive=not (assume_yes or best),
                server=server,
                height=height,
                list_formats=list_formats,
                tags=tags,
                genre=genre,
                embed_tags=embed_tags,
            )
        except Exception as exc:  # noqa: BLE001 - fallback al descargador genérico
            _specialized_provider_failed(exc)
        else:
            if provider_code == 0:
                return 0
            _specialized_provider_failed()

    if list_formats:
        try:
            raw_info = fetch_info(url, cookiefile)
            info = first_entry(raw_info)
        except InfoError as exc:
            print("\nNo se pudo obtener información del video.\n")
            print(with_hint(str(exc)))
            return 1
        print(f"\n=== RESOLUCIONES DISPONIBLES ===\n{info.get('title') or url}")
        qualities = list_qualities(info)
        if not qualities:
            print("  No se detectaron formatos de vídeo.")
        for quality in qualities:
            print(f"  {quality.label}")
        return 0

    if cookiefile is None and ask_cookies and not assume_yes and not best and sys.stdin.isatty():
        cookiefile = prompt_cookie_file()

    try:
        raw_info = fetch_info(url, cookiefile)
        info = first_entry(raw_info)
    except InfoError as exc:
        print("\nNo se pudo obtener información del video.\n")
        print(with_hint(str(exc)))
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"\nError inesperado al leer el video:\n{exc}")
        return 1

    title = info.get("title") or "video"
    uploader = info.get("uploader") or info.get("channel") or "desconocido"
    print(f"\nTítulo: {title}")
    print(f"Duración: {format_duration(info.get('duration'))}")
    print(f"Canal: {uploader}")

    entries = playlist_entries(raw_info)
    download_mode = "single"
    selected_items = [str(item).strip() for item in (playlist_items or []) if str(item).strip()]
    if entries:
        playlist_title = raw_info.get("title") or "Lista"
        print(f"\nLista: {playlist_title} ({len(entries)} entradas)")
        for index, entry in enumerate(entries[:20], start=1):
            label = entry.get("title") or f"Entrada {index}"
            print(f"  {index}. {label}")
        if len(entries) > 20:
            print(f"  … y {len(entries) - 20} más")
        if playlist in {"single", "all"}:
            download_mode = playlist
        elif selected_items:
            download_mode = "all"
        elif not (best or assume_yes):
            answer = _prompt("\n¿Qué descargar? 1 - Solo este vídeo / 2 - Toda la lista [1]: ", "1")
            download_mode = "all" if answer.strip() == "2" else "single"
        if download_mode == "all":
            if selected_items:
                print(f"Se descargarán las entradas: {', '.join(selected_items)}")
            else:
                print("Se descargará la lista completa.")

    kind = "audio" if audio else "video"

    if not (best or assume_yes):
        print("\n=== TIPO DE DESCARGA ===")
        print("1 - Video + audio")
        print("2 - Solo audio")
        if _prompt("\nSeleccione una opción [1]: ", "1") == "2":
            kind = "audio"

    tracks = normalize_subtitle_tracks(subtitles.tracks) if subtitles is not None else ()
    if not tracks and subtitle:
        tracks = normalize_subtitle_tracks(
            (SubtitleChoice(language=subtitle, automatic=automatic_subtitle),)
        )
    auto_subtitle = automatic_subtitle
    if not (best or assume_yes) and not tracks:
        selected, auto_subtitle = _select_subtitle(normalize_subtitles(info))
        if selected:
            tracks = normalize_subtitle_tracks(
                (SubtitleChoice(language=selected, automatic=auto_subtitle),)
            )
    subtitle = tracks[0].language if tracks else None
    auto_subtitle = tracks[0].automatic if tracks else False
    subtitle_options = SubtitleOptions(
        tracks=tracks,
        format=subtitles.format if subtitles is not None else "best",
        embed=subtitles.embed if subtitles is not None else False,
    )

    if not (best or assume_yes) and kind == "video" and height is None:
        height = _select_quality(list_qualities(info))

    if not (best or assume_yes):
        confirm = _prompt("\n¿Descargar? (s/n): ", "n").lower()
        if confirm not in {"s", "y", "si", "sí"}:
            print("Descarga cancelada.")
            return 0

    extension = "mp3" if kind == "audio" else "mp4"
    safe_name = sanitize_filename(
        f"{title} - {uploader}", max_length=max_filename_length(downloads_dir)
    )
    stem = unique_path(downloads_dir / f"{safe_name}.{extension}").stem

    config = build_download_config(
        kind=kind,
        height=height,
        subtitle=subtitle,
        automatic_subtitle=auto_subtitle,
        subtitles=subtitle_options,
        cookiefile=cookiefile,
        downloads_dir=downloads_dir,
        template=playlist_output_template() if download_mode == "all" else output_template(stem),
        hls=".m3u8" in url.lower(),
        archive=archive,
    )
    if entries:
        if download_mode == "single":
            config["noplaylist"] = True
        else:
            if selected_items:
                config["playlist_items"] = ",".join(selected_items)
            config["progress_hooks"] = [
                build_history_hook(
                    url=url,
                    kind=kind,
                    height=height,
                    subtitle=subtitle,
                    automatic_subtitle=auto_subtitle,
                    subtitles=tracks,
                    server=server,
                    genre=genre,
                    tags=tags,
                    embed_tags=embed_tags,
                )
            ]
    playlist_download = bool(entries) and download_mode == "all"

    ok, error = download_media_result(url, config)
    media_path = resolve_media_file(downloads_dir / f"{stem}.{extension}")
    if ok and embed_tags and media_path is not None and not playlist_download:
        embed_if_supported(media_path, title=str(title), genre=genre, tags=tags)
    if ok and not playlist_download and media_path is not None:
        record_download(
            url=url,
            title=str(title),
            site=info.get("extractor_key") or info.get("extractor"),
            path=media_path,
            kind=kind,
            height=height,
            subtitle=subtitle,
            automatic_subtitle=auto_subtitle,
            subtitles=tracks,
            server=server,
            duration=info.get("duration"),
            genre=genre,
            tags=tags,
            embed_tags=embed_tags,
        )
    if (
        not ok
        and auto_cookies
        and cookiefile is None
        and cookie_site is not None
        and looks_like_cookie_error(error)
    ):
        label, alias, preset_path = cookie_site
        print(missing_cookie_message(label, alias, preset_path))
    print("\nDescarga completada." if ok else "\nLa descarga no se completó.")
    if ok and not playlist_download and media_path is not None:
        print(f"Archivo guardado: {media_path}")
    return 0 if ok else 1


def quick_download(
    url: str | None = None,
    *,
    audio: bool = False,
    cookiefile: Path | str | None = None,
    downloads_dir: Path = DOWNLOADS_DIR,
) -> int:
    """Descarga sin preguntas, en la mejor calidad disponible."""
    return prompt_download(
        url,
        cookiefile=cookiefile,
        ask_cookies=False,
        assume_yes=True,
        audio=audio,
        best=True,
        downloads_dir=downloads_dir,
    )
