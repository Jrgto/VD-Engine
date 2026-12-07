"""Rutas HTTP del historial de descargas y de las conversiones."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from . import history, metadata
from .ports.repositories import HistoryRepository
from .web_models import (
    HistoryBulkRequest,
    HistoryEmbedRequest,
    HistoryOpenRequest,
    HistoryPatch,
)

TokenDependency = Callable[..., Any]
PathOpener = Callable[[str, str], Path]


def _csv_response(rows: list[dict[str, Any]]) -> Response:
    """Serializa el historial filtrado como CSV compatible con Excel."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "Fecha",
            "Título",
            "Sitio",
            "Origen",
            "Archivo",
            "Tamaño (bytes)",
            "Tipo",
            "Altura",
            "Subtítulo",
            "Servidor",
            "Duración (s)",
            "Género",
            "Etiquetas",
            "Estado",
            "Error",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.get("created_at") or "",
                row.get("title") or "",
                row.get("site") or "",
                row.get("source_url") or "",
                row.get("path") or "",
                row.get("size_bytes") if row.get("size_bytes") is not None else "",
                row.get("kind") or "",
                row.get("height") or "",
                row.get("subtitle") or "",
                row.get("server") or "",
                row.get("duration") if row.get("duration") is not None else "",
                row.get("genre") or "",
                ", ".join(row.get("tags") or []),
                row.get("status") or "",
                row.get("error") or "",
            ]
        )
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="historial-descargas.csv"'},
    )


def create_history_router(
    *,
    require_token: TokenDependency,
    normalize_url: Callable[[str], str],
    open_local_path: PathOpener,
    repository: HistoryRepository,
) -> APIRouter:
    """Crea el router de historial y conversiones con las dependencias de la web."""
    router = APIRouter()

    def list_downloads(**kwargs: Any) -> list[dict[str, Any]]:
        return history.list_downloads(repository=repository, **kwargs)

    def count_downloads(**kwargs: Any) -> int:
        return history.count_downloads(repository=repository, **kwargs)

    def find_download_match(**kwargs: Any) -> dict[str, Any] | None:
        return history.find_download_match(repository=repository, **kwargs)

    def list_tags() -> list[dict[str, Any]]:
        return history.list_tags(repository=repository)

    def list_genres() -> list[dict[str, Any]]:
        return history.list_genres(repository=repository)

    def bulk_update_tags(ids: list[int], tags: list[str], mode: str) -> int:
        return history.bulk_update_tags(ids, tags, mode, repository=repository)

    def update_download_metadata(
        download_id: int,
        *,
        tags: list[str] | None = None,
        genre: str | None = None,
        rating: int | history.UnsetType | None = history.UNSET,
    ) -> bool:
        return history.update_download_metadata(
            download_id,
            tags=tags,
            genre=genre,
            rating=rating,
            repository=repository,
        )

    def get_download(download_id: int) -> dict[str, Any] | None:
        return history.get_download(download_id, repository=repository)

    def delete_download(download_id: int) -> bool:
        return history.delete_download(download_id, repository=repository)

    def clear_downloads() -> int:
        return history.clear_downloads(repository=repository)

    def list_conversions(**kwargs: Any) -> list[dict[str, Any]]:
        return history.list_conversions(repository=repository, **kwargs)

    def count_conversions(**kwargs: Any) -> int:
        return history.count_conversions(repository=repository, **kwargs)

    def get_conversion(conversion_id: int) -> dict[str, Any] | None:
        return history.get_conversion(conversion_id, repository=repository)

    def delete_conversion(conversion_id: int) -> bool:
        return history.delete_conversion(conversion_id, repository=repository)

    def clear_conversions() -> int:
        return history.clear_conversions(repository=repository)

    @router.get("/api/history", dependencies=[Depends(require_token)])
    def api_history(
        limit: int = 100,
        offset: int = 0,
        site: str | None = None,
        q: str | None = None,
        tags: Annotated[list[str] | None, Query()] = None,
        tag_mode: str = "any",
        genre: str | None = None,
        sort: str = "recent",
        date_from: str | None = None,
        date_to: str | None = None,
        min_size: int | None = None,
        max_size: int | None = None,
        min_rating: int | None = None,
    ) -> dict[str, Any]:
        filters: dict[str, Any] = {
            "site": site,
            "query": q,
            "tags": tags,
            "tag_mode": tag_mode,
            "genre": genre,
            "date_from": date_from,
            "date_to": date_to,
            "min_size": min_size,
            "max_size": max_size,
            "min_rating": min_rating,
        }
        return {
            "downloads": list_downloads(
                limit=limit,
                offset=offset,
                sort=sort,
                **filters,
            ),
            "total": count_downloads(**filters),
        }

    @router.get("/api/history/lookup", dependencies=[Depends(require_token)])
    def api_history_lookup(
        url: str, title: str | None = None, size_bytes: int | None = None
    ) -> dict[str, Any]:
        try:
            normalized = normalize_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        match = find_download_match(url=normalized, title=title, size_bytes=size_bytes)
        if match is None:
            return {"download": None, "reason": None}
        return match

    @router.get("/api/history/export", dependencies=[Depends(require_token)])
    def api_history_export(
        format: str = "csv",
        site: str | None = None,
        q: str | None = None,
        tags: Annotated[list[str] | None, Query()] = None,
        tag_mode: str = "any",
        genre: str | None = None,
        sort: str = "recent",
        date_from: str | None = None,
        date_to: str | None = None,
        min_size: int | None = None,
        max_size: int | None = None,
        min_rating: int | None = None,
    ) -> Response:
        if format not in {"csv", "json"}:
            raise HTTPException(status_code=400, detail="Formato de exportación no válido.")
        rows = list_downloads(
            limit=10000,
            site=site,
            query=q,
            tags=tags,
            tag_mode=tag_mode,
            genre=genre,
            sort=sort,
            date_from=date_from,
            date_to=date_to,
            min_size=min_size,
            max_size=max_size,
            min_rating=min_rating,
        )
        if format == "json":
            return Response(
                content=json.dumps(rows, ensure_ascii=False, indent=2),
                media_type="application/json",
                headers={"Content-Disposition": 'attachment; filename="historial-descargas.json"'},
            )
        return _csv_response(rows)

    @router.get("/api/history/facets", dependencies=[Depends(require_token)])
    def api_history_facets() -> dict[str, Any]:
        return {"tags": list_tags(), "genres": list_genres()}

    @router.post("/api/history/bulk", dependencies=[Depends(require_token)])
    def api_bulk_history(payload: HistoryBulkRequest) -> dict[str, int]:
        updated = bulk_update_tags(payload.ids, payload.tags, payload.mode)
        return {"updated": updated}

    @router.patch("/api/history/{download_id}", dependencies=[Depends(require_token)])
    def api_update_history(download_id: int, payload: HistoryPatch) -> dict[str, Any]:
        rating: int | history.UnsetType | None = (
            payload.rating if "rating" in payload.model_fields_set else history.UNSET
        )
        if not update_download_metadata(
            download_id, tags=payload.tags, genre=payload.genre, rating=rating
        ):
            raise HTTPException(status_code=404, detail="Descarga no encontrada.")
        return {"download": get_download(download_id)}

    @router.post("/api/history/{download_id}/open", dependencies=[Depends(require_token)])
    def api_open_history(
        download_id: int, payload: HistoryOpenRequest | None = None
    ) -> dict[str, Any]:
        entry = get_download(download_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Descarga no encontrada.")
        path = entry.get("path")
        if not path:
            raise HTTPException(status_code=400, detail="La entrada no tiene archivo.")
        kind = payload.kind if payload is not None else "file"
        try:
            target = open_local_path(str(path), kind)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"opened": True, "path": str(target)}

    @router.post("/api/history/{download_id}/embed", dependencies=[Depends(require_token)])
    def api_embed_history(
        download_id: int, payload: HistoryEmbedRequest | None = None
    ) -> dict[str, Any]:
        entry = get_download(download_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Descarga no encontrada.")
        path = entry.get("path")
        if not path:
            raise HTTPException(status_code=400, detail="La entrada no tiene archivo.")
        target = Path(str(path))
        if not target.is_file():
            raise HTTPException(status_code=404, detail="El archivo ya no existe.")
        if not metadata.supports_embedding(target):
            raise HTTPException(
                status_code=400,
                detail="Solo se pueden incrustar metadatos en MP4, M4A o M4V.",
            )
        requested = payload.rating if payload is not None else None
        rating = (
            requested if requested is not None else history.normalize_rating(entry.get("rating"))
        )
        try:
            metadata.embed_metadata(
                target,
                title=entry.get("title"),
                genre=entry.get("genre"),
                tags=entry.get("tags") or [],
                rating=rating,
            )
        except metadata.MetadataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if requested is not None:
            update_download_metadata(download_id, rating=requested)
        return {"embedded": True, "path": str(target), "rating": rating}

    @router.delete("/api/history/{download_id}", dependencies=[Depends(require_token)])
    def api_delete_history(download_id: int) -> dict[str, bool]:
        if not delete_download(download_id):
            raise HTTPException(status_code=404, detail="Descarga no encontrada.")
        return {"deleted": True}

    @router.delete("/api/history", dependencies=[Depends(require_token)])
    def api_clear_history() -> dict[str, int]:
        return {"deleted": clear_downloads()}

    @router.get("/api/conversions", dependencies=[Depends(require_token)])
    def api_conversions(
        limit: int = 100,
        offset: int = 0,
        q: str | None = None,
        sort: str = "recent",
    ) -> dict[str, Any]:
        return {
            "conversions": list_conversions(limit=limit, offset=offset, query=q, sort=sort),
            "total": count_conversions(query=q),
        }

    @router.post("/api/conversions/{conversion_id}/open", dependencies=[Depends(require_token)])
    def api_open_conversion(
        conversion_id: int, payload: HistoryOpenRequest | None = None
    ) -> dict[str, Any]:
        entry = get_conversion(conversion_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Conversión no encontrada.")
        path = entry.get("output_path")
        if not path:
            raise HTTPException(status_code=400, detail="La conversión no tiene archivo.")
        kind = payload.kind if payload is not None else "file"
        try:
            target = open_local_path(str(path), kind)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"opened": True, "path": str(target)}

    @router.delete("/api/conversions/{conversion_id}", dependencies=[Depends(require_token)])
    def api_delete_conversion(conversion_id: int) -> dict[str, bool]:
        if not delete_conversion(conversion_id):
            raise HTTPException(status_code=404, detail="Conversión no encontrada.")
        return {"deleted": True}

    @router.delete("/api/conversions", dependencies=[Depends(require_token)])
    def api_clear_conversions() -> dict[str, int]:
        return {"deleted": clear_conversions()}

    return router
