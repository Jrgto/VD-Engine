"""Proveedor de HLS envuelto en imágenes y embeds ofuscados.

Flujo: página -> embeds base64/iframe ofuscado -> URLs .m3u8/.mp4 (o captura
con navegador) -> descarga con yt-dlp usando Referer y, si hace falta, cookies
del navegador.

El descargador HLS manual anterior se sustituyó por yt-dlp: valida, reintenta
y descarga fragmentos en paralelo, sin dejar MP4 truncados en silencio.
"""

from __future__ import annotations

import base64
import contextlib
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from html import unescape
from pathlib import Path
from typing import Any, cast
from urllib.parse import urljoin, urlparse

import cloudscraper

from ..config import DOWNLOADS_DIR, ensure_dirs
from ..cookies import load_netscape_cookies, write_netscape_cookies
from ..ports.downloader import SiteServices
from ..util import ToolError, max_filename_length, sanitize_filename, unique_path
from ..wrapped_hls import (
    download_wrapped,
    looks_wrapped,
    parse_variants,
    strip_png_wrapper,
)
from .common import (
    injected,
    packer_token,  # noqa: F401 - reexportado por compatibilidad
    playlist_duration,
    print_variants,
    prompt_variant_height,
    to_base36,  # noqa: F401 - reexportado por compatibilidad
    unpack_packed_js,
)
from .common import (
    origin as _origin,
)

_SKIP_WORDS = ("preview", "thumb", "poster", "sample", "sprite")
_MEDIA_RE = re.compile(
    r'https?://[^"\'<>\s\\]+?\.(?:m3u8|mp4)(?:\?[^"\'<>\s\\]*)?',
    re.IGNORECASE,
)

# Dependencias de compatibilidad para las funciones históricas. La composición
# real las inyecta en WrappedHlsProvider; estas variables permiten que los tests
# y el código antiguo sigan llamando a `wrapped_hls_provider.download(...)` sin
# argumentos.
build_download_config: Callable[..., dict[str, Any]] | None = None
download_media: Callable[..., bool] | None = None
output_template: Callable[[str], str] | None = None
record_download: Callable[..., int | None] | None = None
embed_if_supported: Callable[..., bool] | None = None

_scraper: cloudscraper.CloudScraper | None = None


def configure_services(services: SiteServices) -> None:
    """Configura las dependencias usadas por la API funcional de compatibilidad."""
    global build_download_config, download_media, output_template
    global record_download, embed_if_supported
    build_download_config = services.build_download_config
    download_media = services.download_media
    output_template = services.output_template
    record_download = services.record_download
    embed_if_supported = services.embed_if_supported


def _module_services() -> SiteServices:
    return SiteServices(
        build_download_config=injected("build_download_config", build_download_config),
        download_media=injected("download_media", download_media),
        output_template=injected("output_template", output_template),
        record_download=injected("record_download", record_download),
        embed_if_supported=injected("embed_if_supported", embed_if_supported),
    )


def _client() -> cloudscraper.CloudScraper:
    global _scraper
    if _scraper is None:
        _scraper = cloudscraper.create_scraper()
    return _scraper


def can_handle(url: str, html_content: str | None) -> bool:
    """Detecta embeds base64, iframes ofuscados o players con fuentes HLS."""
    if not html_content:
        return False
    if extract_embeds(html_content):
        return True
    if extract_player_sources(html_content, url):
        return True
    if re.search(
        r"""<iframe[^>]+src=["'](?:data:text/html;base64|javascript:)""",
        html_content,
        re.IGNORECASE,
    ):
        return True
    return bool(
        re.search(
            r"""data-(?:embed|player|source)=["'][A-Za-z0-9+/=]{20,}""",
            html_content,
            re.IGNORECASE,
        )
    )


def http_get(url: str, *, timeout: float = 30, referer: str | None = None) -> str | None:
    headers = {
        "Referer": referer or _origin(url),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        response = _client().get(url, headers=headers, timeout=timeout)
        try:
            if response.status_code != 200:
                return None
            return response.text
        finally:
            response.close()
    except Exception:  # noqa: BLE001 - red caída, TLS, etc.
        return None


def decode_embed(value: str) -> str | None:
    """Los servidores vienen en base64, pero aceptamos URL plana."""
    value = unescape(value.strip())
    if value.startswith(("http://", "https://")):
        return value
    padded = value + "=" * (-len(value) % 4)
    try:
        decoded = base64.b64decode(padded).decode("utf-8")
    except Exception:  # noqa: BLE001
        return None
    decoded = decoded.strip()
    return decoded if decoded.startswith(("http://", "https://")) else None


def extract_embeds(html: str) -> list[tuple[str, str]]:
    """Devuelve [(nombre, url_embed)] leyendo data-embed/data-name de cada etiqueta."""
    embeds: list[tuple[str, str]] = []
    for match in re.finditer(r'<[^>]*data-embed="([^"]+)"[^>]*>', html):
        tag = match.group(0)
        embed_url = decode_embed(match.group(1))
        if not embed_url:
            continue
        name_match = re.search(r'data-name="([^"]+)"', tag)
        name = unescape(name_match.group(1)) if name_match else f"Servidor {len(embeds) + 1}"
        embeds.append((name, embed_url))
    return embeds


# Orden de preferencia del reproductor (el proxy propio del host primero).
PLAYER_SOURCE_KEYS = ("hls4", "hls3", "hls2")


def extract_player_sources(js: str, embed_url: str) -> list[str]:
    """URLs de `links.hls4/hls3/hls2` del player, resolviendo rutas relativas."""
    if not js:
        return []
    sources: list[str] = []
    for key in PLAYER_SOURCE_KEYS:
        match = re.search(rf'"{key}"\s*:\s*"([^"]+)"', js)
        if not match:
            continue
        url = urljoin(embed_url, match.group(1).replace("\\/", "/").strip())
        if url.startswith(("http://", "https://")) and url not in sources:
            sources.append(url)
    return sources


def extract_title(html: str) -> str:
    match = re.search(r"<title>(.+?)</title>", html, re.DOTALL | re.IGNORECASE)
    if not match:
        return "video"
    title = unescape(match.group(1)).strip()
    return title.strip() or "video"


def _media_path_ok(url: str) -> bool:
    """Solo acepta URLs cuyo path sea realmente de vídeo (no `?dt=x.mp4`)."""
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    return path.endswith((".m3u8", ".mp4")) or ".m3u8" in path


def find_media_urls(text: str) -> list[str]:
    """Extrae URLs de video de HTML/JS (incluye barras escapadas y &amp;)."""
    if not text:
        return []
    text = text.replace("\\/", "/").replace("&amp;", "&")
    found: list[str] = []
    for match in _MEDIA_RE.finditer(text):
        url = match.group(0).rstrip(".,;)]}'\"")
        low = url.lower()
        if len(url) < 20 or any(word in low for word in _SKIP_WORDS):
            continue
        if not _media_path_ok(url):
            continue
        if url not in found:
            found.append(url)
    return found


def _first_media_line(text: str, base_url: str) -> str | None:
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return urljoin(base_url, line)
    return None


def _segment_kind(url: str, *, timeout: float = 15, referer: str | None = None) -> str:
    """'video' si el segmento es TS/fMP4 (aunque venga envuelto en PNG)."""
    headers = {"Referer": referer or _origin(url)}
    try:
        response = _client().get(url, headers=headers, timeout=timeout, stream=True)
        try:
            content_type = (response.headers.get("content-type") or "").lower()
            chunk = next(response.iter_content(256), b"") or b""
        finally:
            response.close()
    except Exception:  # noqa: BLE001
        return "unknown"

    payload = strip_png_wrapper(chunk)
    if payload[:1] == b"\x47" or payload[4:8] in (b"ftyp", b"styp", b"moof"):
        return "video"
    if content_type.startswith("image/") or chunk.startswith((b"\x89PNG", b"\xff\xd8")):
        return "image"
    return "unknown"


def is_slideshow_playlist(url: str, *, timeout: float = 15) -> bool:
    """Detecta playlists que solo contienen una presentación de imágenes.

    Se comprueba el contenido real del primer segmento: un TS envuelto en una
    cabecera PNG parece imagen por cabeceras, pero es vídeo.
    """
    text = http_get(url, timeout=timeout)
    if not text:
        return False
    if "googleusercontent" in text.lower():
        return True

    base = url
    if "#EXT-X-STREAM-INF" in text:
        variant = _first_media_line(text, base)
        if not variant:
            return False
        text = http_get(variant, timeout=timeout)
        if not text:
            return False
        base = variant

    first = _first_media_line(text, base)
    if not first:
        return False
    return _segment_kind(first, timeout=timeout) == "image"


def capture_media_with_browser(
    embed_url: str,
    workdir: Path,
    *,
    cookie_file: Path | str | None = None,
    max_wait: float = 45,
    grace: float = 8,
) -> tuple[list[str], Path | None]:
    """Abre el embed con Chromium y captura .m3u8/.mp4 de la red.

    Espera hasta `grace` segundos tras la primera captura (no 60 fijos) y
    exporta las cookies del navegador para que yt-dlp pueda descargar.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ToolError(
            "Playwright no está instalado.\n  pip install playwright\n  playwright install chromium"
        ) from exc

    candidates: list[str] = []
    cookies_path: Path | None = None

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
            ),
        )
        if cookie_file:
            parsed = load_netscape_cookies(cookie_file)
            if parsed:
                with contextlib.suppress(Exception):
                    context.add_cookies(cast(Any, parsed))

        page = context.new_page()

        def on_response(response) -> None:
            try:
                url = response.url
                if url in candidates or not _media_path_ok(url):
                    return
                content_type = (response.headers or {}).get("content-type", "").lower()
            except Exception:  # noqa: BLE001 - respuesta abortada
                return
            if "image" in content_type or "text/html" in content_type:
                return
            candidates.append(url)

        page.on("response", on_response)

        try:
            page.goto(embed_url, wait_until="domcontentloaded", timeout=30000)
            with contextlib.suppress(Exception):
                page.wait_for_selector("video, iframe", timeout=10000)

            started = time.monotonic()
            first_hit: float | None = None
            played = False
            while True:
                page.wait_for_timeout(500)
                elapsed = time.monotonic() - started
                if not played and elapsed > 3:
                    played = True
                    with contextlib.suppress(Exception):
                        page.evaluate("() => document.querySelector('video')?.play()")
                if candidates and first_hit is None:
                    first_hit = time.monotonic()
                if first_hit is not None and time.monotonic() - first_hit >= grace:
                    break
                if elapsed >= max_wait:
                    break

            cookies = context.cookies()
        finally:
            browser.close()

    if cookies:
        cookies_path = write_netscape_cookies(
            cast("list[dict[str, Any]]", cookies),
            Path(workdir) / "embed_cookies.txt",
        )
    return candidates, cookies_path


def _rank_sources(
    sources: list[tuple[str, str, str, Path | None]],
) -> list[tuple[str, str, str, Path | None]]:
    def server_priority(name: str, embed_url: str, media_url: str) -> int:
        """Prioriza las fuentes servidas por el propio host del embed.

        Un proxy del mismo host suele ser más fiable que un CDN externo. Si no
        hay coincidencia, se prefieren los MP4 directos y después el resto.
        """
        embed_host = urlparse(embed_url).netloc.lower()
        media_host = urlparse(media_url).netloc.lower()
        if media_host and media_host == embed_host:
            return 0
        if urlparse(media_url).path.lower().endswith(".mp4"):
            return 1
        return 2

    def score(item: tuple[str, str, str, Path | None]) -> tuple[int, int, int]:
        name, embed_url, media_url, _ = item
        host = urlparse(media_url).netloc.lower()
        penalty = 0
        if urlparse(media_url).path.lower().endswith(".mp4"):
            penalty -= 100
        if "googleusercontent" in host:
            penalty += 60
        # En una misma fuente se capturan varias playlist: la última suele ser la real.
        return server_priority(name, embed_url, media_url), penalty, 0

    # Se ordena antes de deduplicar para que, si dos servidores exponen la misma
    # URL, se conserve la fuente con mejor prioridad.
    ordered = sorted(sources, key=score)
    deduped: dict[str, tuple[str, str, str, Path | None]] = {}
    for item in ordered:
        deduped.setdefault(item[2], item)
    return list(deduped.values())


def _server_names(sources: list[tuple[str, str, str, Path | None]]) -> list[str]:
    """Nombres de servidor en orden de aparición, sin duplicados."""
    names: list[str] = []
    for name, _embed, _media, _cookies in sources:
        if name not in names:
            names.append(name)
    return names


def _filter_sources(
    ranked: list[tuple[str, str, str, Path | None]], server: str
) -> list[tuple[str, str, str, Path | None]]:
    """Filtra por nombre de servidor o por host del embed/medio."""
    needle = server.strip().lower()
    if not needle:
        return ranked
    return [
        item
        for item in ranked
        if needle in item[0].lower()
        or needle in urlparse(item[1]).netloc.lower()
        or needle in urlparse(item[2]).netloc.lower()
    ]


def _print_formats(ranked: list[tuple[str, str, str, Path | None]]) -> None:
    """Muestra las resoluciones de cada fuente sin descargar nada."""
    for name, _embed_url, media_url, _cookies in ranked:
        print(f"\n[{name}] {media_url[:100]}")
        text = http_get(media_url, timeout=20)
        if not text:
            print("  Sin respuesta.")
            continue
        variants = parse_variants(text, media_url)
        if not variants:
            print("  Playlist de segmentos: una sola calidad (sin variantes).")
            continue
        duration = playlist_duration(variants, lambda target: http_get(target, timeout=20))
        print_variants(variants, duration)


def _available_variants(
    ranked: list[tuple[str, str, str, Path | None]],
) -> list:
    """Variantes de la primera fuente que ofrezca una playlist maestra."""
    for _name, _embed_url, media_url, _cookies in ranked:
        text = http_get(media_url, timeout=20)
        if not text:
            continue
        variants = parse_variants(text, media_url)
        if len(variants) > 1:
            return variants
    return []


def _prompt_height(
    ranked: list[tuple[str, str, str, Path | None]],
) -> int | None:
    """Pregunta la resolución; devuelve la altura elegida (o None = mejor)."""
    return prompt_variant_height(_available_variants(ranked))


def _collect_sources(
    embeds: list[tuple[str, str]],
    *,
    cookiefile: Path | str | None,
    workdir: Path,
    server: str | None = None,
    verbose: bool = True,
) -> list[tuple[str, str, str, Path | None]]:
    """Resuelve las URLs de vídeo de cada embed (HTTP y, si hace falta, navegador).

    Primero se prueban todos los embeds por HTTP. Abrir Chromium tarda decenas
    de segundos, así que solo se usa cuando ningún embed ofreció una URL
    directa; de lo contrario, un servidor secundario sin URL retrasaría al
    proxy principal.
    """
    targeted = embeds
    if server:
        needle = server.strip().lower()
        matching = [item for item in embeds if needle in item[0].lower()]
        if matching:
            targeted = matching

    sources: list[tuple[str, str, str, Path | None]] = []
    deferred: list[tuple[str, str]] = []
    for index, (name, embed_url) in enumerate(targeted, start=1):
        if verbose:
            print(f"\n  {index}. {name}")
            print(f"     URL: {embed_url[:80]}")

        embed_html = http_get(embed_url)
        found: list[str] = []
        if embed_html:
            unpacked = unpack_packed_js(embed_html)
            # El proxy del propio host (hls4 relativo) suele ser el bueno:
            # se prueba antes que las URLs absolutas del JS.
            found.extend(extract_player_sources(unpacked or embed_html, embed_url))
            for candidate in find_media_urls(embed_html) + find_media_urls(unpacked):
                if candidate not in found:
                    found.append(candidate)

        if not found:
            deferred.append((name, embed_url))
            if verbose:
                print("     Sin URL directa; se probará con el navegador si hace falta.")
            continue

        if verbose:
            for media_url in found:
                print(f"     -> {media_url[:100]}")
        sources.extend((name, embed_url, media_url, None) for media_url in found)

    if sources or not deferred:
        return sources

    # Ningún embed dio una URL directa: ahora sí se abre el navegador.
    for index, (name, embed_url) in enumerate(deferred, start=1):
        if verbose:
            print(f"\n  {index}. {name}")
            print(f"     URL: {embed_url[:80]}")
            print("     Abriendo con el navegador...")
        source_cookies: Path | None = None
        try:
            found, source_cookies = capture_media_with_browser(
                embed_url, workdir, cookie_file=cookiefile
            )
        except ToolError as exc:
            if verbose:
                print(f"     {exc}")
            found = []
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"     Error del navegador: {exc}")
            found = []

        if not found:
            if verbose:
                print("     Sin video detectable.")
            continue

        if verbose:
            for media_url in found:
                print(f"     -> {media_url[:100]}")
        sources.extend((name, embed_url, media_url, source_cookies) for media_url in found)
    return sources


def probe(
    url: str,
    *,
    cookiefile: Path | str | None = None,
    server: str | None = None,
) -> dict:
    """Metadatos y calidades sin descargar (para `probe --json`)."""
    html = http_get(url)
    if not html:
        raise RuntimeError("Error al acceder a la página.")
    embeds = extract_embeds(html)
    if not embeds:
        raise RuntimeError("No se encontraron servidores de video embebidos.")

    workdir = Path(tempfile.mkdtemp(prefix="vd-wrapped-hls-probe-"))
    try:
        sources = _collect_sources(
            embeds,
            cookiefile=cookiefile,
            workdir=workdir,
            server=server,
            verbose=False,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    if not sources:
        raise RuntimeError("No se pudo detectar la URL del video en ningún servidor.")

    ranked = _rank_sources(sources)
    if server:
        names = _server_names(ranked)
        ranked = _filter_sources(ranked, server)
        if not ranked:
            raise RuntimeError(
                f"No hay ninguna fuente que coincida con '{server}'."
                f" Servidores disponibles: {', '.join(names)}"
            )

    entries: list[dict] = []
    for name, embed_url, media_url, _cookies in ranked:
        text = http_get(media_url, timeout=20)
        variants = parse_variants(text, media_url) if text else []
        duration = (
            playlist_duration(variants, lambda target: http_get(target, timeout=20))
            if variants
            else 0.0
        )
        entries.append(
            {
                "server": name,
                "embed_url": embed_url,
                "media_url": media_url,
                "duration": duration,
                "formats": [
                    {
                        "width": variant.width,
                        "height": variant.height,
                        "bandwidth": variant.bandwidth,
                        "fps": variant.fps,
                        "codecs": variant.codecs,
                        "url": variant.url,
                    }
                    for variant in variants
                ],
            }
        )

    return {
        "site": "wrapped-hls",
        "url": url,
        "title": extract_title(html),
        "sources": entries,
    }


def download(
    url: str,
    *,
    cookiefile: Path | str | None = None,
    downloads_dir: Path = DOWNLOADS_DIR,
    interactive: bool = True,
    server: str | None = None,
    height: int | None = None,
    list_formats: bool = False,
    tags: Sequence[str] | None = None,
    genre: str | None = None,
    embed_tags: bool = False,
    services: SiteServices | None = None,
) -> int:
    deps = services or _module_services()
    ensure_dirs(downloads_dir)
    print("\nDetectado proveedor de HLS envuelto. Extrayendo servidores embebidos...")

    html = http_get(url)
    if not html:
        print("Error al acceder a la página.")
        return 1

    title = extract_title(html)
    print(f"\nTítulo: {title}")

    embeds = extract_embeds(html)
    if not embeds:
        print("No se encontraron servidores de video embebidos.")
        return 1

    print(f"\nSe encontraron {len(embeds)} servidor(es):")
    if server is None:
        print("Modo automático: se probarán todas las fuentes detectadas.")
    workdir = Path(tempfile.mkdtemp(prefix="vd-wrapped-hls-"))

    try:
        sources = _collect_sources(
            embeds,
            cookiefile=cookiefile,
            workdir=workdir,
            server=server,
        )
        if not sources:
            print("\nNo se pudo detectar la URL del video en ningún servidor.")
            return 1

        ranked = _rank_sources(sources)
        names = _server_names(ranked)
        print("\n=== FUENTES DE VIDEO DETECTADAS ===")
        for index, (name, _embed, media_url, _cookies) in enumerate(ranked, start=1):
            print(f"  {index}. [{name}] {media_url[:90]}")

        if server:
            ranked = _filter_sources(ranked, server)
            if not ranked:
                print(
                    f"\nNo hay ninguna fuente que coincida con '{server}'."
                    f"\nServidores disponibles: {', '.join(names)}"
                )
                return 1
            print(f"\nServidor solicitado: {server}")
        elif interactive and not list_formats and len(names) > 1 and sys.stdin.isatty():
            print("\n=== SERVIDORES ===")
            print("0 - Automático (recomendado)")
            for index, name in enumerate(names, start=1):
                print(f"{index} - {name}")
            choice = input("\nSeleccione servidor [0]: ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(names):
                selected = names[int(choice) - 1]
                ranked = [item for item in ranked if item[0] == selected]
                print(f"Servidor seleccionado: {selected}")

        if list_formats:
            print("\n=== RESOLUCIONES DISPONIBLES ===")
            _print_formats(ranked)
            return 0

        if interactive and height is None and sys.stdin.isatty():
            height = _prompt_height(ranked)
            if height:
                print(f"Resolución seleccionada: {height}p")

        safe_title = sanitize_filename(
            title,
            max_length=min(80, max_filename_length(downloads_dir)),
            fallback="video",
        )
        # Se calcula una sola vez para que todos los intentos usen el mismo
        # nombre y una re-descarga no se limite a escribir el subtítulo.
        output = unique_path(downloads_dir / f"{safe_title}.mp4")
        template = deps.output_template(output.stem)
        headers_page = {"Referer": url, "Origin": _origin(url)}
        captured_embeds: set[str] = set()

        def attempt(
            media_url: str, cookie_path: Path | str | None, headers: dict[str, str]
        ) -> bool:
            is_hls = ".m3u8" in media_url.lower() or media_url.lower().endswith(".txt")
            if is_hls:
                try:
                    if looks_wrapped(
                        media_url,
                        get_text=lambda target: http_get(target, timeout=20),
                        headers=headers,
                    ):
                        print("  Segmentos TS ocultos en PNG detectados; descargando...")
                        ok = download_wrapped(
                            media_url,
                            output,
                            get_text=lambda target: http_get(target, timeout=20),
                            headers=headers,
                            workdir=workdir,
                            concurrency=12,
                            max_height=height,
                        )
                        return ok
                except Exception as exc:  # noqa: BLE001 - se intenta con yt-dlp
                    print(f"  No se pudo usar el descargador especial: {exc}")
                if is_slideshow_playlist(media_url):
                    print("  Solo contiene una presentación de imágenes; se omite.")
                    return False
            config = deps.build_download_config(
                kind="video",
                downloads_dir=downloads_dir,
                template=template,
                cookiefile=cookie_path,
                extra_headers=headers,
                hls=is_hls,
                quiet=False,
                concurrent_fragments=8,
            )
            return deps.download_media(media_url, config)

        failed_sources: list[tuple[str, str, Path | None]] = []
        for name, embed_url, media_url, source_cookies in ranked:
            print(f"\nIntentando con [{name}] ...")
            same_host = urlparse(media_url).netloc.lower() == urlparse(embed_url).netloc.lower()
            media_headers = (
                {"Referer": embed_url, "Origin": _origin(embed_url)} if same_host else headers_page
            )
            if attempt(media_url, source_cookies or cookiefile, media_headers):
                print(f"\nDescarga completada con [{name}].")
                if embed_tags:
                    deps.embed_if_supported(output, title=title, genre=genre, tags=tags)
                deps.record_download(
                    url=url,
                    title=title,
                    site="wrapped-hls",
                    path=output,
                    height=height,
                    server=name,
                    genre=genre,
                    tags=tags,
                    embed_tags=embed_tags,
                )
                print(f"\nArchivo guardado: {output.resolve()}")
                return 0

            if embed_url in captured_embeds:
                print("  Esta fuente falló; probando la siguiente...")
                continue
            captured_embeds.add(embed_url)
            failed_sources.append((name, embed_url, source_cookies))
            print("  Esta fuente falló; se probará con el navegador si ninguna responde.")

        # El navegador tarda decenas de segundos y puede quedarse esperando.
        # Solo se usa cuando ninguna fuente respondió por HTTP directo, para
        # que un proxy caducado no bloquee el intento con otro servidor.
        for name, embed_url, failed_cookies in failed_sources:
            print(f"\nActualizando [{name}] con el navegador...")
            try:
                fresh_urls, fresh_cookies = capture_media_with_browser(
                    embed_url, workdir, cookie_file=failed_cookies or cookiefile
                )
            except ToolError as exc:
                print(f"  {exc}")
                fresh_urls, fresh_cookies = [], None
            except Exception as exc:  # noqa: BLE001
                print(f"  Error del navegador: {exc}")
                fresh_urls, fresh_cookies = [], None

            if fresh_urls:
                headers_embed = {"Referer": embed_url, "Origin": _origin(embed_url)}
                for fresh in reversed(fresh_urls):
                    print(f"  -> {fresh[:110]}")
                    if attempt(
                        fresh,
                        fresh_cookies or failed_cookies or cookiefile,
                        headers_embed,
                    ):
                        print(f"\nDescarga completada con [{name}] (navegador).")
                        if embed_tags:
                            deps.embed_if_supported(output, title=title, genre=genre, tags=tags)
                        deps.record_download(
                            url=url,
                            title=title,
                            site="wrapped-hls",
                            path=output,
                            height=height,
                            server=name,
                            genre=genre,
                            tags=tags,
                            embed_tags=embed_tags,
                        )
                        print(f"\nArchivo guardado: {output.resolve()}")
                        return 0
            print("  Esta fuente falló; probando la siguiente...")

        print("\nNo se pudo descargar con ninguna fuente.")
        return 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


class WrappedHlsProvider:
    """Proveedor de tecnología HLS envuelto en imágenes y embeds ofuscados."""

    name = "wrapped-hls"

    def __init__(self, services: SiteServices) -> None:
        self.services = services

    def can_handle(self, url: str, html_content: str | None) -> bool:
        return can_handle(url, html_content)

    def probe(
        self,
        url: str,
        *,
        cookiefile: Path | str | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        return probe(url, cookiefile=cookiefile, server=server)

    def download(
        self,
        url: str,
        *,
        cookiefile: Path | str | None = None,
        downloads_dir: Path | None = None,
        interactive: bool = True,
        server: str | None = None,
        height: int | None = None,
        list_formats: bool = False,
        tags: Sequence[str] | None = None,
        genre: str | None = None,
        embed_tags: bool = False,
    ) -> int:
        return download(
            url,
            cookiefile=cookiefile,
            downloads_dir=downloads_dir or DOWNLOADS_DIR,
            interactive=interactive,
            server=server,
            height=height,
            list_formats=list_formats,
            tags=tags,
            genre=genre,
            embed_tags=embed_tags,
            services=self.services,
        )
