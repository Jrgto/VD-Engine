"""Adaptador SQLite para la cola persistente de trabajos."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ...config import QUEUE_DB, Settings
from ...models import (
    MAX_JOB_LOG_LINES,
    PENDING_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    JobRecord,
)
from ...sqlite_utils import connect_database
from ...util import strip_python_executable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    command TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL,
    message TEXT NOT NULL DEFAULT '',
    log TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    returncode INTEGER,
    scheduled_at REAL,
    result_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""


def command_json(command: Any) -> str:
    """Serializa un comando de forma tolerante a valores no textuales."""
    try:
        return json.dumps([str(part) for part in command], ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps([str(command)], ensure_ascii=False)


def log_json(log: Any) -> str:
    """Serializa un log corto de forma tolerante a valores no textuales."""
    if not log:
        return "[]"
    try:
        return json.dumps(
            [str(line) for line in list(log)[-MAX_JOB_LOG_LINES:]], ensure_ascii=False
        )
    except (TypeError, ValueError):
        return "[]"


def _row_to_job(row: sqlite3.Row) -> JobRecord:
    try:
        command = json.loads(row["command"] or "[]")
    except (TypeError, ValueError):
        command = []
    try:
        log = json.loads(row["log"] or "[]")
    except (TypeError, ValueError):
        log = []
    return JobRecord(
        id=str(row["id"]),
        kind=str(row["kind"]),
        command=(tuple(strip_python_executable(command)) if isinstance(command, list) else ()),
        status=str(row["status"]),
        progress=row["progress"],
        message=str(row["message"] or ""),
        log=tuple(str(line) for line in log) if isinstance(log, list) else (),
        created_at=float(row["created_at"] or 0.0),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        returncode=row["returncode"],
        scheduled_at=row["scheduled_at"],
        result_path=row["result_path"],
    )


def _migrate_jobs(connection: sqlite3.Connection) -> None:
    """Añade columnas nuevas y elimina el intérprete de los comandos guardados."""
    try:
        columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
        }
        if "result_path" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN result_path TEXT")
    except sqlite3.Error:
        return
    try:
        rows = connection.execute("SELECT id, command FROM jobs").fetchall()
    except sqlite3.Error:
        return
    for row in rows:
        try:
            command = json.loads(row["command"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(command, list):
            continue
        arguments = strip_python_executable(command)
        if arguments != [str(part) for part in command]:
            connection.execute(
                "UPDATE jobs SET command = ? WHERE id = ?",
                (json.dumps(arguments, ensure_ascii=False), row["id"]),
            )


class SQLiteJobRepository:
    """Implementación SQLite del puerto ``JobRepository``."""

    def __init__(
        self, db_path: Path | str | None = None, *, settings: Settings | None = None
    ) -> None:
        if db_path is not None:
            self._db_path = Path(db_path).expanduser()
        elif settings is not None:
            self._db_path = settings.queue_db.expanduser()
        else:
            self._db_path = QUEUE_DB.expanduser()

    @property
    def db_path(self) -> Path:
        """Ruta efectiva de la base de datos."""
        return self._db_path

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """Abre una conexión preparada con el esquema de la cola."""
        path = self._db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect_database(path, _SCHEMA, migrate=_migrate_jobs)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def save(self, job: JobRecord) -> bool:
        """Guarda o actualiza un trabajo. Nunca lanza."""
        if not job.id:
            return False
        values = (
            job.id,
            job.kind or "download",
            command_json(strip_python_executable(job.command)),
            job.status or "queued",
            job.progress,
            job.message,
            log_json(job.log),
            float(job.created_at or 0.0),
            job.started_at,
            job.finished_at,
            job.returncode,
            job.scheduled_at,
            job.result_path,
        )
        try:
            with self.session() as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (
                        id, kind, command, status, progress, message, log,
                        created_at, started_at, finished_at, returncode, scheduled_at,
                        result_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        kind = excluded.kind,
                        command = excluded.command,
                        status = excluded.status,
                        progress = excluded.progress,
                        message = excluded.message,
                        log = excluded.log,
                        created_at = excluded.created_at,
                        started_at = excluded.started_at,
                        finished_at = excluded.finished_at,
                        returncode = excluded.returncode,
                        scheduled_at = excluded.scheduled_at,
                        result_path = excluded.result_path
                    """,
                    values,
                )
            return True
        except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
            print(f"Aviso: no se pudo guardar la cola: {exc}", file=sys.stderr)
            return False

    def load(self, *, limit: int = 20) -> list[JobRecord]:
        """Carga pendientes y los últimos terminados, del más antiguo al más nuevo."""
        keep = max(1, min(int(limit), 500))
        pending_placeholders = ",".join("?" for _ in PENDING_JOB_STATUSES)
        terminal_placeholders = ",".join("?" for _ in TERMINAL_JOB_STATUSES)
        try:
            with self.session() as connection:
                pending = connection.execute(
                    f"SELECT * FROM jobs WHERE status IN ({pending_placeholders}) "  # nosec B608
                    "ORDER BY created_at ASC",
                    list(PENDING_JOB_STATUSES),
                ).fetchall()
                terminal = connection.execute(
                    f"SELECT * FROM jobs WHERE status IN ({terminal_placeholders}) "  # nosec B608
                    "ORDER BY created_at DESC LIMIT ?",
                    [*TERMINAL_JOB_STATUSES, keep],
                ).fetchall()
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo leer la cola: {exc}", file=sys.stderr)
            return []

        seen: set[str] = set()
        records: list[JobRecord] = []
        for row in [*terminal, *pending]:
            record = _row_to_job(row)
            if record.id in seen:
                continue
            seen.add(record.id)
            records.append(record)
        records.sort(key=lambda record: (record.created_at, record.id))
        return records

    def delete(self, job_id: str) -> bool:
        """Borra un trabajo concreto; devuelve si existía."""
        try:
            with self.session() as connection:
                cursor = connection.execute("DELETE FROM jobs WHERE id = ?", (str(job_id),))
                return cursor.rowcount > 0
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo borrar el trabajo: {exc}", file=sys.stderr)
            return False

    def clear(self) -> int:
        """Vacía la cola y devuelve cuántos registros había."""
        try:
            with self.session() as connection:
                row = connection.execute("SELECT COUNT(*) AS total FROM jobs").fetchone()
                total = int(row["total"]) if row is not None else 0
                connection.execute("DELETE FROM jobs")
                return total
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo vaciar la cola: {exc}", file=sys.stderr)
            return 0

    def clear_terminal(self) -> int:
        """Borra solo los trabajos terminados y devuelve cuántos había."""
        placeholders = ",".join("?" for _ in TERMINAL_JOB_STATUSES)
        try:
            with self.session() as connection:
                row = connection.execute(
                    f"SELECT COUNT(*) AS total FROM jobs WHERE status IN ({placeholders})",  # nosec B608
                    list(TERMINAL_JOB_STATUSES),
                ).fetchone()
                total = int(row["total"]) if row is not None else 0
                connection.execute(
                    f"DELETE FROM jobs WHERE status IN ({placeholders})",  # nosec B608
                    list(TERMINAL_JOB_STATUSES),
                )
                return total
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudieron vaciar los trabajos terminados: {exc}", file=sys.stderr)
            return 0

    def prune_terminal(self, *, keep: int = 20) -> int:
        """Conserva solo los últimos trabajos terminados y borra el resto."""
        limit = max(0, min(int(keep), 500))
        placeholders = ",".join("?" for _ in TERMINAL_JOB_STATUSES)
        try:
            with self.session() as connection:
                cursor = connection.execute(
                    f"DELETE FROM jobs WHERE status IN ({placeholders}) "  # nosec B608
                    "AND id NOT IN ("
                    f"SELECT id FROM jobs WHERE status IN ({placeholders}) "  # nosec B608
                    "ORDER BY created_at DESC LIMIT ?)",
                    [*TERMINAL_JOB_STATUSES, *TERMINAL_JOB_STATUSES, limit],
                )
                return max(0, cursor.rowcount)
        except (sqlite3.Error, OSError) as exc:
            print(f"Aviso: no se pudo recortar la cola: {exc}", file=sys.stderr)
            return 0
