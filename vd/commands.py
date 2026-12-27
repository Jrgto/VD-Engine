"""Constructores de comandos no interactivos para descargas y conversiones.

Estos comandos son la interfaz entre la web y el CLI: la web no reimplementa
la lógica de descarga ni de conversión, solo construye la misma orden que
ejecutaría un usuario desde la terminal. Los constructores reciben modelos
internos inmutables y no dependen de FastAPI ni de Pydantic.
"""

from __future__ import annotations

from .models import (
    ConvertOptions,
    DownloadOptions,
    automatic_subtitle_languages,
    manual_subtitle_languages,
    normalize_subtitle_tracks,
    subtitle_options_from_legacy,
)


def normalize_url(value: str) -> str:
    """Añade https:// si falta y rechaza valores vacíos."""
    url = value.strip()
    if not url:
        raise ValueError("La URL está vacía.")
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url


def build_download_command(options: DownloadOptions) -> list[str]:
    """Argumentos no interactivos para ``python -m vd download``."""
    url = normalize_url(options.url)
    output = options.output_dir.expanduser()
    output.mkdir(parents=True, exist_ok=True)

    command = [
        "-m",
        "vd",
        "download",
        url,
        "--yes",
        "--output",
        str(output),
    ]
    if options.audio:
        command.append("--audio")
    if options.quality:
        command.extend(["--quality", str(options.quality)])
    subtitles = options.subtitles
    if not subtitles.tracks and options.subtitle:
        subtitles = subtitle_options_from_legacy(
            options.subtitle,
            options.automatic_subtitle,
            format=subtitles.format,
            embed=subtitles.embed,
        )
    tracks = normalize_subtitle_tracks(subtitles.tracks)
    manual = manual_subtitle_languages(tracks)
    automatic = automatic_subtitle_languages(tracks)
    embed = bool(tracks) and subtitles.embed and not options.audio
    if embed:
        # Al incrustar, yt-dlp descarga los subtítulos de todos modos, pero no
        # deben quedar archivos sueltos. Solo --write-auto-subs sigue siendo
        # necesario para distinguir las pistas automáticas de las manuales.
        if manual:
            command.extend(["--sub-langs", ",".join(manual)])
        if automatic:
            command.append("--write-auto-subs")
            command.extend(["--sub-langs", ",".join(automatic)])
        command.extend(["--sub-format", "srt", "--embed-subs"])
    else:
        if manual:
            command.append("--write-subs")
            command.extend(["--sub-langs", ",".join(manual)])
        if automatic:
            command.append("--write-auto-subs")
            command.extend(["--sub-langs", ",".join(automatic)])
        if tracks and subtitles.format != "best":
            command.extend(["--sub-format", subtitles.format])
    if options.cookies_disabled:
        command.extend(["--cookies", "none"])
    elif options.cookies_path is not None:
        command.extend(["--cookies", str(options.cookies_path)])
    if options.server:
        command.extend(["--server", options.server])
    for tag in sorted(options.tags, key=str.casefold):
        command.extend(["--tag", tag])
    if options.genre:
        command.extend(["--genre", options.genre])
    if options.embed_tags:
        command.append("--embed-tags")
    if options.playlist == "all":
        command.append("--playlist")
    elif options.playlist == "items":
        items = sorted({int(item) for item in options.playlist_items if int(item) > 0})
        if not items:
            raise ValueError("Selecciona al menos una entrada de la lista.")
        command.extend(["--playlist-items", ",".join(str(item) for item in items)])
    else:
        command.append("--no-playlist")
    if options.only_new:
        command.append("--only-new")
    return command


def build_schedule_command(options: DownloadOptions | ConvertOptions) -> list[str]:
    """Construye los argumentos de una programación desde opciones tipadas."""
    if isinstance(options, DownloadOptions):
        return build_download_command(options)
    if isinstance(options, ConvertOptions):
        return build_convert_command(options)
    raise ValueError("El tipo de configuración de la programación no es válido.")


def build_convert_command(options: ConvertOptions) -> list[str]:
    """Argumentos no interactivos para ``python -m vd convert``."""
    path = options.input_path.expanduser()
    if not path.is_file():
        raise ValueError(f"No existe el archivo: {path}")

    command = ["-m", "vd", "convert", str(path)]
    if options.action == "resolution":
        if options.value not in {"1080", "720", "480", "360"}:
            raise ValueError("Resolución no válida.")
        command.extend(["--resolution", str(options.value)])
    elif options.action == "format":
        if options.value not in {"avi", "mkv", "webm", "gif", "mp4"}:
            raise ValueError("Formato no válido.")
        command.extend(["--format", str(options.value)])
    elif options.action == "audio":
        if options.value not in {"mp3", "ogg", "wav", "m4a"}:
            raise ValueError("Formato de audio no válido.")
        command.extend(["--audio", str(options.value)])
    elif options.action == "compress":
        if options.value not in {"23", "28", "33"}:
            raise ValueError("Nivel de compresión no válido.")
        command.extend(["--compress", str(options.value)])
    elif options.action == "trim":
        if options.start is None or options.end is None:
            raise ValueError("Indica el inicio y el fin del recorte.")
        if options.start < 0 or options.end <= options.start:
            raise ValueError("Los tiempos deben cumplir 0 <= inicio < fin.")
        command.extend(["--trim", str(options.start), str(options.end)])
    else:
        command.append("--info")

    if options.action != "info":
        if options.output_dir is not None:
            target = options.output_dir.expanduser()
            if target.exists() and not target.is_dir():
                raise ValueError(f"La carpeta de salida no es una carpeta: {target}")
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"No se pudo crear la carpeta de salida: {target}") from exc
            command.extend(["--output", str(target)])
        if options.output_name and options.output_name.strip():
            name = options.output_name.strip()
            if len(name) > 100:
                raise ValueError("El nombre no puede superar los 100 caracteres.")
            if any(separator in name for separator in ("/", "\\")) or name in {".", ".."}:
                raise ValueError("El nombre no puede contener rutas.")
            command.extend(["--name", name])
        if options.embed_metadata:
            if options.title and options.title.strip():
                command.extend(["--title", options.title.strip()])
            if options.genre and options.genre.strip():
                command.extend(["--genre", options.genre.strip()])
            clean_tags = sorted(
                (tag.strip() for tag in options.tags if tag.strip()),
                key=str.casefold,
            )
            for tag in clean_tags:
                command.extend(["--tag", tag])
            if options.rating is not None:
                command.extend(["--rating", str(options.rating)])
    return command
