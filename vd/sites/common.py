"""Utilidades compartidas por los proveedores de tecnología de streaming.

Los proveedores comparten la presentación de calidades y la selección de
resolución. Tenerlo en un solo sitio evita que sus menús se desincronicen.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, TypeVar, cast
from urllib.parse import urlparse

from ..util import format_duration, format_size
from ..wrapped_hls import (
    Variant,
    duration_from_playlist,
    estimate_size,
    parse_variants,
    pick_variant,
)

T = TypeVar("T")


def injected(name: str, value: T | None) -> T:
    """Devuelve una dependencia inyectada o falla con un error explícito.

    Sustituye a los ``assert`` de la capa de compatibilidad: estos
    desaparecen con ``python -O`` y dejarían pasar un ``None`` hasta el
    momento de usarlo.
    """
    if value is None:
        raise RuntimeError(f"La dependencia '{name}' no ha sido inyectada en el sitio.")
    return value


def origin(url: str) -> str:
    """Esquema + host, para la cabecera `Origin`."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


_MEDIA_SUFFIXES = (
    ".m3u8",
    ".mp4",
    ".m4v",
    ".webm",
    ".mkv",
    ".ts",
    ".mp3",
    ".m4a",
    ".aac",
    ".flac",
    ".wav",
    ".jpeg",
    ".jpg",
    ".png",
    ".gif",
    ".webp",
)

_scraper: object | None = None


def looks_like_media(url: str) -> bool:
    """Evita descargar un archivo de medios solo para inspeccionar la página."""
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    return path.endswith(_MEDIA_SUFFIXES)


def fetch_page_html(url: str, *, timeout: float = 20) -> str | None:
    """Obtiene el HTML de una página para detectar su tecnología.

    Prueba primero `curl_cffi` con huella de Chrome (páginas protegidas por
    Cloudflare) y después `cloudscraper`. Los fallos de red se ignoran: el
    descargador genérico decidirá si puede manejar la URL.
    """
    if looks_like_media(url):
        return None
    headers = {"Accept-Language": "en-US,en;q=0.9"}
    try:
        from curl_cffi import requests as curl_requests

        session: Any = curl_requests.Session(impersonate="chrome")
        try:
            response = session.get(url, headers=headers, timeout=timeout)
            try:
                if response.status_code == 200:
                    return response.text
            finally:
                response.close()
        finally:
            session.close()
    except Exception:  # noqa: BLE001 - detección opcional
        session = None

    global _scraper
    try:
        import cloudscraper

        if _scraper is None:
            _scraper = cloudscraper.create_scraper()
        scraper = cast(Any, _scraper)
        response = scraper.get(url, headers=headers, timeout=timeout)
        try:
            if response.status_code == 200:
                return response.text
        finally:
            response.close()
    except Exception:  # noqa: BLE001 - detección opcional
        scraper = None
    return None


def variants_from(url: str, get_text: Callable[[str], str | None]) -> list[Variant]:
    """Variantes de una playlist maestra, o [] si no responde."""
    text = get_text(url)
    if not text:
        return []
    return parse_variants(text, url)


def playlist_duration(variants: list[Variant], get_text: Callable[[str], str | None]) -> float:
    """Duración tomando como muestra la playlist de la primera variante."""
    if not variants:
        return 0.0
    return duration_from_playlist(get_text(variants[0].url) or "")


def print_variants(variants: list[Variant], duration: float = 0.0) -> None:
    """Lista las variantes con duración, tamaño máximo y elección."""
    if duration:
        print(f"  Duración: {format_duration(duration)}")
    for variant in variants:
        estimate = estimate_size(variant.bandwidth, duration)
        suffix = f"  máx. ~{format_size(estimate)}" if estimate else ""
        print(f"  {variant.label}{suffix}")
    best = pick_variant(variants)
    if best:
        print(f"  -> se descargaría: {best.resolution}")


def prompt_variant_height(variants: list[Variant]) -> int | None:
    """Menú de resolución; devuelve la altura elegida o None (la mejor)."""
    if len(variants) <= 1:
        return None
    ordered = sorted(variants, key=lambda v: (v.height or 0, v.bandwidth), reverse=True)
    print("\n=== RESOLUCIONES DISPONIBLES ===")
    print("0 - Mejor disponible")
    for index, variant in enumerate(ordered, start=1):
        print(f"{index} - {variant.label}")
    choice = input("\nSeleccione resolución [0]: ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(ordered):
        return ordered[int(choice) - 1].height
    return None


def to_base36(number: int) -> str:
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    if number <= 0:
        return "0"
    digits = []
    while number:
        number, rem = divmod(number, 36)
        digits.append(chars[rem])
    return "".join(reversed(digits))


def packer_token(number: int, radix: int) -> str:
    """Token tal y como lo genera el packer de Dean Edwards.

    Para radix 36 es base36; para 62 usa A-Z tras 0-9a-z, igual que la
    función `e(c)` del propio script empaquetado.
    """
    if radix <= 0:
        radix = 36
    prefix = "" if number < radix else packer_token(number // radix, radix)
    rem = number % radix
    char = chr(rem + 29) if rem > 35 else "0123456789abcdefghijklmnopqrstuvwxyz"[rem]
    return prefix + char


def unpack_packed_js(html: str) -> str:
    """Desempaqueta el JS del tipo Dean Edwards (players ofuscados).

    No ejecuta nada: solo sustituye los tokens base36 por el diccionario.
    """
    unpacked: list[str] = []
    for func in re.finditer(
        r"function\s*\(\s*p\s*,\s*a\s*,\s*c\s*,\s*k\s*,\s*e\s*,\s*d\s*\)\s*\{",
        html,
    ):
        tail = html[func.end() :]
        args_start = re.search(r"\}\s*\(\s*'", tail)
        if not args_start:
            continue
        after = tail[args_start.end() :]

        header = re.search(r"'\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*'", after)
        if not header:
            continue
        packed = after[: header.start()]
        radix = int(header.group(1)) or 36
        count = int(header.group(2))

        after_count = after[header.end() :]
        dict_end = re.search(r"'\s*\.\s*split\s*\(\s*'([^']*)'", after_count)
        if not dict_end:
            continue
        dictionary = after_count[: dict_end.start()].split(dict_end.group(1))

        result = packed
        for index in range(count - 1, -1, -1):
            if index >= len(dictionary):
                continue
            if not dictionary[index]:
                continue
            token = packer_token(index, radix)

            def replace_token(_match: re.Match[str], value: str = dictionary[index]) -> str:
                return value

            result = re.sub(
                r"\b" + re.escape(token) + r"\b",
                replace_token,
                result,
            )
        unpacked.append(result)
    return "\n".join(unpacked)
