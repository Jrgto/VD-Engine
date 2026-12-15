"""Modelos internos inmutables para las opciones de los comandos.

Estos modelos no dependen de FastAPI ni de Pydantic: son el contrato tipado
entre la frontera HTTP y la capa de aplicación. Los mappers de ``vd.web``
convierten los modelos Pydantic de entrada en estas dataclasses y resuelven
los detalles propios de la frontera, como cookies, rutas y normalización de
etiquetas.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

PlaylistMode = Literal["single", "all", "items"]
ConvertAction = Literal["resolution", "format", "audio", "compress", "trim", "info"]
SubtitleFormat = Literal["vtt", "srt", "best"]


class JobState(StrEnum):
    """Estados válidos de un trabajo en segundo plano."""

    QUEUED = "queued"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


PENDING_JOB_STATUSES = (
    JobState.QUEUED.value,
    JobState.RUNNING.value,
    JobState.SCHEDULED.value,
)
TERMINAL_JOB_STATUSES = (
    JobState.DONE.value,
    JobState.ERROR.value,
    JobState.CANCELLED.value,
    JobState.INTERRUPTED.value,
)
MAX_JOB_LOG_LINES = 200
MAX_SCHEDULE_RUNS = 100


@dataclass(frozen=True, slots=True)
class SubtitleChoice:
    """Pista de subtítulos solicitada o registrada en el historial."""

    language: str
    automatic: bool = False
    forced: bool = False
    name: str | None = None


@dataclass(frozen=True, slots=True)
class SubtitleOptions:
    """Conjunto de pistas de subtítulos que acompañan a una descarga."""

    tracks: tuple[SubtitleChoice, ...] = ()
    format: SubtitleFormat = "best"
    embed: bool = False


def normalize_subtitle_tracks(
    tracks: Sequence[SubtitleChoice],
) -> tuple[SubtitleChoice, ...]:
    """Limpia, normaliza y deduplica las pistas de subtítulos."""
    normalized: list[SubtitleChoice] = []
    seen: set[tuple[str, bool, bool]] = set()
    for track in tracks:
        language = str(track.language).strip().lower()
        if not language:
            continue
        key = (language, bool(track.automatic), bool(track.forced))
        if key in seen:
            continue
        seen.add(key)
        name = track.name.strip() if isinstance(track.name, str) and track.name.strip() else None
        normalized.append(
            SubtitleChoice(
                language=language,
                automatic=bool(track.automatic),
                forced=bool(track.forced),
                name=name,
            )
        )
    return tuple(normalized)


def subtitle_options_from_legacy(
    subtitle: str | None,
    automatic_subtitle: bool = False,
    *,
    format: SubtitleFormat = "best",
    embed: bool = False,
) -> SubtitleOptions:
    """Convierte el contrato antiguo de un solo subtítulo al modelo nuevo."""
    tracks: tuple[SubtitleChoice, ...] = ()
    if subtitle and subtitle.strip():
        tracks = (SubtitleChoice(language=subtitle, automatic=automatic_subtitle),)
    return SubtitleOptions(
        tracks=normalize_subtitle_tracks(tracks),
        format=format,
        embed=embed,
    )


def manual_subtitle_languages(tracks: Sequence[SubtitleChoice]) -> tuple[str, ...]:
    """Idiomas manuales ordenados y sin duplicados."""
    return tuple(
        sorted(
            {track.language for track in normalize_subtitle_tracks(tracks) if not track.automatic},
            key=str.casefold,
        )
    )


def automatic_subtitle_languages(tracks: Sequence[SubtitleChoice]) -> tuple[str, ...]:
    """Idiomas automáticos ordenados y sin duplicados."""
    return tuple(
        sorted(
            {track.language for track in normalize_subtitle_tracks(tracks) if track.automatic},
            key=str.casefold,
        )
    )


def subtitle_languages(tracks: Sequence[SubtitleChoice]) -> tuple[str, ...]:
    """Todos los idiomas solicitados, sin distinguir manuales y automáticos."""
    return tuple(
        sorted({track.language for track in normalize_subtitle_tracks(tracks)}, key=str.casefold)
    )


def legacy_subtitle_fields(tracks: Sequence[SubtitleChoice]) -> tuple[str | None, int]:
    """Primera pista en el formato de las columnas antiguas del historial."""
    normalized = normalize_subtitle_tracks(tracks)
    if not normalized:
        return None, 0
    first = normalized[0]
    return first.language, 1 if first.automatic else 0


def subtitle_format_value(format: SubtitleFormat) -> str:
    """Formato que entiende yt-dlp para ``subtitlesformat``."""
    return "vtt/srt/best" if format == "best" else format


def subtitle_choice_to_dict(choice: SubtitleChoice) -> dict[str, Any]:
    """Representación JSON estable de una pista."""
    return {
        "language": choice.language,
        "automatic": choice.automatic,
        "forced": choice.forced,
        "name": choice.name,
    }


def subtitle_tracks_to_json(tracks: Sequence[SubtitleChoice]) -> str | None:
    """Serializa las pistas para la columna ``subtitles`` del historial."""
    normalized = normalize_subtitle_tracks(tracks)
    if not normalized:
        return None
    return json.dumps(
        [subtitle_choice_to_dict(track) for track in normalized],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def subtitle_tracks_from_json(value: str | None) -> tuple[SubtitleChoice, ...]:
    """Lee la columna JSON con tolerancia a filas antiguas o corruptas."""
    if not value:
        return ()
    try:
        payload = json.loads(value)
    except (TypeError, ValueError):
        return ()
    if not isinstance(payload, list):
        return ()
    tracks: list[SubtitleChoice] = []
    for item in payload:
        if isinstance(item, str):
            tracks.append(SubtitleChoice(language=item))
        elif isinstance(item, dict):
            language = item.get("language")
            if not isinstance(language, str) or not language.strip():
                continue
            name = item.get("name")
            tracks.append(
                SubtitleChoice(
                    language=language,
                    automatic=bool(item.get("automatic", False)),
                    forced=bool(item.get("forced", False)),
                    name=str(name) if isinstance(name, str) and name.strip() else None,
                )
            )
    return normalize_subtitle_tracks(tracks)


@dataclass(frozen=True, slots=True)
class DownloadOptions:
    """Opciones necesarias para construir una descarga no interactiva."""

    url: str
    output_dir: Path = Path("downloads")
    audio: bool = False
    quality: int | None = None
    subtitle: str | None = None
    automatic_subtitle: bool = False
    subtitles: SubtitleOptions = field(default_factory=SubtitleOptions)
    cookies_path: Path | None = None
    cookies_disabled: bool = False
    server: str | None = None
    site: str | None = None
    tags: tuple[str, ...] = ()
    genre: str | None = None
    embed_tags: bool = False
    playlist: PlaylistMode = "single"
    playlist_items: tuple[int, ...] = ()
    only_new: bool = False


@dataclass(frozen=True, slots=True)
class ConvertOptions:
    """Opciones necesarias para construir una conversión no interactiva."""

    input_path: Path
    action: ConvertAction = "info"
    value: str | None = None
    start: float | None = None
    end: float | None = None
    output_dir: Path | None = None
    output_name: str | None = None
    title: str | None = None
    genre: str | None = None
    tags: tuple[str, ...] = ()
    rating: int | None = None
    embed_metadata: bool = True


@dataclass(frozen=True, slots=True)
class JobRecord:
    """Estado persistible de un trabajo de la cola."""

    id: str
    kind: str
    command: tuple[str, ...] = ()
    status: str = "queued"
    progress: float | None = None
    message: str = ""
    log: tuple[str, ...] = ()
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    returncode: int | None = None
    scheduled_at: float | None = None
    result_path: str | None = None


@dataclass(frozen=True, slots=True)
class ScheduleRecord:
    """Estado persistible de una programación recurrente."""

    id: int
    name: str
    kind: str
    command: tuple[str, ...]
    settings: dict[str, Any]
    recurrence: str
    interval_minutes: int | None
    time_of_day: str | None
    weekdays: tuple[int, ...]
    missed_policy: str
    enabled: bool
    next_run_at: float
    last_run_at: float | None = None
    last_job_id: str | None = None
    last_status: str = ""
    run_count: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0


@dataclass(frozen=True, slots=True)
class ScheduleRunRecord:
    """Ejecución registrada de una programación."""

    id: int
    schedule_id: int
    job_id: str | None
    status: str
    action: str
    detail: str | None
    ran_at: float
    next_run_at: float | None


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """Descarga registrada en el historial."""

    id: int
    created_at: str
    title: str
    site: str | None
    source_url: str
    path: str | None
    size_bytes: int | None
    kind: str
    height: int | None
    subtitle: str | None
    subtitle_auto: int
    server: str | None
    duration: float | None
    genre: str | None
    rating: int | None
    status: str
    error: str | None
    subtitles: tuple[SubtitleChoice, ...] = ()
    tags: tuple[str, ...] = ()
    embed_tags: bool = False


@dataclass(frozen=True, slots=True)
class ConversionRecord:
    """Conversión registrada en el historial."""

    id: int
    created_at: str
    title: str | None
    source_path: str
    output_path: str | None
    action: str
    value: str | None
    size_bytes: int | None
    duration: float | None
    status: str
    error: str | None


@dataclass(frozen=True, slots=True)
class TagCount:
    """Etiqueta o género con su número de descargas."""

    name: str
    count: int


@dataclass(frozen=True, slots=True)
class HistoryQuery:
    """Filtros y paginación del historial de descargas."""

    limit: int = 100
    offset: int = 0
    site: str | None = None
    query: str | None = None
    tags: tuple[str, ...] = ()
    tag_mode: str = "any"
    genre: str | None = None
    sort: str = "recent"
    date_from: str | None = None
    date_to: str | None = None
    min_size: int | None = None
    max_size: int | None = None
    min_rating: int | None = None


@dataclass(frozen=True, slots=True)
class ConversionQuery:
    """Filtros y paginación del historial de conversiones."""

    limit: int = 100
    offset: int = 0
    query: str | None = None
    sort: str = "recent"
