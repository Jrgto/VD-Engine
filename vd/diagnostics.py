"""Diagnóstico del entorno de ejecución.

La comprobación se usa desde el CLI (``vd check``) y desde la API web
(``/api/check``). Vive en un módulo de servicio para que la capa web no dependa
del CLI.
"""

from __future__ import annotations

import contextlib
import io
import platform
import shutil
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from . import __version__, downloader
from .config import COOKIES_DIR, DOWNLOADS_DIR, Settings
from .util import format_size


def package_version(name: str) -> str:
    """Versión instalada de un paquete o ``NO INSTALADO``."""
    try:
        return version(name)
    except PackageNotFoundError:
        return "NO INSTALADO"


def check_diagnostics(settings: Settings | None = None) -> int:
    """Imprime el diagnóstico y devuelve 0 si las herramientas críticas están."""
    downloads_dir = settings.downloads_dir if settings is not None else DOWNLOADS_DIR
    cookies_dir = settings.cookies_dir if settings is not None else COOKIES_DIR
    print("\n=== DIAGNÓSTICO ===")
    print(f"Python: {platform.python_version()}")
    print(f"vd: {__version__}")
    ytdlp = package_version("yt-dlp")
    print(f"yt-dlp: {ytdlp}")
    if ytdlp != "NO INSTALADO" and not downloader.ytdlp_version_ok(ytdlp):
        print(f"  AVISO: se recomienda yt-dlp >= {downloader.MIN_YTDLP_LABEL}")
    ejs = package_version("yt-dlp-ejs")
    print(f"yt-dlp-ejs: {ejs}")
    print(f"cloudscraper: {package_version('cloudscraper')}")
    print(f"curl_cffi: {package_version('curl_cffi')}")
    print(f"playwright: {package_version('playwright')}")

    critical_ok = True
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        print(f"{tool}: {path or 'NO ENCONTRADO'}")
        critical_ok = critical_ok and bool(path)

    node = shutil.which("node")
    node_ok = node is not None
    if node:
        print(f"node: {node}")
        if Path(node).is_file():
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                result = subprocess.run(  # nosec B603 - argumentos fijos, sin shell
                    [node, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                node_version = result.stdout.strip()
                if result.returncode == 0 and node_version:
                    print(f"  versión: {node_version}")
                    major = downloader.version_tuple(node_version.removeprefix("v"))
                    if major and major[0] < 20:
                        node_ok = False
                        print("  AVISO: se recomienda Node.js 20+")
    else:
        print("node: NO ENCONTRADO (necesario para YouTube con cookies)")

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            chromium = pw.chromium.executable_path
        print(
            f"chromium: {chromium if chromium and Path(chromium).exists() else 'NO INSTALADO (playwright install chromium)'}"
        )
    except ImportError:
        print("chromium: NO DISPONIBLE (falta playwright)")
    except Exception as exc:  # noqa: BLE001
        print(f"chromium: error al comprobar ({exc})")

    print(f"\nDescargas: {downloads_dir}")
    try:
        downloads_dir.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(downloads_dir)
        print(f"Espacio libre: {format_size(usage.free)}")
    except OSError as exc:
        print(f"No se pudo acceder a la carpeta de descargas: {exc}")

    print(f"\nCarpeta de cookies: {cookies_dir}")
    for name in ("x_cookies.txt", "youtube_cookies.txt"):
        cookie_path = cookies_dir / name
        print(f"  {name}: {'OK' if cookie_path.exists() else 'no encontrado'}")

    missing: list[str] = []
    if ytdlp == "NO INSTALADO":
        missing.append("yt-dlp")
    elif not downloader.ytdlp_version_ok(ytdlp):
        missing.append(f"yt-dlp >= {downloader.MIN_YTDLP_LABEL}")
    if ejs == "NO INSTALADO":
        missing.append("yt-dlp-ejs")
    if not node_ok:
        missing.append("Node.js 20+")

    if missing:
        print(f"\nYouTube: faltan {', '.join(missing)}")
    elif not (cookies_dir / "youtube_cookies.txt").exists():
        print("\nYouTube: dependencias listas; faltan cookies (opcional para vídeos públicos)")
    else:
        print("\nYouTube: listo (yt-dlp, yt-dlp-ejs, Node.js y cookies)")

    return 0 if critical_ok else 1


def run_diagnostics(settings: Settings | None = None) -> dict[str, Any]:
    """Ejecuta el diagnóstico y devuelve el resultado listo para la API."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = check_diagnostics(settings)
    return {"ok": code == 0, "text": buffer.getvalue()}
