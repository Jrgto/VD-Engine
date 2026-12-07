"""Fachada de compatibilidad para los presets.

La implementación real vive en
``vd.infrastructure.sqlite.preset_repository.SQLitePresetRepository``. Estas
funciones se mantienen para el código existente y las pruebas que todavía usan
la API funcional histórica.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .infrastructure.sqlite.preset_repository import (
    KINDS,
    MAX_NAME_LENGTH,
    MAX_PRESETS,
    SQLitePresetRepository,
    clean_settings,
    normalize_name,
)

__all__ = [
    "KINDS",
    "MAX_NAME_LENGTH",
    "MAX_PRESETS",
    "clear_presets",
    "database_path",
    "delete_preset",
    "get_preset",
    "list_presets",
    "normalize_name",
    "save_preset",
]


def _clean_settings(settings: Any) -> dict[str, Any]:
    """Compatibilidad con el helper privado histórico."""
    return clean_settings(settings)


def database_path(db_path: Path | str | None = None) -> Path:
    """Ruta efectiva de la base de datos (permite sobrescribirla en pruebas)."""
    return SQLitePresetRepository(db_path).db_path


def save_preset(
    *,
    name: str,
    kind: str,
    settings: dict[str, Any],
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Crea o actualiza un preset con el mismo nombre y tipo. Nunca lanza."""
    return SQLitePresetRepository(db_path).save(name=name, kind=kind, settings=settings)


def list_presets(
    *, kind: str | None = None, db_path: Path | str | None = None
) -> list[dict[str, Any]]:
    """Devuelve los presets, opcionalmente filtrados por tipo."""
    return SQLitePresetRepository(db_path).get_all(kind=kind)


def get_preset(preset_id: int, *, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Devuelve un preset concreto."""
    return SQLitePresetRepository(db_path).get_by_id(preset_id)


def delete_preset(preset_id: int, *, db_path: Path | str | None = None) -> bool:
    """Borra un preset; devuelve si existía."""
    return SQLitePresetRepository(db_path).delete(preset_id)


def clear_presets(*, db_path: Path | str | None = None) -> int:
    """Vacía los presets y devuelve cuántos había."""
    return SQLitePresetRepository(db_path).clear()
