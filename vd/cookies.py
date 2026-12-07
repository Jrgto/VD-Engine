"""Selección y conversión de archivos de cookies (Netscape)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import COOKIE_PRESETS, COOKIES_DIR, ensure_cookie_dir

_ALIASES = {
    "x": "1",
    "twitter": "1",
    "x/twitter": "1",
    "youtube": "2",
    "yt": "2",
}


def cookie_preset_for_url(url: str) -> tuple[str, str, Path] | None:
    """Devuelve (etiqueta, alias, archivo) para YouTube o X/Twitter.

    El alias es el que acepta `--cookies`; el archivo puede no existir todavía.
    """
    target = url if "://" in url else f"https://{url}"
    try:
        host = (urlparse(target).hostname or "").lower()
    except ValueError:
        return None

    if host in {"youtu.be", "youtube.com", "youtube-nocookie.com"} or host.endswith(
        (".youtube.com", ".youtube-nocookie.com")
    ):
        label, path = COOKIE_PRESETS["2"]
        return label, "youtube", path
    if host in {"x.com", "twitter.com", "t.co"} or host.endswith((".x.com", ".twitter.com")):
        label, path = COOKIE_PRESETS["1"]
        return label, "x", path
    return None


def resolve_cookie_arg(
    value: str | None,
    *,
    presets: Mapping[str, tuple[str, Path]] | None = None,
) -> Path | None:
    """Convierte un valor de CLI ('x', 'youtube', 'none' o ruta) en Path."""
    if not value:
        return None
    key = value.strip()
    if key.lower() in {"none", "no", "ninguno", "-"}:
        return None
    available = COOKIE_PRESETS if presets is None else presets
    preset = _ALIASES.get(key.lower(), key)
    if preset in available:
        return available[preset][1]
    return Path(key).expanduser()


def prompt_cookie_file(cookies_dir: Path = COOKIES_DIR) -> Path | None:
    """Pregunta al usuario si quiere usar cookies y cuáles."""
    answer = input("\n¿Usar cookies? (s/n): ").strip().lower()
    if answer not in {"s", "y", "si", "sí"}:
        return None

    print()
    for key, (label, _) in COOKIE_PRESETS.items():
        print(f"{key} - {label}")
    print("3 - Ruta manual")

    option = input("\nSeleccione opción: ").strip()
    if option == "3":
        raw = input("Ruta cookies.txt: ").strip().strip('"')
        path = Path(raw).expanduser() if raw else None
    elif option in COOKIE_PRESETS:
        path = COOKIE_PRESETS[option][1]
    else:
        print("Opción inválida; se continúa sin cookies.")
        return None

    if path is None:
        return None
    if not path.exists():
        # Permitir que el usuario cree el archivo después, pero avisar claro.
        ensure_cookie_dir(cookies_dir)
        print(f"No se encontró el archivo de cookies: {path}")
        return None
    print(f"Cookies cargadas: {path}")
    return path


def load_netscape_cookies(path: Path | str) -> list[dict]:
    """Lee un cookies.txt (Netscape) y lo devuelve en formato Playwright."""
    cookies: list[dict] = []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, cookie_path, secure, expires, name, value = parts[:7]
        try:
            expires_ts = int(float(expires))
        except ValueError:
            expires_ts = 0
        cookie: dict = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": cookie_path or "/",
            "secure": secure.upper() == "TRUE",
            "httpOnly": False,
        }
        if expires_ts > 0:
            cookie["expires"] = expires_ts
        cookies.append(cookie)
    return cookies


def write_netscape_cookies(cookies: list[dict], path: Path | str) -> Path:
    """Escribe cookies de Playwright como cookies.txt compatible con yt-dlp."""
    path = Path(path)
    lines = ["# Netscape HTTP Cookie File", ""]
    for cookie in cookies:
        domain = cookie.get("domain", "") or ""
        if domain and not domain.startswith("."):
            domain = "." + domain
        expires = cookie.get("expires") or 0
        try:
            expires = int(float(expires))
        except (TypeError, ValueError):
            expires = 0
        if expires <= 0:
            expires = 9999999999  # cookie de sesión
        lines.append(
            "\t".join(
                [
                    domain,
                    "TRUE",
                    cookie.get("path", "/") or "/",
                    "TRUE" if cookie.get("secure") else "FALSE",
                    str(expires),
                    cookie.get("name", ""),
                    cookie.get("value", ""),
                ]
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def cookie_choices(
    *, presets: Mapping[str, tuple[str, Path]] | None = None
) -> list[dict[str, Any]]:
    """Opciones de cookies que muestra la interfaz web."""
    available = COOKIE_PRESETS if presets is None else presets
    choices = []
    for alias, key in (("x", "1"), ("youtube", "2")):
        label, path = available[key]
        choices.append({"value": alias, "label": label, "exists": path.is_file()})
    return choices
