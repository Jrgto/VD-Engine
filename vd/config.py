"""Configuración central de VD.

Las rutas se resuelven una sola vez a partir del entorno y se agrupan en
``Settings``. El composition root (CLI/web) crea o recibe un ``Settings`` y lo
inyecta en los repositorios y servicios que lo necesitan. Las constantes
históricas se mantienen como alias de la configuración por defecto para no
romper imports existentes.

Variables de entorno admitidas:
- ``VD_DATA_DIR``: carpeta de datos (bases SQLite).
- ``VD_DOWNLOADS``: carpeta de descargas.
- ``VD_COOKIES``: carpeta de cookies.
- ``VD_HISTORY_DB``, ``VD_QUEUE_DB``, ``VD_PRESETS_DB``, ``VD_SCHEDULES_DB``:
  rutas concretas de cada base de datos.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env_path(env: Mapping[str, str], name: str, default: Path) -> Path:
    """Ruta del entorno, expandida, o el valor por defecto."""
    value = env.get(name)
    return Path(value).expanduser() if value else default


def _default_base_dir(env: Mapping[str, str]) -> Path:
    """Carpeta de usuario para datos, descargas y cookies.

    En Windows se usa ``%LOCALAPPDATA%\\VD``; en el resto de sistemas,
    ``~/.local/share/vd``.
    """
    if sys.platform == "win32":
        local = env.get("LOCALAPPDATA") or env.get("APPDATA")
        if local:
            return Path(local) / "VD"
    return Path.home() / ".local" / "share" / "vd"


@dataclass(frozen=True, slots=True)
class Settings:
    """Rutas y opciones de instalación, inyectables en toda la aplicación."""

    root: Path
    data_dir: Path
    downloads_dir: Path
    cookies_dir: Path
    history_db: Path
    queue_db: Path
    presets_db: Path
    schedules_db: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Construye la configuración leyendo variables de entorno."""
        values = os.environ if env is None else env
        base = _default_base_dir(values)
        data_dir = _env_path(values, "VD_DATA_DIR", base / "data")
        return cls(
            root=ROOT,
            data_dir=data_dir,
            downloads_dir=_env_path(values, "VD_DOWNLOADS", base / "downloads"),
            cookies_dir=_env_path(values, "VD_COOKIES", base / "cookies"),
            history_db=_env_path(values, "VD_HISTORY_DB", data_dir / "historial.db"),
            queue_db=_env_path(values, "VD_QUEUE_DB", data_dir / "cola.db"),
            presets_db=_env_path(values, "VD_PRESETS_DB", data_dir / "presets.db"),
            schedules_db=_env_path(values, "VD_SCHEDULES_DB", data_dir / "programaciones.db"),
        )

    @property
    def cookie_presets(self) -> dict[str, tuple[str, Path]]:
        """Opciones del menú de cookies: (etiqueta, archivo)."""
        return {
            "1": ("X/Twitter", self.cookies_dir / "x_cookies.txt"),
            "2": ("YouTube", self.cookies_dir / "youtube_cookies.txt"),
        }


DEFAULT_SETTINGS = Settings.from_env()

# Alias de compatibilidad para el código y las pruebas que aún los importan.
DOWNLOADS_DIR = DEFAULT_SETTINGS.downloads_dir
COOKIES_DIR = DEFAULT_SETTINGS.cookies_dir
DATA_DIR = DEFAULT_SETTINGS.data_dir
HISTORY_DB = DEFAULT_SETTINGS.history_db
QUEUE_DB = DEFAULT_SETTINGS.queue_db
PRESETS_DB = DEFAULT_SETTINGS.presets_db
SCHEDULES_DB = DEFAULT_SETTINGS.schedules_db
COOKIE_PRESETS = DEFAULT_SETTINGS.cookie_presets


def get_settings() -> Settings:
    """Configuración resuelta del entorno actual.

    No se cachea para que los tests y los despliegues puedan cambiar las
    variables de entorno antes de arrancar.
    """
    return Settings.from_env()


def ensure_dirs(downloads_dir: Path | None = None) -> Path:
    """Crea la carpeta de descargas si no existe y la devuelve."""
    target = downloads_dir or DOWNLOADS_DIR
    target.mkdir(parents=True, exist_ok=True)
    return target


def ensure_cookie_dir(cookies_dir: Path | None = None) -> Path:
    """Crea la carpeta de cookies si no existe y la devuelve."""
    target = cookies_dir or COOKIES_DIR
    target.mkdir(parents=True, exist_ok=True)
    return target
