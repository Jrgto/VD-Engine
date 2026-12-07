"""Modelos de petición compartidos por la API web.

Viven aparte de ``vd.web`` para que los routers puedan importarlos sin crear
ciclos de importación.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ProbeRequest(BaseModel):
    url: str
    cookies: str | None = None
    server: str | None = None


class SubtitleTrackRequest(BaseModel):
    """Pista de subtítulos tal como llega por la API."""

    language: str
    automatic: bool = False
    forced: bool = False
    name: str | None = None


class DownloadRequest(BaseModel):
    url: str
    audio: bool = False
    quality: int | None = Field(default=None, ge=1, le=4320)
    subtitle: str | None = None
    automatic_subtitle: bool = False
    subtitles: list[SubtitleTrackRequest] = Field(default_factory=list)
    subtitle_format: Literal["vtt", "srt", "best"] = "best"
    embed_subtitles: bool = False
    cookies: str | None = None
    output: str | None = None
    server: str | None = None
    tags: list[str] = Field(default_factory=list)
    genre: str | None = None
    embed_tags: bool = False
    scheduled_at: str | None = None
    playlist: Literal["single", "all", "items"] = "single"
    playlist_items: list[int] = Field(default_factory=list)
    only_new: bool = False


class PresetRequest(BaseModel):
    name: str
    kind: Literal["download", "convert"]
    settings: dict[str, Any] = Field(default_factory=dict)


class HistoryPatch(BaseModel):
    tags: list[str] | None = None
    genre: str | None = None
    rating: int | None = Field(default=None, ge=0, le=99)


class HistoryBulkRequest(BaseModel):
    ids: list[int]
    tags: list[str]
    mode: Literal["add", "remove", "replace"] = "add"


class HistoryEmbedRequest(BaseModel):
    rating: int | None = Field(default=None, ge=0, le=99)


class ConvertRequest(BaseModel):
    path: str
    action: Literal["resolution", "format", "audio", "compress", "trim", "info"] = "info"
    value: str | None = None
    start: float | None = None
    end: float | None = None
    title: str | None = None
    genre: str | None = None
    tags: list[str] = Field(default_factory=list)
    rating: int | None = Field(default=None, ge=0, le=99)
    output_dir: str | None = None
    name: str | None = None


class BatchConvertRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)
    action: Literal["resolution", "format", "audio", "compress", "trim", "info"] = "info"
    value: str | None = None
    start: float | None = None
    end: float | None = None
    title: str | None = None
    genre: str | None = None
    tags: list[str] = Field(default_factory=list)
    rating: int | None = Field(default=None, ge=0, le=99)
    output_dir: str | None = None
    name: str | None = None


class BrowseRequest(BaseModel):
    kind: Literal["file", "folder", "files"]


class CleanRequest(BaseModel):
    older_than: str = "7d"
    dry_run: bool = False
    cache_only: bool = False


class HistoryOpenRequest(BaseModel):
    kind: Literal["file", "folder"] = "file"


class ScheduleRequest(BaseModel):
    name: str
    kind: Literal["download", "convert"]
    settings: dict[str, Any] = Field(default_factory=dict)
    recurrence: Literal["interval", "daily", "weekly"] = "daily"
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str | None = None
    weekdays: list[int] = Field(default_factory=list)
    missed_policy: Literal["catch_up_once", "skip"] = "catch_up_once"
    enabled: bool = True


class SchedulePatch(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    settings: dict[str, Any] | None = None
    recurrence: Literal["interval", "daily", "weekly"] | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str | None = None
    weekdays: list[int] | None = None
    missed_policy: Literal["catch_up_once", "skip"] | None = None


class ScheduleDuplicateRequest(BaseModel):
    name: str | None = None
