"""Rutas HTTP de presets de descarga y conversión."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from .ports.repositories import PresetRepository
from .web_models import PresetRequest

TokenDependency = Callable[..., Any]


def create_presets_router(
    *, require_token: TokenDependency, repository: PresetRepository
) -> APIRouter:
    """Crea el router de presets con el repositorio inyectado."""
    router = APIRouter()

    @router.get("/api/presets", dependencies=[Depends(require_token)])
    def api_presets(kind: str | None = None) -> dict[str, Any]:
        return {"presets": repository.get_all(kind=kind)}

    @router.post("/api/presets", dependencies=[Depends(require_token)])
    def api_save_preset(payload: PresetRequest) -> dict[str, Any]:
        saved = repository.save(name=payload.name, kind=payload.kind, settings=payload.settings)
        if saved is None:
            raise HTTPException(
                status_code=400,
                detail="El nombre del preset no puede estar vacío.",
            )
        return {"preset": saved}

    @router.delete("/api/presets/{preset_id}", dependencies=[Depends(require_token)])
    def api_delete_preset(preset_id: int) -> dict[str, bool]:
        if not repository.delete(preset_id):
            raise HTTPException(status_code=404, detail="Preset no encontrado.")
        return {"deleted": True}

    return router
