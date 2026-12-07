"""Rutas HTTP de conversión de medios."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from . import converter
from .history import resolve_media_file
from .jobs import DuplicateJobError, JobManager
from .ports.repositories import HistoryRepository
from .util import FFmpegError, ToolError, disk_free, format_size
from .web_models import BatchConvertRequest, ConvertRequest

TokenDependency = Callable[..., Any]
CommandBuilder = Callable[[ConvertRequest], list[str]]


def conversion_space_error(path: Path, request: ConvertRequest) -> dict[str, Any] | None:
    """Comprueba que quepa el resultado estimado de una conversión.

    Si no se puede leer el archivo o estimar el tamaño, no se bloquea nada: la
    comprobación es una ayuda, no un requisito.
    """
    if request.action == "info":
        return None
    try:
        data = converter.probe(path)
        estimate = converter.estimate_output(
            data,
            action=request.action,
            value=request.value,
            start=request.start,
            end=request.end,
            suffix=path.suffix,
        )
    except (FFmpegError, ToolError, ValueError, OSError):
        return None
    size = estimate.get("size")
    if not size:
        return None
    target_dir = path.parent
    if request.output_dir and request.output_dir.strip():
        target_dir = Path(request.output_dir.strip()).expanduser()
    free = disk_free(target_dir)
    if free is None:
        return None
    needed = int(int(size) * 1.05)
    if free >= needed:
        return None
    return {
        "detail": (
            "No hay espacio suficiente para convertir este archivo. "
            f"Se estiman {format_size(needed)} y quedan "
            f"{format_size(free)} libres."
        ),
        "required": needed,
        "free": free,
    }


def _batch_convert_request(path: str, payload: BatchConvertRequest) -> ConvertRequest:
    """Reutiliza la configuración de un lote para cada archivo."""
    return ConvertRequest(
        path=path,
        action=payload.action,
        value=payload.value,
        start=payload.start,
        end=payload.end,
        title=payload.title,
        genre=payload.genre,
        tags=list(payload.tags),
        rating=payload.rating,
        output_dir=payload.output_dir,
    )


def create_convert_router(
    *,
    require_token: TokenDependency,
    build_convert_command: CommandBuilder,
    history_repository: HistoryRepository,
    manager_dependency: Callable[..., JobManager],
) -> APIRouter:
    """Crea el router de conversión con las dependencias de la web."""
    router = APIRouter()

    @router.post("/api/convert", dependencies=[Depends(require_token)])
    def api_convert(
        payload: ConvertRequest,
        manager: JobManager = Depends(manager_dependency),
    ) -> Any:
        try:
            command = build_convert_command(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        space = conversion_space_error(Path(payload.path).expanduser(), payload)
        if space is not None:
            return JSONResponse(space, status_code=507)
        try:
            job = manager.submit("convert", command)
        except DuplicateJobError as exc:
            return JSONResponse(
                {
                    "detail": (
                        "Ya hay una conversión idéntica en cola o en curso. "
                        "Cambia la acción, el recorte o los metadatos, o espera a que termine."
                    ),
                    "job_id": exc.job_id,
                },
                status_code=409,
            )
        return {"id": job.id}

    @router.post("/api/convert/batch", dependencies=[Depends(require_token)])
    def api_convert_batch(
        payload: BatchConvertRequest,
        manager: JobManager = Depends(manager_dependency),
    ) -> Any:
        paths = [str(value).strip() for value in payload.paths if str(value).strip()]
        if not paths:
            raise HTTPException(status_code=400, detail="Indica al menos un archivo.")
        if len(paths) > 50:
            raise HTTPException(
                status_code=400, detail="No se pueden convertir más de 50 archivos a la vez."
            )
        if payload.name and payload.name.strip():
            raise HTTPException(
                status_code=400,
                detail="El nombre solo se aplica a una conversión individual.",
            )
        jobs: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for raw in paths:
            item = _batch_convert_request(raw, payload)
            try:
                command = build_convert_command(item)
            except ValueError as exc:
                errors.append({"path": raw, "detail": str(exc), "status": 400})
                continue
            space = conversion_space_error(Path(raw).expanduser(), item)
            if space is not None:
                errors.append({"path": raw, **space, "status": 507})
                continue
            try:
                job = manager.submit("convert", command)
            except DuplicateJobError as exc:
                errors.append(
                    {
                        "path": raw,
                        "detail": ("Ya hay una conversión idéntica en cola o en curso."),
                        "job_id": exc.job_id,
                        "status": 409,
                    }
                )
                continue
            jobs.append({"id": job.id, "path": raw})
        return {"jobs": jobs, "errors": errors}

    @router.post("/api/convert/preview", dependencies=[Depends(require_token)])
    def api_convert_preview(payload: ConvertRequest) -> dict[str, Any]:
        path = Path(payload.path).expanduser()
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"No existe el archivo: {path}")
        try:
            data = converter.probe(path)
        except (FFmpegError, ToolError) as exc:
            raise HTTPException(
                status_code=422, detail=f"No se pudo leer el archivo: {exc}"
            ) from exc
        try:
            estimate = converter.estimate_output(
                data,
                action=payload.action,
                value=payload.value,
                start=payload.start,
                end=payload.end,
                suffix=path.suffix,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        resolved = resolve_media_file(path)
        entry = history_repository.find_by_path(str(resolved)) if resolved is not None else None
        return {
            "source": converter.describe_source(path, data),
            "estimate": estimate,
            "metadata": {
                "title": (entry.title if entry else None) or path.stem,
                "genre": (entry.genre if entry else None) or "",
                "tags": list(entry.tags) if entry else [],
                "rating": entry.rating if entry else None,
                "known": entry is not None,
            },
        }

    return router
