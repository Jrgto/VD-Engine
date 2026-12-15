"""Historial persistente de descargas y conversiones.

La persistencia vive en ``vd.infrastructure.sqlite.history_repository``. Este
módulo conserva las reglas de normalización, las utilidades de archivos y una
fachada de compatibilidad para la API funcional histórica.

Nunca se guardan cookies ni cabeceras de sesión: solo metadatos del archivo y su
URL de origen.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from .models import (
    ConversionQuery,
    ConversionRecord,
    HistoryEntry,
    HistoryQuery,
    SubtitleChoice,
    TagCount,
    legacy_subtitle_fields,
    normalize_subtitle_tracks,
    subtitle_choice_to_dict,
)
from .ports.repositories import HistoryRepository

TagMode = Literal["any", "all"]
SortOrder = Literal["recent", "oldest", "title", "size", "duration", "genre", "tag", "rating"]

MAX_TAG_LENGTH = 40
MAX_TAGS = 20
MAX_GENRE_LENGTH = 60
MAX_OPTION_LENGTH = 60

_MEDIA_SUFFIXES = {
    ".mp4",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".flv",
    ".ts",
    ".m4v",
    ".mp3",
    ".m4a",
    ".opus",
    ".ogg",
    ".wav",
    ".flac",
}


def _repository(
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> HistoryRepository:
    if repository is not None:
        return repository
    from .infrastructure.sqlite.history_repository import SQLiteHistoryRepository

    return SQLiteHistoryRepository(db_path)


def database_path(db_path: Path | str | None = None) -> Path:
    """Ruta efectiva de la base de datos (permite sobrescribirla en pruebas)."""
    from .infrastructure.sqlite.history_repository import SQLiteHistoryRepository

    return SQLiteHistoryRepository(db_path).db_path


def _session(db_path: Path | str | None = None):
    """Compatibilidad: devuelve una sesión del repositorio."""
    from .infrastructure.sqlite.history_repository import SQLiteHistoryRepository

    return SQLiteHistoryRepository(db_path).session()


def _existing_tag_ids(connection: Any, tags: Sequence[str]) -> list[int]:
    """Compatibilidad con el helper histórico de etiquetas existentes."""
    from .infrastructure.sqlite.history_repository import existing_tag_ids

    return existing_tag_ids(connection, tags)


def normalize_tag(value: str) -> str:
    """Limpia una etiqueta: sin espacios sobrantes, sin nulos y con límite."""
    text = " ".join(str(value).replace("\x00", " ").split())
    return text[:MAX_TAG_LENGTH].strip()


def normalize_tags(values: Iterable[str] | None) -> list[str]:
    """Limpia, deduplica (sin distinguir mayúsculas) y limita la lista."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values or []:
        tag = normalize_tag(value)
        key = tag.casefold()
        if not tag or key in seen:
            continue
        seen.add(key)
        result.append(tag)
        if len(result) >= MAX_TAGS:
            break
    return result


def normalize_genre(value: str | None) -> str | None:
    """Limpia el género; una cadena vacía se guarda como NULL."""
    if value is None:
        return None
    text = " ".join(str(value).replace("\x00", " ").split())
    return text[:MAX_GENRE_LENGTH].strip() or None


def normalize_option(value: str | None) -> str | None:
    """Limpia un valor corto opcional, como el subtítulo o el servidor."""
    if value is None:
        return None
    text = " ".join(str(value).replace("\x00", " ").split())
    return text[:MAX_OPTION_LENGTH].strip() or None


def normalize_rating(value: int | str | None) -> int | None:
    """Clasificación de Windows: entero de 0 a 99, o None si no es válida."""
    if value is None or value == "":
        return None
    try:
        numeric = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, min(numeric, 99))


class UnsetType:
    """Marcador para distinguir «no cambiar» de «borrar» en las actualizaciones."""

    def __repr__(self) -> str:  # pragma: no cover - solo ayuda al depurar
        return "UNSET"


UNSET = UnsetType()


def site_from_url(url: str) -> str | None:
    """Dominio legible a partir de la URL de origen."""
    target = url if "://" in url else f"https://{url}"
    try:
        host = (urlparse(target).hostname or "").lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host or None


def resolve_media_file(path: Path | str | None) -> Path | None:
    """Devuelve el archivo real descargado, aunque yt-dlp cambiara la extensión."""
    if path is None:
        return None
    candidate = Path(path).expanduser()
    if candidate.is_file():
        return candidate
    parent = candidate.parent
    if not parent.is_dir():
        return None
    matches = [
        item
        for item in parent.glob(f"{candidate.stem}.*")
        if item.is_file() and item.suffix.lower() in _MEDIA_SUFFIXES
    ]
    if not matches:
        return None
    return max(matches, key=lambda item: item.stat().st_size)


def _entry_to_dict(entry: HistoryEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "created_at": entry.created_at,
        "title": entry.title,
        "site": entry.site,
        "source_url": entry.source_url,
        "path": entry.path,
        "size_bytes": entry.size_bytes,
        "kind": entry.kind,
        "height": entry.height,
        "subtitle": entry.subtitle,
        "subtitle_auto": entry.subtitle_auto,
        "server": entry.server,
        "duration": entry.duration,
        "genre": entry.genre,
        "rating": entry.rating,
        "status": entry.status,
        "error": entry.error,
        "subtitles": [subtitle_choice_to_dict(track) for track in entry.subtitles],
        "tags": list(entry.tags),
        "embed_tags": bool(entry.embed_tags),
    }


def _conversion_to_dict(record: ConversionRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "created_at": record.created_at,
        "title": record.title,
        "source_path": record.source_path,
        "output_path": record.output_path,
        "action": record.action,
        "value": record.value,
        "size_bytes": record.size_bytes,
        "duration": record.duration,
        "status": record.status,
        "error": record.error,
    }


def _tag_count_to_dict(item: TagCount) -> dict[str, Any]:
    return {"name": item.name, "count": item.count}


def _download_query(
    *,
    limit: int,
    offset: int = 0,
    site: str | None = None,
    query: str | None = None,
    tags: Sequence[str] | None = None,
    tag_mode: TagMode | str = "any",
    genre: str | None = None,
    sort: SortOrder | str = "recent",
    date_from: str | None = None,
    date_to: str | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    min_rating: int | None = None,
) -> HistoryQuery:
    return HistoryQuery(
        limit=limit,
        offset=offset,
        site=site,
        query=query,
        tags=tuple(normalize_tags(tags)),
        tag_mode=str(tag_mode),
        genre=genre,
        sort=str(sort),
        date_from=date_from,
        date_to=date_to,
        min_size=min_size,
        max_size=max_size,
        min_rating=normalize_rating(min_rating),
    )


def record_download(
    *,
    url: str,
    title: str,
    site: str | None = None,
    path: Path | str | None = None,
    kind: str = "video",
    height: int | None = None,
    subtitle: str | None = None,
    automatic_subtitle: bool = False,
    subtitles: Sequence[SubtitleChoice] | None = None,
    server: str | None = None,
    duration: float | None = None,
    genre: str | None = None,
    tags: Sequence[str] | None = None,
    embed_tags: bool = False,
    rating: int | None = None,
    status: str = "done",
    error: str | None = None,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> int | None:
    """Guarda una descarga. Nunca lanza: un fallo de historial no rompe la descarga."""
    resolved = resolve_media_file(path)
    size = resolved.stat().st_size if resolved is not None else None
    stored_path = str(resolved) if resolved is not None else (str(path) if path else None)
    tracks = normalize_subtitle_tracks(subtitles or ())
    if not tracks:
        legacy_subtitle = normalize_option(subtitle)
        if legacy_subtitle:
            tracks = normalize_subtitle_tracks(
                (SubtitleChoice(language=legacy_subtitle, automatic=automatic_subtitle),)
            )
    if tracks:
        legacy_subtitle, subtitle_auto = legacy_subtitle_fields(tracks)
    else:
        legacy_subtitle = normalize_option(subtitle)
        subtitle_auto = 1 if automatic_subtitle else 0
    entry = HistoryEntry(
        id=0,
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        title=str(title).strip() or "video",
        site=site or site_from_url(url),
        source_url=url,
        path=stored_path,
        size_bytes=size,
        kind=kind,
        height=height,
        subtitle=legacy_subtitle,
        subtitle_auto=subtitle_auto,
        server=normalize_option(server),
        duration=duration,
        genre=normalize_genre(genre),
        rating=normalize_rating(rating),
        status=status,
        error=error,
        subtitles=tracks,
        tags=tuple(normalize_tags(tags)),
        embed_tags=bool(embed_tags),
    )
    return _repository(db_path, repository).record_download(entry)


def list_downloads(
    *,
    limit: int = 100,
    offset: int = 0,
    site: str | None = None,
    query: str | None = None,
    tags: Sequence[str] | None = None,
    tag_mode: TagMode | str = "any",
    genre: str | None = None,
    sort: SortOrder | str = "recent",
    date_from: str | None = None,
    date_to: str | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    min_rating: int | None = None,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> list[dict[str, Any]]:
    """Devuelve las descargas más recientes, con filtros y orden opcionales."""
    filters = _download_query(
        limit=limit,
        offset=offset,
        site=site,
        query=query,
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
    entries = _repository(db_path, repository).list_downloads(filters)
    return [_entry_to_dict(entry) for entry in entries]


def count_downloads(
    *,
    site: str | None = None,
    query: str | None = None,
    tags: Sequence[str] | None = None,
    tag_mode: TagMode | str = "any",
    genre: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    min_rating: int | None = None,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> int:
    """Cuenta las descargas que cumplen los mismos filtros que `list_downloads`."""
    filters = _download_query(
        limit=1,
        site=site,
        query=query,
        tags=tags,
        tag_mode=tag_mode,
        genre=genre,
        date_from=date_from,
        date_to=date_to,
        min_size=min_size,
        max_size=max_size,
        min_rating=min_rating,
    )
    return _repository(db_path, repository).count_downloads(filters)


def get_download(
    download_id: int,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> dict[str, Any] | None:
    """Devuelve una entrada concreta con sus etiquetas."""
    entry = _repository(db_path, repository).get_download(download_id)
    return _entry_to_dict(entry) if entry is not None else None


def find_download_by_path(
    path: Path | str,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> dict[str, Any] | None:
    """Busca la descarga más reciente asociada a un archivo concreto."""
    resolved = resolve_media_file(path)
    if resolved is None:
        return None
    entry = _repository(db_path, repository).find_by_path(str(resolved))
    return _entry_to_dict(entry) if entry is not None else None


def find_download_by_url(
    url: str,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> dict[str, Any] | None:
    """Busca la descarga más reciente con la misma URL de origen."""
    value = str(url or "").strip()
    if not value:
        return None
    entry = _repository(db_path, repository).find_by_url(value)
    return _entry_to_dict(entry) if entry is not None else None


def find_download_match(
    *,
    url: str | None = None,
    title: str | None = None,
    size_bytes: int | None = None,
    tolerance: float = 0.05,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> dict[str, Any] | None:
    """Busca una descarga ya completada por URL exacta o por título y tamaño."""
    repo = _repository(db_path, repository)
    if url:
        found = repo.find_by_url(url)
        if found is not None:
            return {"download": _entry_to_dict(found), "reason": "url"}

    clean_title = " ".join(str(title or "").replace("\x00", " ").split())
    try:
        expected = int(size_bytes) if size_bytes is not None else 0
    except (TypeError, ValueError):
        expected = 0
    if not clean_title or expected <= 0:
        return None
    found = repo.find_by_title_size(clean_title, expected, tolerance)
    if found is None:
        return None
    return {"download": _entry_to_dict(found), "reason": "title_size"}


def update_download_metadata(
    download_id: int,
    *,
    tags: Sequence[str] | None = None,
    genre: str | None = None,
    rating: int | UnsetType | None = UNSET,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> bool:
    """Reemplaza las etiquetas, el género y/o la clasificación de una entrada."""
    update_rating = not isinstance(rating, UnsetType)
    clean_rating = None if isinstance(rating, UnsetType) else normalize_rating(rating)
    return _repository(db_path, repository).update_metadata(
        download_id,
        tags=tuple(normalize_tags(tags)) if tags is not None else None,
        genre=normalize_genre(genre),
        update_genre=genre is not None,
        rating=clean_rating,
        update_rating=update_rating,
    )


def bulk_update_tags(
    ids: Sequence[int],
    tags: Sequence[str],
    mode: Literal["add", "remove", "replace"] | str = "add",
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> int:
    """Aplica etiquetas a varias entradas. Devuelve cuántas existían."""
    clean_tags = tuple(normalize_tags(tags))
    if not ids or not clean_tags:
        return 0
    return _repository(db_path, repository).bulk_update_tags(
        tuple(int(value) for value in ids), clean_tags, str(mode)
    )


def list_tags(
    *, db_path: Path | str | None = None, repository: HistoryRepository | None = None
) -> list[dict[str, Any]]:
    """Etiquetas existentes con su número de descargas."""
    return [_tag_count_to_dict(item) for item in _repository(db_path, repository).list_tags()]


def list_genres(
    *, db_path: Path | str | None = None, repository: HistoryRepository | None = None
) -> list[dict[str, Any]]:
    """Géneros existentes con su número de descargas."""
    return [_tag_count_to_dict(item) for item in _repository(db_path, repository).list_genres()]


def delete_download(
    download_id: int,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> bool:
    """Borra una entrada concreta; devuelve si existía."""
    return _repository(db_path, repository).delete_download(download_id)


def clear_downloads(
    *, db_path: Path | str | None = None, repository: HistoryRepository | None = None
) -> int:
    """Vacía el historial y devuelve cuántas entradas se borraron."""
    return _repository(db_path, repository).clear_downloads()


def normalize_conversion_value(value: str | None) -> str | None:
    """Limpia el valor de una conversión (formato, resolución, rango…)."""
    if value is None:
        return None
    text = " ".join(str(value).replace("\x00", " ").split())
    return text[:80] or None


def record_conversion(
    *,
    source: Path | str,
    output: Path | str | None,
    action: str,
    value: str | None = None,
    title: str | None = None,
    duration: float | None = None,
    status: str = "done",
    error: str | None = None,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> int | None:
    """Guarda una conversión terminada. Nunca lanza."""
    resolved = resolve_media_file(output) if output is not None else None
    size = resolved.stat().st_size if resolved is not None else None
    stored_output = str(resolved) if resolved is not None else (str(output) if output else None)
    record = ConversionRecord(
        id=0,
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        title=(title or "").strip() or (Path(source).stem if source else None),
        source_path=str(source),
        output_path=stored_output,
        action=normalize_conversion_value(action) or "convert",
        value=normalize_conversion_value(value),
        size_bytes=size,
        duration=duration,
        status=status,
        error=error,
    )
    return _repository(db_path, repository).record_conversion(record)


def list_conversions(
    *,
    limit: int = 100,
    offset: int = 0,
    query: str | None = None,
    sort: str = "recent",
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> list[dict[str, Any]]:
    """Devuelve las conversiones más recientes, con búsqueda opcional."""
    filters = ConversionQuery(limit=limit, offset=offset, query=query, sort=sort)
    return [
        _conversion_to_dict(record)
        for record in _repository(db_path, repository).list_conversions(filters)
    ]


def count_conversions(
    *,
    query: str | None = None,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> int:
    """Cuenta las conversiones que cumplen la búsqueda."""
    return _repository(db_path, repository).count_conversions(ConversionQuery(query=query))


def get_conversion(
    conversion_id: int,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> dict[str, Any] | None:
    """Devuelve una conversión concreta."""
    record = _repository(db_path, repository).get_conversion(conversion_id)
    return _conversion_to_dict(record) if record is not None else None


def delete_conversion(
    conversion_id: int,
    *,
    db_path: Path | str | None = None,
    repository: HistoryRepository | None = None,
) -> bool:
    """Borra una conversión concreta; devuelve si existía."""
    return _repository(db_path, repository).delete_conversion(conversion_id)


def clear_conversions(
    *, db_path: Path | str | None = None, repository: HistoryRepository | None = None
) -> int:
    """Vacía el historial de conversiones y devuelve cuántas borró."""
    return _repository(db_path, repository).clear_conversions()
