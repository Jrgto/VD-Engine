"""Rutas HTTP de la cola de trabajos."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from .jobs import DuplicateJobError, JobManager
from .web_models import HistoryOpenRequest

TokenDependency = Callable[..., Any]


def create_jobs_router(
    *,
    require_token: TokenDependency,
    manager_dependency: Callable[..., JobManager],
    open_local_path: Callable[[str, str], Path],
) -> APIRouter:
    """Crea el router de trabajos con la dependencia de autenticación."""
    router = APIRouter()

    @router.get("/api/jobs", dependencies=[Depends(require_token)])
    def api_jobs(manager: JobManager = Depends(manager_dependency)) -> dict[str, Any]:
        return {"jobs": manager.list_jobs()}

    @router.delete("/api/jobs", dependencies=[Depends(require_token)])
    def api_clear_jobs(manager: JobManager = Depends(manager_dependency)) -> dict[str, int]:
        return {"deleted": manager.clear_finished()}

    @router.delete("/api/jobs/{job_id}", dependencies=[Depends(require_token)])
    def api_delete_job(
        job_id: str,
        manager: JobManager = Depends(manager_dependency),
    ) -> dict[str, bool]:
        if not manager.delete(job_id):
            raise HTTPException(
                status_code=409,
                detail="Solo se pueden borrar trabajos terminados.",
            )
        return {"deleted": True}

    @router.get("/api/jobs/{job_id}", dependencies=[Depends(require_token)])
    def api_job(
        job_id: str,
        manager: JobManager = Depends(manager_dependency),
    ) -> dict[str, Any]:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
        return job

    @router.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(require_token)])
    def api_cancel(
        job_id: str,
        manager: JobManager = Depends(manager_dependency),
    ) -> dict[str, bool]:
        if not manager.cancel(job_id):
            raise HTTPException(status_code=409, detail="El trabajo no se puede cancelar.")
        return {"cancelled": True}

    @router.post("/api/jobs/{job_id}/open", dependencies=[Depends(require_token)])
    def api_open_job(
        job_id: str,
        payload: HistoryOpenRequest | None = None,
        manager: JobManager = Depends(manager_dependency),
    ) -> dict[str, Any]:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
        path = job.get("result_path")
        if not path:
            raise HTTPException(
                status_code=400,
                detail="El trabajo no tiene un archivo de resultado.",
            )
        kind = payload.kind if payload is not None else "file"
        try:
            target = open_local_path(str(path), kind)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"opened": True, "path": str(target)}

    @router.post("/api/jobs/{job_id}/retry", dependencies=[Depends(require_token)])
    def api_retry(
        job_id: str,
        manager: JobManager = Depends(manager_dependency),
    ) -> Any:
        try:
            job = manager.retry(job_id)
        except DuplicateJobError as exc:
            return JSONResponse(
                {
                    "detail": "Ese mismo proceso ya está en cola o en curso.",
                    "job_id": exc.job_id,
                },
                status_code=409,
            )
        if job is None:
            raise HTTPException(
                status_code=409,
                detail="Solo se pueden reintentar trabajos fallidos o cancelados.",
            )
        return {"id": job.id}

    @router.post("/api/jobs/resume", dependencies=[Depends(require_token)])
    def api_resume_interrupted(
        manager: JobManager = Depends(manager_dependency),
    ) -> dict[str, Any]:
        return manager.resume_interrupted()

    return router
