"""Fachada de compatibilidad para la cola persistente de trabajos.

La implementación real vive en
``vd.infrastructure.sqlite.job_repository.SQLiteJobRepository``. Estas
funciones mantienen la API histórica usada por pruebas y código externo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .infrastructure.sqlite.job_repository import (
    SQLiteJobRepository,
    command_json,
    log_json,
)
from .models import (
    MAX_JOB_LOG_LINES,
    PENDING_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    JobRecord,
)

PENDING_STATUSES = PENDING_JOB_STATUSES
TERMINAL_STATUSES = TERMINAL_JOB_STATUSES
MAX_LOG_LINES = MAX_JOB_LOG_LINES

__all__ = [
    "MAX_LOG_LINES",
    "PENDING_STATUSES",
    "TERMINAL_STATUSES",
    "clear_jobs",
    "clear_terminal_jobs",
    "database_path",
    "delete_job",
    "load_jobs",
    "prune_terminal_jobs",
    "save_job",
]


def database_path(db_path: Path | str | None = None) -> Path:
    """Ruta efectiva de la base de datos (permite sobrescribirla en pruebas)."""
    return SQLiteJobRepository(db_path).db_path


def _session(db_path: Path | str | None = None):
    """Compatibilidad: devuelve una sesión del repositorio."""
    return SQLiteJobRepository(db_path).session()


def _command_json(value: Any) -> str:
    """Compatibilidad con el serializador histórico de comandos."""
    return command_json(value)


def _log_json(value: Any) -> str:
    """Compatibilidad con el serializador histórico de logs."""
    return log_json(value)


def _record_from_dict(job: dict[str, Any]) -> JobRecord:
    """Convierte el diccionario histórico en el modelo persistible."""
    raw_command = job.get("command") or []
    try:
        command = tuple(str(part) for part in raw_command)
    except TypeError:
        command = (str(raw_command),)
    raw_log = job.get("log") or []
    try:
        log = tuple(str(line) for line in raw_log)
    except TypeError:
        log = ()
    return JobRecord(
        id=str(job.get("id") or ""),
        kind=str(job.get("kind") or "download"),
        command=command,
        status=str(job.get("status") or "queued"),
        progress=job.get("progress"),
        message=str(job.get("message") or ""),
        log=log,
        created_at=float(job.get("created_at") or 0.0),
        started_at=job.get("started_at"),
        finished_at=job.get("finished_at"),
        returncode=job.get("returncode"),
        scheduled_at=job.get("scheduled_at"),
        result_path=job.get("result_path"),
    )


def _record_to_dict(job: JobRecord) -> dict[str, Any]:
    """Convierte el modelo persistible al diccionario histórico."""
    return {
        "id": job.id,
        "kind": job.kind,
        "command": list(job.command),
        "status": job.status,
        "progress": job.progress,
        "message": job.message,
        "log": list(job.log),
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "returncode": job.returncode,
        "scheduled_at": job.scheduled_at,
        "result_path": job.result_path,
    }


def save_job(job: dict[str, Any], *, db_path: Path | str | None = None) -> bool:
    """Guarda o actualiza un trabajo. Nunca lanza."""
    return SQLiteJobRepository(db_path).save(_record_from_dict(job))


def load_jobs(*, limit: int = 20, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Carga los trabajos pendientes y los últimos terminados."""
    return [_record_to_dict(record) for record in SQLiteJobRepository(db_path).load(limit=limit)]


def delete_job(job_id: str, *, db_path: Path | str | None = None) -> bool:
    """Borra un trabajo concreto; devuelve si existía."""
    return SQLiteJobRepository(db_path).delete(job_id)


def clear_jobs(*, db_path: Path | str | None = None) -> int:
    """Vacía la cola y devuelve cuántos registros había."""
    return SQLiteJobRepository(db_path).clear()


def clear_terminal_jobs(*, db_path: Path | str | None = None) -> int:
    """Borra solo los trabajos terminados y devuelve cuántos había."""
    return SQLiteJobRepository(db_path).clear_terminal()


def prune_terminal_jobs(*, keep: int = 20, db_path: Path | str | None = None) -> int:
    """Conserva solo los últimos trabajos terminados y borra el resto."""
    return SQLiteJobRepository(db_path).prune_terminal(keep=keep)
