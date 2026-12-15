"""Proveedor de HLS con segmentos JPEG y evasión de Cloudflare.

La página protegida exige impersonar el TLS de un navegador (`curl_cffi`). El
reproductor apunta a un CDN que sirve un HLS con segmentos `.jpeg` que en
realidad son MPEG-TS puros (sin cabecera PNG). Se descargan en orden y se
concatenan con el mismo motor que el HLS envuelto en imágenes.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import DOWNLOADS_DIR, ensure_dirs
from ..ports.downloader import SiteServices
from ..util import max_filename_length, sanitize_filename, unique_path
from ..wrapped_hls import (
    download_wrapped,
    looks_wrapped,
    parse_variants,
    resolve_segments,
)
from .common import (
    injected,
    playlist_duration,
    print_variants,
    prompt_variant_height,
    unpack_packed_js,
    variants_from,
)
from .common import (
    origin as _origin,
)

MISSING_DEPENDENCY = (
    "Falta curl_cffi para saltar la protección de Cloudflare del proveedor HLS.\n"
    "Instálalo con:  pip install curl-cffi"
)

# Referencias explícitas a segmentos de imagen servidos como MPEG-TS.
_IMAGE_SEGMENT_RE = re.compile(
    r"""[^\s"'<>]*\.(?:jpeg|png)(?:[?"'\\]|$)""",
    re.IGNORECASE,
)
_IMAGE_SKIP_WORDS = (
    "favicon",
    "logo",
    "icon",
    "avatar",
    "sprite",
    "thumb",
    "poster",
    "preview",
    "sample",
    "banner",
    "emoji",
    "profile",
)


def _has_image_segment_reference(text: str) -> bool:
    """True si hay un .jpeg/.png que no parece un recurso estático."""
    for match in _IMAGE_SEGMENT_RE.finditer(text):
        token = match.group(0).lower()
        if any(word in token for word in _IMAGE_SKIP_WORDS):
            continue
        return True
    return False


# `source='...playlist.m3u8'`, `source842='...'`, `source1280='...'`, etc.
_SOURCE_RE = re.compile(
    r"""\b(source(?:360|480|720|842|1280)?)\s*=\s*['"]([^'"]+?\.m3u8[^'"]*)['"]""",
    re.IGNORECASE,
)
_M3U8_RE = re.compile(
    r"""https?://[^'"<>\s\\]+?\.m3u8(?:\?[^'"<>\s\\]*)?""",
    re.IGNORECASE,
)

record_download: Callable[..., int | None] | None = None
embed_if_supported: Callable[..., bool] | None = None

_session: Any = None


def configure_services(services: SiteServices) -> None:
    """Configura las dependencias usadas por la API funcional de compatibilidad."""
    global record_download, embed_if_supported
    record_download = services.record_download
    embed_if_supported = services.embed_if_supported


def _module_services() -> SiteServices:
    return SiteServices(
        build_download_config=lambda **_kwargs: {},
        download_media=lambda *_args, **_kwargs: False,
        output_template=lambda stem: f"{stem}.%(ext)s",
        record_download=injected("record_download", record_download),
        embed_if_supported=injected("embed_if_supported", embed_if_supported),
    )


def _client():
    """Sesión de curl_cffi con huella de Chrome (Cloudflare)."""
    global _session
    if _session is None:
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:  # pragma: no cover - depende del entorno
            raise RuntimeError(MISSING_DEPENDENCY) from exc
        _session = curl_requests.Session(impersonate="chrome")
    return _session


def can_handle(url: str, html_content: str | None) -> bool:
    """Detecta HLS con segmentos de imagen (JPEG/PNG) servidos como MPEG-TS.

    No basta con que la página use Cloudflare o tenga una playlist `.m3u8`:
    debe haber una referencia explícita a segmentos `.jpeg` o `.png` en el HTML
    o en alguna de las URLs de playlist detectadas.
    """
    if not html_content:
        return False
    sources = extract_sources(html_content)
    if not sources:
        return False
    texts = [html_content]
    unpacked = unpack_packed_js(html_content)
    if unpacked:
        texts.append(unpacked)
    for text in texts:
        normalized = text.replace("\\/", "/").replace("&amp;", "&")
        if _has_image_segment_reference(normalized):
            return True
    return any(_has_image_segment_reference(source) for source in sources)


def http_get(url: str, *, timeout: float = 30, referer: str | None = None) -> str | None:
    """GET tolerante a Cloudflare. Devuelve el texto o None."""
    headers = {
        "Referer": referer or _origin(url),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        response = _client().get(url, headers=headers, timeout=timeout)
    except RuntimeError:
        raise
    except Exception:  # noqa: BLE001 - red caída, TLS, etc.
        return None
    try:
        if response.status_code != 200:
            return None
        return response.text
    finally:
        response.close()


def extract_title(html: str) -> str:
    """Título del vídeo desde `og:title` (o `<title>`)."""
    for pattern in (
        r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)',
        r"<title>(.+?)</title>",
    ):
        match = re.search(pattern, html, re.DOTALL | re.IGNORECASE)
        if match:
            title = unescape(match.group(1)).strip()
            if title:
                return title
    return "video"


def extract_sources(html: str) -> list[str]:
    """URLs HLS del reproductor; la playlist maestra (`playlist.m3u8`) primero."""
    if not html:
        return []
    text = unpack_packed_js(html) or html
    text = text.replace("\\/", "/").replace("&amp;", "&")

    masters: list[str] = []
    others: list[str] = []

    def add(target: list[str], url: str) -> None:
        url = url.strip().rstrip(".,;)]}'\"")
        if url.startswith(("http://", "https://")) and url not in masters and url not in others:
            target.append(url)

    for _key, url in _SOURCE_RE.findall(text):
        add(masters if "playlist.m3u8" in url.lower() else others, url)
    for url in _M3U8_RE.findall(text):
        add(masters if "playlist.m3u8" in url.lower() else others, url)

    return masters + others


def _page_getter(page_url: str):
    return lambda target: http_get(target, referer=page_url)


def _print_formats(sources: list[str], *, page_url: str) -> None:
    """Muestra las resoluciones de la playlist sin descargar nada."""
    get_text = _page_getter(page_url)
    for source in sources:
        text = get_text(source)
        if not text:
            continue
        variants = parse_variants(text, source)
        print(f"\n[{urlparse(source).netloc}] {source[:100]}")
        if not variants:
            print("  Playlist de segmentos: una sola calidad (sin variantes).")
            return
        duration = playlist_duration(variants, get_text)
        print_variants(variants, duration)
        return
    print("\nNo se pudo leer la playlist del reproductor.")


def _prompt_height(sources: list[str], *, page_url: str) -> int | None:
    """Pregunta la resolución; devuelve la altura elegida (o None = mejor)."""
    get_text = _page_getter(page_url)
    for source in sources:
        variants = variants_from(source, get_text)
        if variants:
            return prompt_variant_height(variants)
    return None


def _resolve_segments(sources: list[str], *, page_url: str, height: int | None) -> list[str] | None:
    """Segmentos de la primera fuente que resuelva, con la altura pedida."""
    get_text = _page_getter(page_url)
    for source in sources:
        segments = resolve_segments(source, get_text, max_height=height)
        if segments:
            return segments
    return None


def probe(url: str) -> dict[str, Any]:
    """Metadatos y calidades sin descargar (para `probe --json`)."""
    html = http_get(url)
    if not html:
        raise RuntimeError("Error al acceder a la página (puede que Cloudflare la bloquee).")
    sources = extract_sources(html)
    if not sources:
        raise RuntimeError("No se encontró ninguna lista HLS en el reproductor.")

    get_text = _page_getter(url)
    for source in sources:
        text = get_text(source)
        if not text:
            continue
        variants = parse_variants(text, source)
        duration = playlist_duration(variants, get_text) if variants else 0.0
        return {
            "site": "jpeg-hls",
            "url": url,
            "title": extract_title(html),
            "source": source,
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
    raise RuntimeError("No se pudo leer la playlist del reproductor.")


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
    print("\nDetectado proveedor HLS con segmentos JPEG. Extrayendo reproductor...")

    try:
        html = http_get(url)
    except RuntimeError as exc:
        print(f"\n{exc}")
        return 1
    if not html:
        print("Error al acceder a la página (puede que Cloudflare la bloquee).")
        return 1

    title = extract_title(html)
    print(f"\nTítulo: {title}")

    sources = extract_sources(html)
    if not sources:
        print("No se encontró ninguna lista HLS en el reproductor.")
        return 1
    print(f"\nFuente HLS: {sources[0][:110]}")

    if list_formats:
        print("\n=== RESOLUCIONES DISPONIBLES ===")
        _print_formats(sources, page_url=url)
        return 0

    if interactive and height is None and sys.stdin.isatty():
        height = _prompt_height(sources, page_url=url)
        if height:
            print(f"Resolución seleccionada: {height}p")

    safe_title = sanitize_filename(
        title,
        max_length=min(80, max_filename_length(downloads_dir)),
        fallback="video",
    )
    output = unique_path(downloads_dir / f"{safe_title}.mp4")
    workdir = Path(tempfile.mkdtemp(prefix="vd-jpeg-hls-"))
    headers = {"Referer": url, "Origin": _origin(url)}
    get_text = _page_getter(url)

    def refresh() -> list[str] | None:
        """Re-resuelve página y playlist: los tokens del CDN caducan."""
        fresh_html = http_get(url)
        if not fresh_html:
            return None
        fresh_sources = extract_sources(fresh_html)
        if not fresh_sources:
            return None
        return _resolve_segments(fresh_sources, page_url=url, height=height)

    try:
        if not looks_wrapped(sources[0], get_text=get_text, headers=headers):
            print("La fuente no parece un HLS de segmentos MPEG-TS.")
            return 1
        print("  Segmentos MPEG-TS detectados; descargando...")
        ok = download_wrapped(
            sources[0],
            output,
            get_text=get_text,
            headers=headers,
            workdir=workdir,
            concurrency=12,
            max_height=height,
            refresh_segments=refresh,
        )
        if not ok:
            return 1
        if embed_tags:
            deps.embed_if_supported(output, title=title, genre=genre, tags=tags)
        deps.record_download(
            url=url,
            title=title,
            site="jpeg-hls",
            path=output,
            height=height,
            server=server,
            genre=genre,
            tags=tags,
            embed_tags=embed_tags,
        )
        print(f"\nArchivo guardado: {output.resolve()}")
        print("\nDescarga completada con [jpeg-hls].")
        return 0
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


class JpegHlsProvider:
    """Proveedor de tecnología HLS con segmentos JPEG y evasión de Cloudflare."""

    name = "jpeg-hls"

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
        del cookiefile, server
        return probe(url)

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
