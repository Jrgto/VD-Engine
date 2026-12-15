"""Adaptador SQLite para el historial de descargas y conversiones."""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ...config import HISTORY_DB, Settings
from ...models import (
    ConversionQuery,
    ConversionRecord,
    HistoryEntry,
    HistoryQuery,
    SubtitleChoice,
    TagCount,
    normalize_subtitle_tracks,
    subtitle_tracks_from_json,
    subtitle_tracks_to_json,
)
from ...sqlite_utils import connect_database

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    title TEXT NOT NULL,
    site TEXT,
    source_url TEXT NOT NULL,
    path TEXT,
    size_bytes INTEGER,
    kind TEXT NOT NULL DEFAULT 'video',
    height INTEGER,
    subtitle TEXT,
    subtitle_auto INTEGER NOT NULL DEFAULT 0,
    subtitles TEXT,
    server TEXT,
    duration REAL,
    genre TEXT,
    rating INTEGER,
    status TEXT NOT NULL DEFAULT 'done',
    error TEXT,
    embed_tags INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at DESC);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS download_tags (
    download_id INTEGER NOT NULL REFERENCES downloads(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (download_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_download_tags_tag ON download_tags(tag_id);
CREATE TABLE IF NOT EXISTS conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    title TEXT,
    source_path TEXT NOT NULL,
    output_path TEXT,
    action TEXT NOT NULL,
    value TEXT,
    size_bytes INTEGER,
    duration REAL,
    status TEXT NOT NULL DEFAULT 'done',
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_conversions_created ON conversions(created_at DESC);
"""

_INSERT = """
INSERT INTO downloads (
    created_at, title, site, source_url, path, size_bytes,
    kind, height, subtitle, subtitle_auto, subtitles, server, duration, genre, rating,
    status, error, embed_tags
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_ORDERS = {
    "recent": "d.created_at DESC, d.id DESC",
    "oldest": "d.created_at ASC, d.id ASC",
    "title": "d.title COLLATE NOCASE ASC, d.id DESC",
    "size": "COALESCE(d.size_bytes, -1) DESC, d.id DESC",
    "duration": "COALESCE(d.duration, -1) DESC, d.id DESC",
    "genre": "COALESCE(d.genre, '') COLLATE NOCASE ASC, d.created_at DESC, d.id DESC",
    "rating": "COALESCE(d.rating, -1) DESC, d.created_at DESC, d.id DESC",
    "tag": (
        "(SELECT MIN(t.name) FROM download_tags dt "
        "JOIN tags t ON t.id = dt.tag_id "
        "WHERE dt.download_id = d.id) COLLATE NOCASE ASC, "
        "d.created_at DESC, d.id DESC"
    ),
}

_CONVERSION_ORDERS = {
    "recent": "c.created_at DESC, c.id DESC",
    "oldest": "c.created_at ASC, c.id ASC",
    "title": "COALESCE(c.title, '') COLLATE NOCASE ASC, c.id DESC",
    "size": "COALESCE(c.size_bytes, -1) DESC, c.id DESC",
}


def _migrate(connection: sqlite3.Connection) -> None:
    """Añade columnas nuevas a bases de datos creadas con versiones anteriores."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(downloads)")}
    if "genre" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN genre TEXT")
    if "subtitle" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN subtitle TEXT")
    if "subtitle_auto" not in columns:
        connection.execute(
            "ALTER TABLE downloads ADD COLUMN subtitle_auto INTEGER NOT NULL DEFAULT 0"
        )
    if "subtitles" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN subtitles TEXT")
        legacy_rows = connection.execute(
            "SELECT id, subtitle, subtitle_auto FROM downloads "
            "WHERE subtitle IS NOT NULL AND subtitle <> ''"
        ).fetchall()
        for row in legacy_rows:
            tracks = (
                SubtitleChoice(
                    language=str(row["subtitle"]),
                    automatic=bool(row["subtitle_auto"]),
                ),
            )
            connection.execute(
                "UPDATE downloads SET subtitles = ? WHERE id = ?",
                (subtitle_tracks_to_json(tracks), int(row["id"])),
            )
    if "server" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN server TEXT")
    if "rating" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN rating INTEGER")
    if "embed_tags" not in columns:
        connection.execute("ALTER TABLE downloads ADD COLUMN embed_tags INTEGER NOT NULL DEFAULT 0")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_downloads_genre ON downloads(genre)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_downloads_rating ON downloads(rating)")


def _where(query: HistoryQuery) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if query.site:
        clauses.append("d.site = ?")
        params.append(query.site)
    if query.query:
        like = f"%{query.query}%"
        clauses.append("(d.title LIKE ? OR d.source_url LIKE ? OR d.genre LIKE ?)")
        params.extend([like, like, like])
    if query.genre:
        clauses.append("d.genre = ? COLLATE NOCASE")
        params.append(query.genre)
    if query.date_from:
        clauses.append("substr(d.created_at, 1, 10) >= ?")
        params.append(str(query.date_from)[:10])
    if query.date_to:
        clauses.append("substr(d.created_at, 1, 10) <= ?")
        params.append(str(query.date_to)[:10])
    if query.min_size is not None:
        clauses.append("COALESCE(d.size_bytes, 0) >= ?")
        params.append(max(0, int(query.min_size)))
    if query.max_size is not None:
        clauses.append("COALESCE(d.size_bytes, 0) <= ?")
        params.append(max(0, int(query.max_size)))
    if query.min_rating is not None and query.min_rating > 0:
        clauses.append("COALESCE(d.rating, 0) >= ?")
        params.append(int(query.min_rating))
    if query.tags:
        placeholders = ",".join("?" for _ in query.tags)
        subquery = (
            "SELECT dt.download_id FROM download_tags dt "  # nosec B608 - placeholders internos
            "JOIN tags t ON t.id = dt.tag_id "
            f"WHERE t.name COLLATE NOCASE IN ({placeholders})"
        )
        if query.tag_mode == "all":
            subquery += " GROUP BY dt.download_id HAVING COUNT(DISTINCT t.name) = ?"
            params.extend([*query.tags, len(query.tags)])
        else:
            params.extend(query.tags)
        clauses.append(f"d.id IN ({subquery})")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def _conversion_where(query: ConversionQuery) -> tuple[str, list[Any]]:
    if not query.query:
        return "", []
    like = f"%{query.query}%"
    return (
        " WHERE (c.title LIKE ? OR c.source_path LIKE ? OR c.output_path LIKE ? "
        "OR c.action LIKE ? OR c.value LIKE ?)",
        [like, like, like, like, like],
    )


def _subtitles_from_row(row: sqlite3.Row) -> tuple[SubtitleChoice, ...]:
    """Lee la columna JSON y cae a las columnas antiguas si hace falta."""
    columns = row.keys()
    value = row["subtitles"] if "subtitles" in columns else None
    tracks = subtitle_tracks_from_json(value)
    if tracks:
        return tracks
    subtitle = row["subtitle"]
    if not subtitle:
        return ()
    return normalize_subtitle_tracks(
        (SubtitleChoice(language=str(subtitle), automatic=bool(row["subtitle_auto"])),)
    )


def _row_to_entry(row: sqlite3.Row, tags: tuple[str, ...] = ()) -> HistoryEntry:
    columns = row.keys()
    return HistoryEntry(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        title=str(row["title"]),
        site=row["site"],
        source_url=str(row["source_url"]),
        path=row["path"],
        size_bytes=row["size_bytes"],
        kind=str(row["kind"]),
        height=row["height"],
        subtitle=row["subtitle"],
        subtitle_auto=int(row["subtitle_auto"] or 0),
        server=row["server"],
        duration=row["duration"],
        genre=row["genre"],
        rating=row["rating"],
        status=str(row["status"]),
        error=row["error"],
        subtitles=_subtitles_from_row(row),
        tags=tags,
        embed_tags=bool(row["embed_tags"]) if "embed_tags" in columns else False,
    )


def _row_to_conversion(row: sqlite3.Row) -> ConversionRecord:
    return ConversionRecord(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        title=row["title"],
        source_path=str(row["source_path"]),
        output_path=row["output_path"],
        action=str(row["action"]),
        value=row["value"],
        size_bytes=row["size_bytes"],
        duration=row["duration"],
        status=str(row["status"]),
        error=row["error"],
    )


def _tag_ids(connection: sqlite3.Connection, tags: Sequence[str]) -> list[int]:
    ids: list[int] = []
    for tag in tags:
        connection.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
        row = connection.execute(
            "SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (tag,)
        ).fetchone()
        if row is not None:
            ids.append(int(row["id"]))
    return ids


def existing_tag_ids(connection: sqlite3.Connection, tags: Sequence[str]) -> list[int]:
    """Identificadores de etiquetas que ya existen (sin crearlas)."""
    if not tags:
        return []
    placeholders = ",".join("?" for _ in tags)
    rows = connection.execute(
        f"SELECT id FROM tags WHERE name COLLATE NOCASE IN ({placeholders})",  # nosec B608
        list(tags),
    ).fetchall()
    return [int(row["id"]) for row in rows]


def _clean_orphan_tags(connection: sqlite3.Connection) -> None:
    connection.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM download_tags)")


class SQLiteHistoryRepository:
    """Implementación SQLite del puerto ``HistoryRepository``."""

    def __init__(
        self, db_path: Path | str | None = None, *, settings: Settings | None = None
    ) -> None:
        if db_path is not None:
            self._db_path = Path(db_path).expanduser()
        elif settings is not None:
            self._db_path = settings.history_db.expanduser()
        else:
            self._db_path = HISTORY_DB.expanduser()

    @property
    def db_path(self) -> Path:
        """Ruta efectiva de la base de datos."""
        return self._db_path

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """Abre una conexión preparada con el esquema y las migraciones."""
        path = self._db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect_database(path, _SCHEMA, migrate=_migrate)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _fetch_entries(
        self, connection: sqlite3.Connection, rows: list[sqlite3.Row]
    ) -> list[HistoryEntry]:
        if not rows:
            return []
        ids = [int(row["id"]) for row in rows]
        placeholders = ",".join("?" for _ in ids)
        tag_rows = connection.execute(
            "SELECT dt.download_id, t.name FROM download_tags dt "  # nosec B608
            "JOIN tags t ON t.id = dt.tag_id "
            f"WHERE dt.download_id IN ({placeholders}) "
            "ORDER BY t.name COLLATE NOCASE",
            ids,
        ).fetchall()
        by_id: dict[int, list[str]] = {download_id: [] for download_id in ids}
        for tag_row in tag_rows:
            by_id[int(tag_row["download_id"])].append(str(tag_row["name"]))
        return [_row_to_entry(row, tuple(by_id.get(int(row["id"]), []))) for row in rows]

    def record_download(self, entry: HistoryEntry) -> int | None:
        """Guarda una descarga. Nunca lanza."""
        values = (
            entry.created_at,
            entry.title,
            entry.site,
            entry.source_url,
            entry.path,
            entry.size_bytes,
            entry.kind,
            entry.height,
            entry.subtitle,
            entry.subtitle_auto,
            subtitle_tracks_to_json(entry.subtitles),
            entry.server,
            entry.duration,
            entry.genre,
            entry.rating,
            entry.status,
            entry.error,
            int(bool(entry.embed_tags)),
        )
        try:
            with self.session() as connection:
                cursor = connection.execute(_INSERT, values)
                download_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
                if download_id is not None and entry.tags:
                    for tag_id in _tag_ids(connection, entry.tags):
                        connection.execute(
                            "INSERT OR IGNORE INTO download_tags (download_id, tag_id) "
                            "VALUES (?, ?)",
                            (download_id, tag_id),
                        )
                return download_id
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo guardar el historial: {exc}", file=sys.stderr)
            return None

    def record_conversion(self, record: ConversionRecord) -> int | None:
        """Guarda una conversión. Nunca lanza."""
        try:
            with self.session() as connection:
                cursor = connection.execute(
                    "INSERT INTO conversions ("
                    "created_at, title, source_path, output_path, action, value, "
                    "size_bytes, duration, status, error"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.created_at,
                        record.title,
                        record.source_path,
                        record.output_path,
                        record.action,
                        record.value,
                        record.size_bytes,
                        record.duration,
                        record.status,
                        record.error,
                    ),
                )
                return int(cursor.lastrowid) if cursor.lastrowid is not None else None
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo guardar la conversión: {exc}", file=sys.stderr)
            return None

    def list_downloads(self, query: HistoryQuery) -> list[HistoryEntry]:
        """Devuelve las descargas filtradas y ordenadas."""
        limit = max(1, min(int(query.limit), 10000))
        offset = max(0, int(query.offset))
        where, params = _where(query)
        order = _ORDERS.get(query.sort, _ORDERS["recent"])
        sql = f"SELECT d.* FROM downloads d{where} ORDER BY {order} LIMIT ? OFFSET ?"  # nosec B608
        try:
            with self.session() as connection:
                rows = connection.execute(sql, [*params, limit, offset]).fetchall()
                return self._fetch_entries(connection, rows)
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer el historial: {exc}", file=sys.stderr)
            return []

    def count_downloads(self, query: HistoryQuery) -> int:
        """Cuenta las descargas que cumplen los filtros."""
        where, params = _where(query)
        sql = f"SELECT COUNT(*) AS total FROM downloads d{where}"  # nosec B608
        try:
            with self.session() as connection:
                row = connection.execute(sql, params).fetchone()
                return int(row["total"]) if row is not None else 0
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo contar el historial: {exc}", file=sys.stderr)
            return 0

    def get_download(self, download_id: int) -> HistoryEntry | None:
        """Devuelve una descarga concreta."""
        try:
            with self.session() as connection:
                row = connection.execute(
                    "SELECT * FROM downloads WHERE id = ?", (int(download_id),)
                ).fetchone()
                if row is None:
                    return None
                return self._fetch_entries(connection, [row])[0]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer la descarga: {exc}", file=sys.stderr)
            return None

    def find_by_path(self, path: str) -> HistoryEntry | None:
        """Busca la descarga más reciente asociada a un archivo."""
        try:
            with self.session() as connection:
                row = connection.execute(
                    "SELECT * FROM downloads WHERE path = ? COLLATE NOCASE "
                    "ORDER BY id DESC LIMIT 1",
                    (str(path),),
                ).fetchone()
                if row is None:
                    return None
                return self._fetch_entries(connection, [row])[0]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer la descarga: {exc}", file=sys.stderr)
            return None

    def find_by_url(self, url: str) -> HistoryEntry | None:
        """Busca la descarga más reciente con la misma URL."""
        value = str(url or "").strip()
        if not value:
            return None
        try:
            with self.session() as connection:
                row = connection.execute(
                    "SELECT * FROM downloads WHERE source_url = ? COLLATE NOCASE "
                    "ORDER BY id DESC LIMIT 1",
                    (value,),
                ).fetchone()
                if row is None:
                    return None
                return self._fetch_entries(connection, [row])[0]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer la descarga: {exc}", file=sys.stderr)
            return None

    def find_by_title_size(
        self, title: str, size_bytes: int, tolerance: float = 0.05
    ) -> HistoryEntry | None:
        """Busca por título y tamaño aproximado."""
        try:
            with self.session() as connection:
                rows = connection.execute(
                    "SELECT * FROM downloads WHERE size_bytes IS NOT NULL AND size_bytes > 0 "
                    "AND title = ? COLLATE NOCASE ORDER BY id DESC LIMIT 20",
                    (title,),
                ).fetchall()
                for row in rows:
                    actual = int(row["size_bytes"] or 0)
                    if actual <= 0:
                        continue
                    margin = max(2 * 1024 * 1024, int(max(actual, size_bytes) * tolerance))
                    if abs(actual - size_bytes) <= margin:
                        return self._fetch_entries(connection, [row])[0]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo buscar la descarga: {exc}", file=sys.stderr)
        return None

    def update_metadata(
        self,
        download_id: int,
        *,
        tags: tuple[str, ...] | None,
        genre: str | None,
        update_genre: bool,
        rating: int | None,
        update_rating: bool,
    ) -> bool:
        """Actualiza etiquetas, género y clasificación de una descarga."""
        try:
            with self.session() as connection:
                exists = connection.execute(
                    "SELECT 1 FROM downloads WHERE id = ?", (int(download_id),)
                ).fetchone()
                if exists is None:
                    return False
                if update_genre:
                    connection.execute(
                        "UPDATE downloads SET genre = ? WHERE id = ?",
                        (genre, int(download_id)),
                    )
                if update_rating:
                    connection.execute(
                        "UPDATE downloads SET rating = ? WHERE id = ?",
                        (rating, int(download_id)),
                    )
                if tags is not None:
                    connection.execute(
                        "DELETE FROM download_tags WHERE download_id = ?", (int(download_id),)
                    )
                    for tag_id in _tag_ids(connection, tags):
                        connection.execute(
                            "INSERT OR IGNORE INTO download_tags (download_id, tag_id) "
                            "VALUES (?, ?)",
                            (int(download_id), tag_id),
                        )
                    _clean_orphan_tags(connection)
                return True
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron actualizar los metadatos: {exc}", file=sys.stderr)
            return False

    def bulk_update_tags(
        self, ids: tuple[int, ...], tags: tuple[str, ...], mode: str = "add"
    ) -> int:
        """Aplica etiquetas a varias descargas."""
        clean_ids = [int(value) for value in ids]
        if not clean_ids or not tags:
            return 0
        try:
            with self.session() as connection:
                placeholders = ",".join("?" for _ in clean_ids)
                existing = [
                    int(row["id"])
                    for row in connection.execute(
                        f"SELECT id FROM downloads WHERE id IN ({placeholders})",  # nosec B608
                        clean_ids,
                    ).fetchall()
                ]
                if not existing:
                    return 0
                existing_placeholders = ",".join("?" for _ in existing)
                if mode == "remove":
                    tag_ids = existing_tag_ids(connection, tags)
                    for tag_id in tag_ids:
                        connection.execute(
                            "DELETE FROM download_tags "  # nosec B608
                            f"WHERE tag_id = ? AND download_id IN ({existing_placeholders})",
                            [tag_id, *existing],
                        )
                else:
                    if mode == "replace":
                        connection.execute(
                            "DELETE FROM download_tags "
                            f"WHERE download_id IN ({existing_placeholders})",  # nosec B608
                            existing,
                        )
                    tag_ids = _tag_ids(connection, tags)
                    for download_id in existing:
                        for tag_id in tag_ids:
                            connection.execute(
                                "INSERT OR IGNORE INTO download_tags "
                                "(download_id, tag_id) VALUES (?, ?)",
                                (download_id, tag_id),
                            )
                _clean_orphan_tags(connection)
                return len(existing)
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron actualizar las etiquetas: {exc}", file=sys.stderr)
            return 0

    def list_tags(self) -> list[TagCount]:
        """Etiquetas existentes con su número de descargas."""
        sql = """
            SELECT t.name, COUNT(dt.download_id) AS count
            FROM tags t
            LEFT JOIN download_tags dt ON dt.tag_id = t.id
            GROUP BY t.id
            HAVING COUNT(dt.download_id) > 0
            ORDER BY count DESC, t.name COLLATE NOCASE ASC
        """
        try:
            with self.session() as connection:
                return [
                    TagCount(name=str(row["name"]), count=int(row["count"]))
                    for row in connection.execute(sql).fetchall()
                ]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron leer las etiquetas: {exc}", file=sys.stderr)
            return []

    def list_genres(self) -> list[TagCount]:
        """Géneros existentes con su número de descargas."""
        sql = """
            SELECT genre AS name, COUNT(*) AS count
            FROM downloads
            WHERE genre IS NOT NULL AND genre != ''
            GROUP BY genre COLLATE NOCASE
            ORDER BY count DESC, name COLLATE NOCASE ASC
        """
        try:
            with self.session() as connection:
                return [
                    TagCount(name=str(row["name"]), count=int(row["count"]))
                    for row in connection.execute(sql).fetchall()
                ]
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron leer los géneros: {exc}", file=sys.stderr)
            return []

    def delete_download(self, download_id: int) -> bool:
        """Borra una descarga; devuelve si existía."""
        try:
            with self.session() as connection:
                cursor = connection.execute(
                    "DELETE FROM downloads WHERE id = ?", (int(download_id),)
                )
                deleted = cursor.rowcount > 0
                if deleted:
                    _clean_orphan_tags(connection)
                return deleted
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo borrar la entrada: {exc}", file=sys.stderr)
            return False

    def clear_downloads(self) -> int:
        """Vacía el historial de descargas."""
        try:
            with self.session() as connection:
                row = connection.execute("SELECT COUNT(*) AS total FROM downloads").fetchone()
                total = int(row["total"]) if row is not None else 0
                connection.execute("DELETE FROM download_tags")
                connection.execute("DELETE FROM downloads")
                connection.execute("DELETE FROM tags")
                return total
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo vaciar el historial: {exc}", file=sys.stderr)
            return 0

    def list_conversions(self, query: ConversionQuery) -> list[ConversionRecord]:
        """Devuelve las conversiones filtradas y ordenadas."""
        limit = max(1, min(int(query.limit), 10000))
        offset = max(0, int(query.offset))
        where, params = _conversion_where(query)
        order = _CONVERSION_ORDERS.get(query.sort, _CONVERSION_ORDERS["recent"])
        sql = f"SELECT c.* FROM conversions c{where} ORDER BY {order} LIMIT ? OFFSET ?"  # nosec B608
        try:
            with self.session() as connection:
                return [
                    _row_to_conversion(row)
                    for row in connection.execute(sql, [*params, limit, offset]).fetchall()
                ]
        except (sqlite3.Error, OSError) as exc:
            print(
                f"Aviso: no se pudo leer el historial de conversiones: {exc}",
                file=sys.stderr,
            )
            return []

    def count_conversions(self, query: ConversionQuery) -> int:
        """Cuenta las conversiones que cumplen la búsqueda."""
        where, params = _conversion_where(query)
        sql = f"SELECT COUNT(*) AS total FROM conversions c{where}"  # nosec B608
        try:
            with self.session() as connection:
                row = connection.execute(sql, params).fetchone()
                return int(row["total"]) if row is not None else 0
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo contar las conversiones: {exc}", file=sys.stderr)
            return 0

    def get_conversion(self, conversion_id: int) -> ConversionRecord | None:
        """Devuelve una conversión concreta."""
        try:
            with self.session() as connection:
                row = connection.execute(
                    "SELECT * FROM conversions WHERE id = ?", (int(conversion_id),)
                ).fetchone()
                return _row_to_conversion(row) if row is not None else None
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer la conversión: {exc}", file=sys.stderr)
            return None

    def delete_conversion(self, conversion_id: int) -> bool:
        """Borra una conversión; devuelve si existía."""
        try:
            with self.session() as connection:
                cursor = connection.execute(
                    "DELETE FROM conversions WHERE id = ?", (int(conversion_id),)
                )
                return cursor.rowcount > 0
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo borrar la conversión: {exc}", file=sys.stderr)
            return False

    def clear_conversions(self) -> int:
        """Vacía el historial de conversiones."""
        try:
            with self.session() as connection:
                row = connection.execute("SELECT COUNT(*) AS total FROM conversions").fetchone()
                total = int(row["total"]) if row is not None else 0
                connection.execute("DELETE FROM conversions")
                return total
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo vaciar el historial de conversiones: {exc}", file=sys.stderr)
            return 0
