"""Rutas HTTP de comprobación y descarga de medios."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from . import downloader
from .jobs import DuplicateJobError, JobManager
from .sites.registry import SiteRegistry
from .web_models import DownloadRequest, ProbeRequest

TokenDependency = Callable[..., Any]
UrlNormalizer = Callable[[str], str]
CookieResolver = Callable[[str | None], Path | None]
CommandBuilder = Callable[[DownloadRequest], list[str]]
ScheduleParser = Callable[[str | None], float | None]


def create_downloads_router(
    *,
    require_token: TokenDependency,
    normalize_url: UrlNormalizer,
    resolve_cookie_path: CookieResolver,
    build_download_command: CommandBuilder,
    parse_scheduled_at: ScheduleParser,
    site_registry: SiteRegistry,
    manager_dependency: Callable[..., JobManager],
) -> APIRouter:
    """Crea el router de comprobación y descarga con las dependencias de la web."""
    router = APIRouter()

    @router.post("/api/probe", dependencies=[Depends(require_token)])
    def api_probe(payload: ProbeRequest) -> Any:
        try:
            url = normalize_url(payload.url)
            cookie_path = resolve_cookie_path(payload.cookies)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        try:
            return downloader.probe_formats(
                url,
                cookiefile=cookie_path,
                server=payload.server,
                auto_cookies=(payload.cookies or "").strip().lower() != "none",
                registry=site_registry,
            )
        except Exception as exc:  # noqa: BLE001 - la web muestra cualquier fallo
            return JSONResponse(
                {"error": str(exc), "hint": downloader.error_hint(str(exc))},
                status_code=502,
            )

    @router.post("/api/download", dependencies=[Depends(require_token)])
    def api_download(
        payload: DownloadRequest,
        manager: JobManager = Depends(manager_dependency),
    ) -> Any:
        try:
            command = build_download_command(payload)
            scheduled_at = parse_scheduled_at(payload.scheduled_at)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            if scheduled_at is None:
                job = manager.submit("download", command)
            else:
                job = manager.submit("download", command, scheduled_at=scheduled_at)
        except DuplicateJobError as exc:
            return JSONResponse(
                {
                    "detail": (
                        "Ya hay una descarga idéntica en cola o en curso. "
                        "Cambia la calidad, las etiquetas u otra opción, o espera a que termine."
                    ),
                    "job_id": exc.job_id,
                },
                status_code=409,
            )
        scheduled_value = getattr(job, "scheduled_at", None)
        response: dict[str, Any] = {"id": job.id}
        if scheduled_value:
            response["scheduled_at"] = scheduled_value
        return response

    return router
