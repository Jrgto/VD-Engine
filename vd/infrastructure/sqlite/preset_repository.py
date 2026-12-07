"""Adaptador SQLite para los presets de descarga y conversión."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from ...config import PRESETS_DB, Settings
from ...sqlite_utils import connect_database

MAX_NAME_LENGTH = 60
MAX_PRESETS = 200
KINDS = ("download", "convert")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    settings TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_presets_kind_name
    ON presets(kind, name COLLATE NOCASE);
"""


def normalize_name(value: str) -> str:
    """Limpia el nombre del preset y limita su longitud."""
    text = " ".join(str(value).replace("\x00", " ").split())
    return text[:MAX_NAME_LENGTH].strip()


def clean_settings(settings: Any) -> dict[str, Any]:
    """Normaliza los ajustes a un diccionario con claves de texto."""
    if not isinstance(settings, dict):
        return {}
    return {str(key): value for key, value in settings.items() if isinstance(key, str)}


def _row_to_preset(row: sqlite3.Row) -> dict[str, Any]:
    try:
        settings = json.loads(row["settings"] or "{}")
    except (TypeError, ValueError):
        settings = {}
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "kind": str(row["kind"]),
        "settings": clean_settings(settings),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


class SQLitePresetRepository:
    """Implementación SQLite del puerto ``PresetRepository``."""

    def __init__(
        self, db_path: Path | str | None = None, *, settings: Settings | None = None
    ) -> None:
        if db_path is not None:
            self._db_path = Path(db_path).expanduser()
        elif settings is not None:
            self._db_path = settings.presets_db.expanduser()
        else:
            self._db_path = PRESETS_DB.expanduser()

    @property
    def db_path(self) -> Path:
        """Ruta efectiva de la base de datos."""
        return self._db_path

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        path = self._db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect_database(path, _SCHEMA)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def get_all(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        """Devuelve los presets, opcionalmente filtrados por tipo."""
        try:
            with self._session() as connection:
                if kind in KINDS:
                    rows = connection.execute(
                        "SELECT * FROM presets WHERE kind = ? "
                        "ORDER BY name COLLATE NOCASE ASC LIMIT ?",
                        (kind, MAX_PRESETS),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        "SELECT * FROM presets ORDER BY kind ASC, name COLLATE NOCASE ASC LIMIT ?",
                        (MAX_PRESETS,),
                    ).fetchall()
                return [_row_to_preset(row) for row in rows]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron leer los presets: {exc}", file=sys.stderr)
            return []

    def get_by_id(self, preset_id: int) -> dict[str, Any] | None:
        """Devuelve un preset concreto."""
        try:
            with self._session() as connection:
                row = connection.execute(
                    "SELECT * FROM presets WHERE id = ?", (int(preset_id),)
                ).fetchone()
                return _row_to_preset(row) if row is not None else None
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer el preset: {exc}", file=sys.stderr)
            return None

    def save(self, *, name: str, kind: str, settings: dict[str, Any]) -> dict[str, Any] | None:
        """Crea o actualiza un preset con el mismo nombre y tipo. Nunca lanza."""
        clean_name = normalize_name(name)
        if not clean_name or kind not in KINDS:
            return None
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            payload = json.dumps(clean_settings(settings), ensure_ascii=False)
        except (TypeError, ValueError):
            return None
        try:
            with self._session() as connection:
                connection.execute(
                    """
                    INSERT INTO presets (created_at, updated_at, name, kind, settings)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(kind, name) DO UPDATE SET
                        updated_at = excluded.updated_at,
                        settings = excluded.settings
                    """,
                    (now, now, clean_name, kind, payload),
                )
                row = connection.execute(
                    "SELECT * FROM presets WHERE kind = ? AND name = ? COLLATE NOCASE",
                    (kind, clean_name),
                ).fetchone()
                if row is None:
                    return None
                return _row_to_preset(row)
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo guardar el preset: {exc}", file=sys.stderr)
            return None

    def delete(self, preset_id: int) -> bool:
        """Borra un preset; devuelve si existía."""
        try:
            with self._session() as connection:
                cursor = connection.execute("DELETE FROM presets WHERE id = ?", (int(preset_id),))
                return cursor.rowcount > 0
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo borrar el preset: {exc}", file=sys.stderr)
            return False

    def clear(self) -> int:
        """Vacía los presets y devuelve cuántos había."""
        try:
            with self._session() as connection:
                row = connection.execute("SELECT COUNT(*) AS total FROM presets").fetchone()
                total = int(row["total"]) if row is not None else 0
                connection.execute("DELETE FROM presets")
                return total
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron vaciar los presets: {exc}", file=sys.stderr)
            return 0
