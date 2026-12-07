"""Comprobación tolerante de actualizaciones de ``yt-dlp``.

Consulta la versión publicada en PyPI con un tiempo de espera corto y guarda el
resultado en memoria durante unas horas. La interfaz usa esta información para
avisar de una actualización disponible sin bloquearse si no hay red.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from .downloader import version_tuple

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
CACHE_SECONDS = 6 * 60 * 60
DEFAULT_TIMEOUT = 3.0

_lock = threading.Lock()
_cache: dict[str, Any] = {"checked_at": 0.0, "data": None}


def installed_version() -> str | None:
    """Versión instalada de yt-dlp, o None si no se puede determinar."""
    try:
        return version("yt-dlp")
    except PackageNotFoundError:
        return None


def fetch_latest_version(timeout: float = DEFAULT_TIMEOUT) -> str:
    """Última versión publicada en PyPI. Lanza si la consulta falla."""
    request = urllib.request.Request(
        PYPI_URL,
        headers={"User-Agent": "vd-update-check", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310 - URL fija de PyPI
        payload = json.loads(response.read().decode("utf-8"))
    return str(payload["info"]["version"])


def check_update(*, force: bool = False, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Compara la versión instalada con la de PyPI usando una caché corta."""
    now = time.monotonic()
    with _lock:
        cached = _cache.get("data")
        checked_at = float(_cache.get("checked_at") or 0.0)
        if cached is not None and not force and now - checked_at < CACHE_SECONDS:
            return dict(cached)

    installed = installed_version()
    latest: str | None = None
    error: str | None = None
    try:
        latest = fetch_latest_version(timeout)
    except Exception as exc:  # noqa: BLE001 - el aviso nunca debe romper la web
        error = str(exc)

    update_available = False
    if latest:
        latest_tuple = version_tuple(latest)
        installed_tuple = version_tuple(installed) if installed else ()
        update_available = bool(latest_tuple) and (
            not installed_tuple or latest_tuple > installed_tuple
        )

    data: dict[str, Any] = {
        "installed": installed,
        "latest": latest,
        "update_available": update_available,
        "error": error,
        "checked_at": time.time(),
    }
    with _lock:
        _cache["checked_at"] = time.monotonic()
        _cache["data"] = dict(data)
    return data


def reset_cache() -> None:
    """Olvida la caché (útil en pruebas)."""
    with _lock:
        _cache["checked_at"] = 0.0
        _cache["data"] = None
