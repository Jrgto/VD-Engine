"""Adaptador SQLite para las programaciones recurrentes."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ...config import SCHEDULES_DB, Settings
from ...models import MAX_SCHEDULE_RUNS, ScheduleRecord, ScheduleRunRecord
from ...sqlite_utils import connect_database
from ...util import strip_python_executable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    command TEXT NOT NULL,
    settings TEXT NOT NULL DEFAULT '{}',
    recurrence TEXT NOT NULL,
    interval_minutes INTEGER,
    time_of_day TEXT,
    weekdays TEXT NOT NULL DEFAULT '[]',
    missed_policy TEXT NOT NULL DEFAULT 'catch_up_once',
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at REAL NOT NULL,
    last_run_at REAL,
    last_job_id TEXT,
    last_status TEXT NOT NULL DEFAULT '',
    run_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_next ON schedules(enabled, next_run_at);
CREATE TABLE IF NOT EXISTS schedule_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id INTEGER NOT NULL,
    job_id TEXT,
    status TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    detail TEXT,
    ran_at REAL NOT NULL,
    next_run_at REAL
);
CREATE INDEX IF NOT EXISTS idx_schedule_runs_schedule
    ON schedule_runs(schedule_id, ran_at DESC);
"""


def _decode_json(value: Any, default: Any) -> Any:
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _row_to_schedule(row: sqlite3.Row) -> ScheduleRecord:
    raw_weekdays = _decode_json(row["weekdays"], [])
    weekdays = (
        tuple(int(day) for day in raw_weekdays if isinstance(day, (int, str)))
        if isinstance(raw_weekdays, list)
        else ()
    )
    raw_command = _decode_json(row["command"], [])
    command = tuple(strip_python_executable(raw_command)) if isinstance(raw_command, list) else ()
    raw_settings = _decode_json(row["settings"], {})
    settings = raw_settings if isinstance(raw_settings, dict) else {}
    return ScheduleRecord(
        id=int(row["id"]),
        name=str(row["name"]),
        kind=str(row["kind"]),
        command=command,
        settings=settings,
        recurrence=str(row["recurrence"]),
        interval_minutes=row["interval_minutes"],
        time_of_day=row["time_of_day"],
        weekdays=weekdays,
        missed_policy=str(row["missed_policy"]),
        enabled=bool(row["enabled"]),
        next_run_at=float(row["next_run_at"]),
        last_run_at=row["last_run_at"],
        last_job_id=row["last_job_id"],
        last_status=str(row["last_status"] or ""),
        run_count=int(row["run_count"] or 0),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


def _row_to_run(row: sqlite3.Row) -> ScheduleRunRecord:
    return ScheduleRunRecord(
        id=int(row["id"]),
        schedule_id=int(row["schedule_id"]),
        job_id=row["job_id"],
        status=str(row["status"]),
        action=str(row["action"] or ""),
        detail=row["detail"],
        ran_at=float(row["ran_at"]),
        next_run_at=row["next_run_at"],
    )


def _migrate_schedule_commands(connection: sqlite3.Connection) -> None:
    """Elimina el intérprete de Python de los comandos de programaciones."""
    try:
        rows = connection.execute("SELECT id, command FROM schedules").fetchall()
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
                "UPDATE schedules SET command = ? WHERE id = ?",
                (json.dumps(arguments, ensure_ascii=False), row["id"]),
            )


class SQLiteScheduleRepository:
    """Implementación SQLite del puerto ``ScheduleRepository``."""

    def __init__(
        self, db_path: Path | str | None = None, *, settings: Settings | None = None
    ) -> None:
        if db_path is not None:
            self._db_path = Path(db_path).expanduser()
        elif settings is not None:
            self._db_path = settings.schedules_db.expanduser()
        else:
            self._db_path = SCHEDULES_DB.expanduser()

    @property
    def db_path(self) -> Path:
        """Ruta efectiva de la base de datos."""
        return self._db_path

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """Abre una conexión preparada con el esquema de programaciones."""
        path = self._db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect_database(path, _SCHEMA, migrate=_migrate_schedule_commands)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def get_all(self) -> list[ScheduleRecord]:
        """Devuelve todas las programaciones."""
        with self.session() as connection:
            rows = connection.execute("SELECT * FROM schedules ORDER BY id").fetchall()
        return [_row_to_schedule(row) for row in rows]

    def get_by_id(self, schedule_id: int) -> ScheduleRecord | None:
        """Devuelve una programación o ``None`` si no existe."""
        with self.session() as connection:
            row = connection.execute(
                "SELECT * FROM schedules WHERE id = ?", (int(schedule_id),)
            ).fetchone()
        return _row_to_schedule(row) if row is not None else None

    def save(self, schedule: ScheduleRecord) -> ScheduleRecord:
        """Crea o actualiza una programación y devuelve su estado persistido."""
        command = json.dumps(strip_python_executable(schedule.command), ensure_ascii=False)
        settings = json.dumps(schedule.settings, ensure_ascii=False)
        weekdays = json.dumps(list(schedule.weekdays))
        with self.session() as connection:
            if schedule.id:
                connection.execute(
                    """
                    UPDATE schedules
                    SET name = ?, kind = ?, command = ?, settings = ?,
                        recurrence = ?, interval_minutes = ?, time_of_day = ?,
                        weekdays = ?, missed_policy = ?, enabled = ?,
                        next_run_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        schedule.name,
                        schedule.kind,
                        command,
                        settings,
                        schedule.recurrence,
                        schedule.interval_minutes,
                        schedule.time_of_day,
                        weekdays,
                        schedule.missed_policy,
                        1 if schedule.enabled else 0,
                        schedule.next_run_at,
                        schedule.updated_at,
                        int(schedule.id),
                    ),
                )
                schedule_id = int(schedule.id)
            else:
                cursor = connection.execute(
                    """
                    INSERT INTO schedules (
                        name, kind, command, settings, recurrence, interval_minutes,
                        time_of_day, weekdays, missed_policy, enabled, next_run_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        schedule.name,
                        schedule.kind,
                        command,
                        settings,
                        schedule.recurrence,
                        schedule.interval_minutes,
                        schedule.time_of_day,
                        weekdays,
                        schedule.missed_policy,
                        1 if schedule.enabled else 0,
                        schedule.next_run_at,
                        schedule.created_at,
                        schedule.updated_at,
                    ),
                )
                schedule_id = int(cursor.lastrowid or 0)
            row = connection.execute(
                "SELECT * FROM schedules WHERE id = ?", (schedule_id,)
            ).fetchone()
        if row is None:
            raise RuntimeError("No se pudo guardar la programación.")
        return _row_to_schedule(row)

    def delete(self, schedule_id: int) -> bool:
        """Borra una programación; devuelve si existía."""
        with self.session() as connection:
            cursor = connection.execute("DELETE FROM schedules WHERE id = ?", (int(schedule_id),))
            return cursor.rowcount > 0

    def get_due(self, now: float) -> list[ScheduleRecord]:
        """Programaciones activas cuya próxima ejecución ya venció."""
        with self.session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM schedules
                WHERE enabled = 1 AND next_run_at <= ?
                ORDER BY next_run_at
                """,
                (float(now),),
            ).fetchall()
        return [_row_to_schedule(row) for row in rows]

    def get_active(self) -> list[ScheduleRecord]:
        """Programaciones con un trabajo lanzado que aún puede estar activo."""
        with self.session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM schedules
                WHERE last_job_id IS NOT NULL
                  AND last_status IN ('queued', 'running', 'scheduled')
                ORDER BY id
                """
            ).fetchall()
        return [_row_to_schedule(row) for row in rows]

    def _record_run(
        self,
        connection: sqlite3.Connection,
        schedule_id: int,
        *,
        job_id: str | None,
        status: str,
        action: str,
        ran_at: float,
        next_run_at: float | None = None,
        detail: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO schedule_runs (
                schedule_id, job_id, status, action, detail, ran_at, next_run_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(schedule_id),
                job_id,
                status,
                action,
                detail,
                float(ran_at),
                next_run_at,
            ),
        )
        connection.execute(
            """
            DELETE FROM schedule_runs
            WHERE schedule_id = ?
              AND id NOT IN (
                  SELECT id FROM schedule_runs
                  WHERE schedule_id = ?
                  ORDER BY id DESC
                  LIMIT ?
              )
            """,
            (int(schedule_id), int(schedule_id), MAX_SCHEDULE_RUNS),
        )

    def mark_run(
        self,
        schedule_id: int,
        *,
        job_id: str,
        status: str,
        ran_at: float,
        next_run_at: float,
        action: str = "started",
        detail: str | None = None,
    ) -> None:
        """Registra una ejecución lanzada y avanza la próxima."""
        with self.session() as connection:
            connection.execute(
                """
                UPDATE schedules
                SET last_run_at = ?, last_job_id = ?, last_status = ?,
                    next_run_at = ?, run_count = run_count + 1, updated_at = ?
                WHERE id = ?
                """,
                (ran_at, job_id, status, next_run_at, ran_at, int(schedule_id)),
            )
            self._record_run(
                connection,
                schedule_id,
                job_id=job_id,
                status=status,
                action=action,
                ran_at=ran_at,
                next_run_at=next_run_at,
                detail=detail,
            )

    def mark_skipped(
        self,
        schedule_id: int,
        *,
        status: str,
        now: float,
        next_run_at: float,
        action: str = "",
        detail: str | None = None,
    ) -> None:
        """Registra una ejecución omitida o fallida y avanza la próxima."""
        with self.session() as connection:
            connection.execute(
                """
                UPDATE schedules
                SET last_status = ?, next_run_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, next_run_at, now, int(schedule_id)),
            )
            self._record_run(
                connection,
                schedule_id,
                job_id=None,
                status=status,
                action=action or status,
                ran_at=now,
                next_run_at=next_run_at,
                detail=detail,
            )

    def update_status(self, schedule_id: int, *, status: str, job_id: str | None = None) -> None:
        """Actualiza solo el estado visible del último trabajo."""
        with self.session() as connection:
            connection.execute(
                "UPDATE schedules SET last_status = ? WHERE id = ?",
                (status, int(schedule_id)),
            )
            if job_id:
                connection.execute(
                    """
                    UPDATE schedule_runs
                    SET status = ?
                    WHERE id = (
                        SELECT id FROM schedule_runs
                        WHERE schedule_id = ? AND job_id = ?
                        ORDER BY id DESC
                        LIMIT 1
                    )
                    """,
                    (status, int(schedule_id), str(job_id)),
                )

    def list_runs(self, schedule_id: int, *, limit: int = 20) -> list[ScheduleRunRecord]:
        """Historial de ejecuciones, de la más reciente atrás."""
        size = max(1, min(int(limit), MAX_SCHEDULE_RUNS))
        with self.session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM schedule_runs
                WHERE schedule_id = ?
                ORDER BY ran_at DESC, id DESC
                LIMIT ?
                """,
                (int(schedule_id), size),
            ).fetchall()
        return [_row_to_run(row) for row in rows]
