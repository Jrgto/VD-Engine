"""Mappers y wrappers de la frontera HTTP hacia la capa de comandos.

Este módulo es el único punto que conoce a la vez los DTO de Pydantic y los
modelos internos de ``vd.models``. La capa de comandos permanece libre de
FastAPI y Pydantic; ``vd.web`` se limita a componer la aplicación y a inyectar
estos wrappers en los routers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import commands, history
from .config import DOWNLOADS_DIR
from .cookies import resolve_cookie_arg
from .models import (
    ConvertOptions,
    DownloadOptions,
    SubtitleChoice,
    SubtitleOptions,
    legacy_subtitle_fields,
    normalize_subtitle_tracks,
    subtitle_options_from_legacy,
)
from .web_models import ConvertRequest, DownloadRequest

CookiePresets = dict[str, tuple[str, Path]]


def resolve_cookie_path(value: str | None, *, presets: CookiePresets | None = None) -> Path | None:
    """Convierte un alias o ruta en un archivo existente, o None."""
    path = resolve_cookie_arg(value, presets=presets)
    if path is not None and not path.is_file():
        raise ValueError(f"No existe el archivo de cookies: {path}")
    return path


def _cookies_from_request(
    value: str | None, *, presets: CookiePresets | None = None
) -> tuple[Path | None, bool]:
    """Traduce el valor HTTP de cookies a ruta resuelta o desactivación."""
    raw = value or ""
    if raw and raw.strip().lower() == "none":
        return None, True
    if raw:
        return resolve_cookie_path(raw, presets=presets), False
    return None, False


def _subtitles_from_request(request: DownloadRequest) -> SubtitleOptions:
    """Acepta el contrato nuevo de pistas y el antiguo de un solo subtítulo."""
    if request.subtitles:
        tracks = normalize_subtitle_tracks(
            tuple(
                SubtitleChoice(
                    language=track.language,
                    automatic=track.automatic,
                    forced=track.forced,
                    name=track.name,
                )
                for track in request.subtitles
            )
        )
        if tracks:
            return SubtitleOptions(
                tracks=tracks,
                format=request.subtitle_format,
                embed=request.embed_subtitles,
            )
    return subtitle_options_from_legacy(
        request.subtitle,
        request.automatic_subtitle,
        format=request.subtitle_format,
        embed=request.embed_subtitles,
    )


def download_options_from_request(
    request: DownloadRequest,
    *,
    downloads_dir: Path | None = None,
    cookie_presets: CookiePresets | None = None,
) -> DownloadOptions:
    """Convierte el DTO HTTP de descarga en opciones internas tipadas."""
    output = Path(request.output).expanduser() if request.output else downloads_dir or DOWNLOADS_DIR
    cookies_path, cookies_disabled = _cookies_from_request(request.cookies, presets=cookie_presets)
    subtitles = _subtitles_from_request(request)
    legacy_subtitle, legacy_auto = legacy_subtitle_fields(subtitles.tracks)
    return DownloadOptions(
        url=request.url,
        output_dir=output,
        audio=request.audio,
        quality=request.quality,
        subtitle=legacy_subtitle,
        automatic_subtitle=bool(legacy_auto),
        subtitles=subtitles,
        cookies_path=cookies_path,
        cookies_disabled=cookies_disabled,
        server=request.server,
        tags=tuple(history.normalize_tags(request.tags)),
        genre=history.normalize_genre(request.genre),
        embed_tags=request.embed_tags,
        playlist=request.playlist,
        playlist_items=tuple(request.playlist_items),
        only_new=request.only_new,
    )


def convert_options_from_request(request: ConvertRequest) -> ConvertOptions:
    """Convierte el DTO HTTP de conversión en opciones internas tipadas."""
    output_dir = None
    if request.output_dir and request.output_dir.strip():
        output_dir = Path(request.output_dir.strip()).expanduser()
    embed_metadata = bool(
        (request.title and request.title.strip())
        or (request.genre and request.genre.strip())
        or any(tag.strip() for tag in request.tags)
        or request.rating is not None
    )
    return ConvertOptions(
        input_path=Path(request.path).expanduser(),
        action=request.action,
        value=request.value,
        start=request.start,
        end=request.end,
        output_dir=output_dir,
        output_name=request.name,
        title=request.title,
        genre=request.genre,
        tags=tuple(request.tags),
        rating=request.rating,
        embed_metadata=embed_metadata,
    )


def build_download_command(
    request: DownloadRequest,
    *,
    downloads_dir: Path | None = None,
    cookie_presets: CookiePresets | None = None,
) -> list[str]:
    """Mapea el DTO de descarga y construye los argumentos."""
    return commands.build_download_command(
        download_options_from_request(
            request,
            downloads_dir=downloads_dir,
            cookie_presets=cookie_presets,
        )
    )


def build_convert_command(request: ConvertRequest) -> list[str]:
    """Mapea el DTO de conversión y construye los argumentos."""
    return commands.build_convert_command(convert_options_from_request(request))


def build_schedule_command(
    kind: str,
    settings: dict[str, Any],
    *,
    downloads_dir: Path | None = None,
    cookie_presets: CookiePresets | None = None,
) -> list[str]:
    """Valida los settings de una programación y construye sus argumentos."""
    try:
        if kind == "download":
            options: DownloadOptions | ConvertOptions = download_options_from_request(
                DownloadRequest(**settings),
                downloads_dir=downloads_dir,
                cookie_presets=cookie_presets,
            )
        elif kind == "convert":
            options = convert_options_from_request(ConvertRequest(**settings))
        else:
            raise ValueError("El tipo de programación no es válido.")
    except ValidationError as exc:
        errors = exc.errors()
        message = str(errors[0].get("msg") if errors else "Datos no válidos")
        raise ValueError(f"Configuración de la programación no válida: {message}") from exc
    return commands.build_schedule_command(options)
