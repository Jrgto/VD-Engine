"""Programaciones recurrentes de descargas y conversiones.

Cada programación guarda una regla (cada cierto tiempo, diaria o semanal) y el
comando que debe ejecutarse. Un hilo ligero las revisa mientras la web está
abierta y crea trabajos en la cola existente. Este módulo no depende de FastAPI:
la web solo lo usa como servicio.

La persistencia vive en ``vd.infrastructure.sqlite.schedule_repository``. Aquí
quedan las reglas puras de recurrencia, el runner y una fachada de compatibilidad
para la API funcional histórica.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta, tzinfo
from datetime import time as dt_time
from pathlib import Path
from typing import Any

from .config import Settings
from .jobs import DuplicateJobError, Job, JobManager
from .models import ScheduleRecord
from .ports.repositories import ScheduleRepository

RECURRENCES = ("interval", "daily", "weekly")
MISSED_POLICIES = ("catch_up_once", "skip")
TERMINAL_JOB_STATUSES = {"done", "error", "cancelled", "interrupted"}

ScheduleLike = ScheduleRecord | dict[str, Any]


def _repository(
    db_path: Path | str | None = None, *, settings: Settings | None = None
) -> ScheduleRepository:
    """Crea el adaptador SQLite bajo demanda para la API de compatibilidad."""
    from .infrastructure.sqlite.schedule_repository import SQLiteScheduleRepository

    return SQLiteScheduleRepository(db_path, settings=settings)


def database_path(db_path: Path | str | None = None) -> Path:
    """Ruta efectiva de la base de datos (permite sobrescribirla en pruebas)."""
    from .infrastructure.sqlite.schedule_repository import SQLiteScheduleRepository

    return SQLiteScheduleRepository(db_path).db_path


def local_timezone() -> tzinfo:
    """Zona horaria local del equipo, con UTC como último recurso."""
    return datetime.now().astimezone().tzinfo or UTC


def parse_time_of_day(value: str | None) -> dt_time:
    """Convierte ``HH:MM`` en una hora válida."""
    text = str(value or "").strip()
    if not text:
        raise ValueError("Indica la hora de la programación.")
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError("La hora debe tener el formato HH:MM.")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError("La hora debe tener el formato HH:MM.") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("La hora debe estar entre 00:00 y 23:59.")
    return dt_time(hour, minute)


def normalize_weekdays(values: list[int] | None) -> list[int]:
    """Días únicos y ordenados, con 0 = lunes y 6 = domingo."""
    days: set[int] = set()
    for value in values or []:
        try:
            day = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Los días de la semana no son válidos.") from exc
        if not 0 <= day <= 6:
            raise ValueError("Los días de la semana deben estar entre 0 y 6.")
        days.add(day)
    return sorted(days)


def normalize_rule(
    *,
    recurrence: str,
    interval_minutes: int | None = None,
    time_of_day: str | None = None,
    weekdays: list[int] | None = None,
) -> dict[str, Any]:
    """Valida y normaliza una regla de recurrencia."""
    value = str(recurrence or "").strip().lower()
    if value not in RECURRENCES:
        raise ValueError("La frecuencia debe ser intervalo, diaria o semanal.")
    if value == "interval":
        if interval_minutes is None:
            raise ValueError("Indica cada cuántos minutos se repite.")
        try:
            minutes = int(interval_minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("El intervalo debe ser un número de minutos.") from exc
        if not 1 <= minutes <= 10080:
            raise ValueError("El intervalo debe estar entre 1 minuto y 7 días.")
        return {
            "recurrence": "interval",
            "interval_minutes": minutes,
            "time_of_day": None,
            "weekdays": [],
        }
    clock = parse_time_of_day(time_of_day)
    if value == "daily":
        return {
            "recurrence": "daily",
            "interval_minutes": None,
            "time_of_day": clock.strftime("%H:%M"),
            "weekdays": [],
        }
    days = normalize_weekdays(weekdays)
    if not days:
        raise ValueError("Selecciona al menos un día de la semana.")
    return {
        "recurrence": "weekly",
        "interval_minutes": None,
        "time_of_day": clock.strftime("%H:%M"),
        "weekdays": days,
    }


def _field(schedule: ScheduleLike, key: str, default: Any = None) -> Any:
    if isinstance(schedule, dict):
        return schedule.get(key, default)
    return getattr(schedule, key, default)


def rule_from_schedule(schedule: ScheduleLike) -> dict[str, Any]:
    """Extrae la regla normalizada de una programación o una fila histórica."""
    return {
        "recurrence": _field(schedule, "recurrence"),
        "interval_minutes": _field(schedule, "interval_minutes"),
        "time_of_day": _field(schedule, "time_of_day"),
        "weekdays": list(_field(schedule, "weekdays", []) or []),
    }


def next_occurrence(
    rule: dict[str, Any],
    after: float,
    *,
    tz: tzinfo | None = None,
) -> float:
    """Primera marca de tiempo estrictamente posterior a ``after``."""
    zone = tz or local_timezone()
    if rule["recurrence"] == "interval":
        minutes = int(rule.get("interval_minutes") or 0)
        if minutes <= 0:
            raise ValueError("El intervalo de la programación no es válido.")
        return after + minutes * 60

    clock = parse_time_of_day(rule.get("time_of_day"))
    current = datetime.fromtimestamp(after, zone)
    if rule["recurrence"] == "daily":
        candidate = datetime.combine(current.date(), clock, tzinfo=zone)
        if candidate.timestamp() <= after:
            candidate += timedelta(days=1)
        return candidate.timestamp()

    weekdays = set(rule.get("weekdays") or [])
    if not weekdays:
        raise ValueError("La programación semanal no tiene días.")
    for offset in range(8):
        day = current.date() + timedelta(days=offset)
        if day.weekday() not in weekdays:
            continue
        candidate = datetime.combine(day, clock, tzinfo=zone)
        if candidate.timestamp() > after:
            return candidate.timestamp()
    raise ValueError("No se pudo calcular la siguiente ejecución semanal.")


def advance_after_missed(
    schedule: ScheduleLike,
    now: float,
    *,
    tz: tzinfo | None = None,
) -> float:
    """Siguiente ejecución futura cuando se saltan las perdidas."""
    rule = rule_from_schedule(schedule)
    next_run = float(_field(schedule, "next_run_at"))
    if rule["recurrence"] == "interval":
        step = int(rule.get("interval_minutes") or 0) * 60
        if step <= 0:
            raise ValueError("El intervalo de la programación no es válido.")
        missed = int((now - next_run) // step) + 1
        return next_run + missed * step
    candidate = next_run
    for _ in range(1000):
        candidate = next_occurrence(rule, candidate, tz=tz)
        if candidate > now:
            return candidate
    return next_occurrence(rule, now, tz=tz)


def is_missed(
    schedule: ScheduleLike,
    now: float,
    *,
    tz: tzinfo | None = None,
) -> bool:
    """True si entre la ejecución vencida y ahora había otra más."""
    rule = rule_from_schedule(schedule)
    following = next_occurrence(rule, float(_field(schedule, "next_run_at")), tz=tz)
    return following <= now


def upcoming_occurrences(
    schedule: ScheduleLike,
    *,
    count: int = 5,
    now: float | None = None,
    tz: tzinfo | None = None,
) -> list[float]:
    """Próximas ejecuciones de una programación, sin lanzar nada."""
    total = max(1, min(int(count), 50))
    moment = time.time() if now is None else float(now)
    rule = rule_from_schedule(schedule)
    candidate = float(_field(schedule, "next_run_at"))
    if candidate < moment:
        candidate = next_occurrence(rule, moment, tz=tz)
    upcoming = [candidate]
    for _ in range(total - 1):
        upcoming.append(next_occurrence(rule, upcoming[-1], tz=tz))
    return upcoming


def schedule_to_dict(record: ScheduleRecord, *, include_command: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": record.id,
        "name": record.name,
        "kind": record.kind,
        "settings": dict(record.settings),
        "recurrence": record.recurrence,
        "interval_minutes": record.interval_minutes,
        "time_of_day": record.time_of_day,
        "weekdays": list(record.weekdays),
        "missed_policy": record.missed_policy,
        "enabled": record.enabled,
        "next_run_at": record.next_run_at,
        "last_run_at": record.last_run_at,
        "last_job_id": record.last_job_id,
        "last_status": record.last_status,
        "run_count": record.run_count,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
    if include_command:
        data["command"] = list(record.command)
    return data


def schedule_run_to_dict(run: Any) -> dict[str, Any]:
    return {
        "id": run.id,
        "schedule_id": run.schedule_id,
        "job_id": run.job_id,
        "status": run.status,
        "action": run.action,
        "detail": run.detail,
        "ran_at": run.ran_at,
        "next_run_at": run.next_run_at,
    }


def list_runs(
    schedule_id: int,
    *,
    limit: int = 20,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Historial de ejecuciones de una programación, de la más reciente atrás."""
    return [
        schedule_run_to_dict(run)
        for run in _repository(db_path).list_runs(schedule_id, limit=limit)
    ]


def build_schedule_record(
    *,
    name: str,
    kind: str,
    command: Sequence[str],
    settings: dict[str, Any],
    recurrence: str,
    interval_minutes: int | None = None,
    time_of_day: str | None = None,
    weekdays: list[int] | None = None,
    missed_policy: str = "catch_up_once",
    enabled: bool = True,
    now: float | None = None,
    tz: tzinfo | None = None,
) -> ScheduleRecord:
    """Valida los datos de una programación y construye su registro."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("El nombre de la programación no puede estar vacío.")
    if len(clean_name) > 80:
        raise ValueError("El nombre de la programación es demasiado largo.")
    if kind not in {"download", "convert"}:
        raise ValueError("El tipo de programación no es válido.")
    if not command:
        raise ValueError("La programación no tiene un comando que ejecutar.")
    policy = str(missed_policy or "").strip().lower()
    if policy not in MISSED_POLICIES:
        raise ValueError("La política de ejecuciones perdidas no es válida.")
    rule = normalize_rule(
        recurrence=recurrence,
        interval_minutes=interval_minutes,
        time_of_day=time_of_day,
        weekdays=weekdays,
    )
    moment = time.time() if now is None else float(now)
    next_run = next_occurrence(rule, moment, tz=tz)
    return ScheduleRecord(
        id=0,
        name=clean_name,
        kind=kind,
        command=tuple(str(part) for part in command),
        settings=dict(settings),
        recurrence=rule["recurrence"],
        interval_minutes=rule["interval_minutes"],
        time_of_day=rule["time_of_day"],
        weekdays=tuple(rule["weekdays"]),
        missed_policy=policy,
        enabled=enabled,
        next_run_at=next_run,
        created_at=moment,
        updated_at=moment,
    )


def create_schedule(
    *,
    name: str,
    kind: str,
    command: list[str],
    settings: dict[str, Any],
    recurrence: str,
    interval_minutes: int | None = None,
    time_of_day: str | None = None,
    weekdays: list[int] | None = None,
    missed_policy: str = "catch_up_once",
    enabled: bool = True,
    now: float | None = None,
    tz: tzinfo | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Crea una programación y calcula su primera ejecución."""
    record = build_schedule_record(
        name=name,
        kind=kind,
        command=command,
        settings=settings,
        recurrence=recurrence,
        interval_minutes=interval_minutes,
        time_of_day=time_of_day,
        weekdays=weekdays,
        missed_policy=missed_policy,
        enabled=enabled,
        now=now,
        tz=tz,
    )
    created = _repository(db_path).save(record)
    return schedule_to_dict(created)


def get_schedule(
    schedule_id: int,
    *,
    db_path: Path | str | None = None,
    include_command: bool = False,
) -> dict[str, Any] | None:
    record = _repository(db_path).get_by_id(schedule_id)
    return schedule_to_dict(record, include_command=include_command) if record else None


def list_schedules(*, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    return [schedule_to_dict(record) for record in _repository(db_path).get_all()]


def due_schedules(
    now: float | None = None,
    *,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Programaciones activas cuya próxima ejecución ya venció."""
    moment = time.time() if now is None else float(now)
    return [
        schedule_to_dict(record, include_command=True)
        for record in _repository(db_path).get_due(moment)
    ]


def active_schedules(*, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Programaciones con un trabajo lanzado que aún puede estar activo."""
    return [schedule_to_dict(record) for record in _repository(db_path).get_active()]


def apply_schedule_update(
    current: ScheduleRecord,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    settings: dict[str, Any] | None = None,
    command: Sequence[str] | None = None,
    recurrence: str | None = None,
    interval_minutes: int | None = None,
    time_of_day: str | None = None,
    weekdays: list[int] | None = None,
    missed_policy: str | None = None,
    now: float | None = None,
    tz: tzinfo | None = None,
) -> ScheduleRecord:
    """Aplica una edición validada sobre un registro existente, sin persistirla."""
    moment = time.time() if now is None else float(now)

    new_name = current.name if name is None else str(name).strip()
    if not new_name:
        raise ValueError("El nombre de la programación no puede estar vacío.")
    if len(new_name) > 80:
        raise ValueError("El nombre de la programación es demasiado largo.")

    new_enabled = current.enabled if enabled is None else bool(enabled)

    policy = current.missed_policy
    if missed_policy is not None:
        policy = str(missed_policy).strip().lower()
        if policy not in MISSED_POLICIES:
            raise ValueError("La política de ejecuciones perdidas no es válida.")

    current_rule = rule_from_schedule(current)
    rule_changed = any(
        value is not None for value in (recurrence, interval_minutes, time_of_day, weekdays)
    )
    if rule_changed:
        rule = normalize_rule(
            recurrence=recurrence if recurrence is not None else current.recurrence,
            interval_minutes=(
                interval_minutes if interval_minutes is not None else current.interval_minutes
            ),
            time_of_day=time_of_day if time_of_day is not None else current.time_of_day,
            weekdays=weekdays if weekdays is not None else list(current.weekdays),
        )
        rule_changed = rule != current_rule
    else:
        rule = current_rule

    if settings is not None and command is None:
        raise ValueError("La nueva configuración necesita un comando que ejecutar.")
    new_settings = current.settings if settings is None else dict(settings)
    new_command = current.command if command is None else tuple(str(part) for part in command)
    if not new_command:
        raise ValueError("La programación no tiene un comando que ejecutar.")

    next_run = current.next_run_at
    if new_enabled and (not current.enabled or rule_changed):
        next_run = next_occurrence(rule, moment, tz=tz)

    return replace(
        current,
        name=new_name,
        command=new_command,
        settings=new_settings,
        recurrence=rule["recurrence"],
        interval_minutes=rule["interval_minutes"],
        time_of_day=rule["time_of_day"],
        weekdays=tuple(rule["weekdays"]),
        missed_policy=policy,
        enabled=new_enabled,
        next_run_at=next_run,
        updated_at=moment,
    )


def update_schedule(
    schedule_id: int,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    settings: dict[str, Any] | None = None,
    command: list[str] | None = None,
    recurrence: str | None = None,
    interval_minutes: int | None = None,
    time_of_day: str | None = None,
    weekdays: list[int] | None = None,
    missed_policy: str | None = None,
    now: float | None = None,
    tz: tzinfo | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Edita el nombre, la regla, la configuración o el estado de una programación.

    Al cambiar la regla o reactivar una programación se recalcula la próxima
    ejecución desde ``now`` para no lanzar de golpe las que se perdió.
    """
    repository = _repository(db_path)
    current = repository.get_by_id(schedule_id)
    if current is None:
        return None
    updated = apply_schedule_update(
        current,
        name=name,
        enabled=enabled,
        settings=settings,
        command=command,
        recurrence=recurrence,
        interval_minutes=interval_minutes,
        time_of_day=time_of_day,
        weekdays=weekdays,
        missed_policy=missed_policy,
        now=now,
        tz=tz,
    )
    saved = repository.save(updated)
    return schedule_to_dict(saved)


def copy_schedule_record(
    current: ScheduleRecord,
    *,
    name: str | None = None,
    now: float | None = None,
    tz: tzinfo | None = None,
) -> ScheduleRecord:
    """Construye una copia editable de una programación existente."""
    default_name = f"{current.name} (copia)"
    clean_name = str(name or default_name).strip()[:80].rstrip()
    if not clean_name:
        raise ValueError("El nombre de la programación no puede estar vacío.")
    moment = time.time() if now is None else float(now)
    return replace(
        current,
        id=0,
        name=clean_name,
        next_run_at=next_occurrence(rule_from_schedule(current), moment, tz=tz),
        last_run_at=None,
        last_job_id=None,
        last_status="",
        run_count=0,
        created_at=moment,
        updated_at=moment,
    )


def duplicate_schedule(
    schedule_id: int,
    *,
    name: str | None = None,
    now: float | None = None,
    tz: tzinfo | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Crea una copia editable de una programación existente."""
    repository = _repository(db_path)
    current = repository.get_by_id(schedule_id)
    if current is None:
        return None
    copy = copy_schedule_record(current, name=name, now=now, tz=tz)
    created = repository.save(copy)
    return schedule_to_dict(created)


def delete_schedule(
    schedule_id: int,
    *,
    db_path: Path | str | None = None,
) -> bool:
    return _repository(db_path).delete(schedule_id)


def mark_run(
    schedule_id: int,
    *,
    job_id: str,
    status: str,
    ran_at: float,
    next_run_at: float,
    action: str = "started",
    detail: str | None = None,
    db_path: Path | str | None = None,
) -> None:
    """Registra una ejecución lanzada y avanza la próxima."""
    _repository(db_path).mark_run(
        schedule_id,
        job_id=job_id,
        status=status,
        ran_at=ran_at,
        next_run_at=next_run_at,
        action=action,
        detail=detail,
    )


def mark_skipped(
    schedule_id: int,
    *,
    status: str,
    now: float,
    next_run_at: float,
    action: str = "",
    detail: str | None = None,
    db_path: Path | str | None = None,
) -> None:
    """Registra una ejecución omitida o fallida y avanza la próxima."""
    _repository(db_path).mark_skipped(
        schedule_id,
        status=status,
        now=now,
        next_run_at=next_run_at,
        action=action,
        detail=detail,
    )


def update_status(
    schedule_id: int,
    *,
    status: str,
    job_id: str | None = None,
    db_path: Path | str | None = None,
) -> None:
    """Actualiza solo el estado visible del último trabajo."""
    _repository(db_path).update_status(schedule_id, status=status, job_id=job_id)


class ScheduleRunner:
    """Revisa las programaciones vencidas y las convierte en trabajos."""

    def __init__(
        self,
        manager: JobManager,
        *,
        repository: ScheduleRepository | None = None,
        db_path: Path | str | None = None,
        settings: Settings | None = None,
        poll_interval: float = 10.0,
        tz: tzinfo | None = None,
    ) -> None:
        self._manager = manager
        self.repository = repository or _repository(db_path, settings=settings)
        self._poll_interval = max(1.0, float(poll_interval))
        self._tz = tz
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="vd-schedules", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        while not self._stop.wait(self._poll_interval):
            # Un fallo puntual no debe detener el hilo de programaciones.
            with suppress(Exception):
                self.tick()

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        """Procesa las programaciones vencidas y devuelve lo que hizo."""
        moment = time.time() if now is None else float(now)
        self._refresh_statuses()
        results: list[dict[str, Any]] = []
        for schedule in self.repository.get_due(moment):
            results.append(self._execute(schedule, moment))
        return results

    def run_now(self, schedule_id: int, now: float | None = None) -> Job:
        """Lanza una programación al instante, aunque esté pausada."""
        moment = time.time() if now is None else float(now)
        schedule = self.repository.get_by_id(schedule_id)
        if schedule is None:
            raise LookupError("Programación no encontrada.")
        command = list(schedule.command)
        duplicate = self._manager.find_duplicate(schedule.kind, command)
        if duplicate is not None:
            raise DuplicateJobError(duplicate)
        job = self._manager.submit(schedule.kind, command)
        next_run = next_occurrence(rule_from_schedule(schedule), moment, tz=self._tz)
        self.repository.mark_run(
            schedule_id,
            job_id=job.id,
            status="queued",
            ran_at=moment,
            next_run_at=next_run,
        )
        return job

    def _refresh_statuses(self) -> None:
        for schedule in self.repository.get_active():
            job_id = schedule.last_job_id
            if not job_id:
                continue
            job = self._manager.get(str(job_id))
            if job is None:
                self.repository.update_status(schedule.id, status="missing", job_id=str(job_id))
                continue
            status = str(job.get("status") or "")
            if status and status != schedule.last_status:
                self.repository.update_status(schedule.id, status=status, job_id=str(job_id))

    def _execute(self, schedule: ScheduleRecord, now: float) -> dict[str, Any]:
        rule = rule_from_schedule(schedule)
        command = list(schedule.command)
        if schedule.missed_policy == "skip" and is_missed(schedule, now, tz=self._tz):
            self.repository.mark_skipped(
                schedule.id,
                status="skipped",
                action="skipped",
                now=now,
                next_run_at=advance_after_missed(schedule, now, tz=self._tz),
            )
            return {"id": schedule.id, "action": "skipped"}

        duplicate = self._manager.find_duplicate(schedule.kind, command)
        if duplicate is not None:
            self.repository.mark_skipped(
                schedule.id,
                status="overlap",
                action="overlap",
                detail=f"Trabajo activo: {duplicate.id}",
                now=now,
                next_run_at=next_occurrence(rule, now, tz=self._tz),
            )
            return {"id": schedule.id, "action": "overlap", "job_id": duplicate.id}

        try:
            job = self._manager.submit(schedule.kind, command)
        except DuplicateJobError as exc:
            self.repository.mark_skipped(
                schedule.id,
                status="overlap",
                action="overlap",
                detail=f"Trabajo activo: {exc.job_id}",
                now=now,
                next_run_at=next_occurrence(rule, now, tz=self._tz),
            )
            return {"id": schedule.id, "action": "overlap", "job_id": exc.job_id}
        except Exception as exc:  # noqa: BLE001 - se registra y se sigue
            self.repository.mark_skipped(
                schedule.id,
                status="error",
                action="error",
                detail=str(exc),
                now=now,
                next_run_at=next_occurrence(rule, now, tz=self._tz),
            )
            return {"id": schedule.id, "action": "error", "detail": str(exc)}

        self.repository.mark_run(
            schedule.id,
            job_id=job.id,
            status="queued",
            ran_at=now,
            next_run_at=next_occurrence(rule, now, tz=self._tz),
        )
        return {"id": schedule.id, "action": "started", "job_id": job.id}
