"""Rutas HTTP de programaciones recurrentes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from .jobs import DuplicateJobError
from .models import ScheduleRecord
from .ports.repositories import ScheduleRepository
from .schedules import (
    ScheduleRunner,
    apply_schedule_update,
    build_schedule_record,
    copy_schedule_record,
    schedule_run_to_dict,
    schedule_to_dict,
    upcoming_occurrences,
)
from .web_models import ScheduleDuplicateRequest, SchedulePatch, ScheduleRequest

TokenDependency = Callable[..., Any]
CommandBuilder = Callable[[str, dict[str, Any]], list[str]]


def create_schedules_router(
    *,
    require_token: TokenDependency,
    build_command: CommandBuilder,
    runner: ScheduleRunner,
    repository: ScheduleRepository,
) -> APIRouter:
    """Crea el router de programaciones sobre el repositorio inyectado."""
    router = APIRouter()

    def get_record(schedule_id: int) -> ScheduleRecord:
        """Devuelve el registro o responde 404."""
        record = repository.get_by_id(schedule_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Programación no encontrada.")
        return record

    @router.get("/api/schedules", dependencies=[Depends(require_token)])
    def api_schedules() -> dict[str, Any]:
        return {
            "schedules": [schedule_to_dict(record) for record in repository.get_all()],
        }

    @router.get("/api/schedules/{schedule_id}", dependencies=[Depends(require_token)])
    def api_schedule_detail(schedule_id: int) -> dict[str, Any]:
        schedule = get_record(schedule_id)
        return {
            "schedule": schedule_to_dict(schedule),
            "upcoming": upcoming_occurrences(schedule),
            "runs": [schedule_run_to_dict(run) for run in repository.list_runs(schedule_id)],
        }

    @router.get(
        "/api/schedules/{schedule_id}/runs",
        dependencies=[Depends(require_token)],
    )
    def api_schedule_runs(schedule_id: int, limit: int = 20) -> dict[str, Any]:
        get_record(schedule_id)
        return {
            "runs": [
                schedule_run_to_dict(run) for run in repository.list_runs(schedule_id, limit=limit)
            ],
        }

    @router.post("/api/schedules", dependencies=[Depends(require_token)])
    def api_create_schedule(payload: ScheduleRequest) -> Any:
        try:
            record = build_schedule_record(
                name=payload.name,
                kind=payload.kind,
                command=build_command(payload.kind, payload.settings),
                settings=payload.settings,
                recurrence=payload.recurrence,
                interval_minutes=payload.interval_minutes,
                time_of_day=payload.time_of_day,
                weekdays=payload.weekdays,
                missed_policy=payload.missed_policy,
                enabled=payload.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        schedule = repository.save(record)
        return {"schedule": schedule_to_dict(schedule)}

    @router.patch("/api/schedules/{schedule_id}", dependencies=[Depends(require_token)])
    def api_update_schedule(schedule_id: int, payload: SchedulePatch) -> dict[str, Any]:
        current = get_record(schedule_id)
        updates = payload.model_dump(exclude_unset=True)
        try:
            if "settings" in updates:
                updates["command"] = build_command(current.kind, updates["settings"] or {})
            updated = apply_schedule_update(current, **updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        schedule = repository.save(updated)
        return {"schedule": schedule_to_dict(schedule)}

    @router.post(
        "/api/schedules/{schedule_id}/duplicate",
        dependencies=[Depends(require_token)],
    )
    def api_duplicate_schedule(
        schedule_id: int,
        payload: ScheduleDuplicateRequest | None = None,
    ) -> dict[str, Any]:
        current = get_record(schedule_id)
        try:
            copy = copy_schedule_record(
                current,
                name=payload.name if payload else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        schedule = repository.save(copy)
        return {"schedule": schedule_to_dict(schedule)}

    @router.delete("/api/schedules/{schedule_id}", dependencies=[Depends(require_token)])
    def api_delete_schedule(schedule_id: int) -> dict[str, bool]:
        if not repository.delete(schedule_id):
            raise HTTPException(status_code=404, detail="Programación no encontrada.")
        return {"deleted": True}

    @router.post("/api/schedules/{schedule_id}/run", dependencies=[Depends(require_token)])
    def api_run_schedule(schedule_id: int) -> Any:
        try:
            job = runner.run_now(schedule_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateJobError as exc:
            return JSONResponse(
                {
                    "detail": "Ese mismo proceso ya está en cola o en curso.",
                    "job_id": exc.job_id,
                },
                status_code=409,
            )
        return {"id": job.id}

    return router
