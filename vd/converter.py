"""Conversor de medios con ffmpeg.

Los comandos se construyen en funciones puras para poder probarlos; la
ejecución va siempre por `util.run`, que convierte los fallos de ffmpeg en
errores legibles en lugar de matar el proceso.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

from . import history, metadata
from .util import (
    FFmpegError,
    ToolError,
    format_duration,
    format_size,
    probe,
    require_tools,
    run_ffmpeg,
    sanitize_filename,
    unique_path,
)

RESOLUTIONS = {
    1080: (1920, 1080, "1080p"),
    720: (1280, 720, "720p"),
    480: (854, 480, "480p"),
    360: (640, 360, "360p"),
}

AUDIO_FORMATS = {
    "mp3": ("libmp3lame", "192k"),
    "ogg": ("libvorbis", "192k"),
    "wav": ("pcm_s16le", None),
    "m4a": ("aac", "192k"),
}

# -loglevel error mantiene la salida limpia; -progress emite el avance por stdout.
_FF = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]

# Heurísticas para la vista previa. Son solo orientativas: el tamaño real
# depende del contenido, del codificador y del contenedor.
_VIDEO_BPP = {"h264": 0.075, "vp9": 0.048}
_COMPRESSION_FACTORS = {23: 0.62, 28: 0.45, 33: 0.32}
_AUDIO_BITRATES = {"mp3": 192_000, "ogg": 192_000, "wav": 1_411_200, "m4a": 192_000}
_AUDIO_LABELS = {
    "mp3": "MP3 192 kb/s",
    "ogg": "Ogg Vorbis 192 kb/s",
    "wav": "WAV PCM 16 bits",
    "m4a": "AAC 192 kb/s",
}
_MAX_TAGS = 20
_MAX_TAG_LENGTH = 40
_MAX_TITLE_LENGTH = 200
_MAX_GENRE_LENGTH = 60


def scale_filter(width: int, height: int) -> str:
    """Escala sin deformar, sin ampliar y con dimensiones pares.

    `min(iw,W)` evita el upscaling; force_original_aspect_ratio conserva la
    proporción (clave en vídeo vertical) y force_divisible_by=2 evita que
    libx264 rechace dimensiones impares.
    """
    return (
        rf"scale=w=min(iw\,{width}):h=min(ih\,{height}):"
        r"force_original_aspect_ratio=decrease:force_divisible_by=2"
    )


def resolution_cmd(src: Path, out: Path, width: int, height: int) -> list[str]:
    return [
        *_FF,
        "-i",
        str(src),
        "-vf",
        scale_filter(width, height),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-y",
        str(out),
    ]


def format_cmd(src: Path, out: Path, fmt: str) -> list[str]:
    if fmt == "mkv":
        # Primero se intenta copia directa (rápida); si falla se recodifica.
        return [*_FF, "-i", str(src), "-map", "0", "-c", "copy", "-y", str(out)]
    if fmt == "avi":
        return [
            *_FF,
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-y",
            str(out),
        ]
    if fmt == "webm":
        return [
            *_FF,
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libvpx-vp9",
            "-crf",
            "32",
            "-b:v",
            "0",
            "-row-mt",
            "1",
            "-c:a",
            "libopus",
            "-b:a",
            "128k",
            "-y",
            str(out),
        ]
    if fmt == "mp4":
        return [
            *_FF,
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-y",
            str(out),
        ]
    raise ValueError(f"Formato no soportado: {fmt}")


def reencode_cmd(src: Path, out: Path, fmt: str) -> list[str]:
    """Recodificación de respaldo para mkv cuando `-c copy` falla."""
    if fmt == "webm":
        return [
            *_FF,
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libvpx-vp9",
            "-crf",
            "32",
            "-b:v",
            "0",
            "-row-mt",
            "1",
            "-c:a",
            "libopus",
            "-b:a",
            "160k",
            "-y",
            str(out),
        ]
    return [
        *_FF,
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-crf",
        "22",
        "-preset",
        "medium",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-y",
        str(out),
    ]


def audio_cmd(src: Path, out: Path, fmt: str) -> list[str]:
    codec, bitrate = AUDIO_FORMATS[fmt]
    cmd = [
        *_FF,
        "-i",
        str(src),
        "-map",
        "0:a:0?",
        "-vn",
        "-c:a",
        codec,
    ]
    if bitrate:
        cmd += ["-b:a", bitrate]
    return [*cmd, "-y", str(out)]


def compress_cmd(src: Path, out: Path, crf: int) -> list[str]:
    return [
        *_FF,
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-preset",
        "medium",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        "-y",
        str(out),
    ]


def trim_cmd(
    src: Path, out: Path, start: float, duration: float, *, copy: bool = False
) -> list[str]:
    """Recorte exacto por defecto.

    Con `-c copy` el corte cae en el keyframe anterior (un clip de 1s puede
    salir de 1,6s), por eso se recodifica; solo se copia si se pide.
    """
    base = [*_FF, "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}"]
    if copy:
        return [
            *base,
            "-map",
            "0",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-y",
            str(out),
        ]
    return [
        *base,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-y",
        str(out),
    ]


def gif_cmd(
    src: Path, out: Path, palette: Path, *, fps: int = 12, width: int = 640
) -> list[list[str]]:
    graph = f"fps={fps},scale={width}:-2:flags=lanczos"
    return [
        [*_FF, "-i", str(src), "-vf", f"{graph},palettegen", "-y", str(palette)],
        [
            *_FF,
            "-i",
            str(src),
            "-i",
            str(palette),
            "-lavfi",
            f"{graph}[x];[x][1:v]paletteuse",
            "-y",
            str(out),
        ],
    ]


def _run(cmd: list[str], label: str, *, duration: float | None = None) -> None:
    started = time.monotonic()
    print(f"{label}...")
    last_percent = -1

    def report(value: float) -> None:
        nonlocal last_percent
        percent = max(0, min(100, int(value)))
        if percent == last_percent:
            return
        last_percent = percent
        print(f"Progreso: {percent}%", end="\r", flush=True)

    try:
        run_ffmpeg(cmd, duration=duration, on_progress=report if duration else None)
    finally:
        if last_percent >= 0:
            print()
    print(f"Listo en {time.monotonic() - started:.1f}s")


_NAME_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".gif",
    ".mp3",
    ".m4a",
    ".ogg",
    ".wav",
    ".flac",
}


def _output_for(
    src: Path,
    suffix: str,
    ext: str | None = None,
    *,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    """Calcula la ruta de salida, sin sobrescribir y con carpeta/nombre opcionales."""
    folder = Path(output_dir).expanduser() if output_dir else src.parent
    if output_dir:
        folder.mkdir(parents=True, exist_ok=True)
    if name and name.strip():
        stem = sanitize_filename(name.strip(), max_length=100, fallback=src.stem)
        raw_suffix = Path(stem).suffix.lower()
        if raw_suffix in _NAME_EXTENSIONS:
            stem = sanitize_filename(stem[: -len(raw_suffix)], max_length=100, fallback=src.stem)
    else:
        stem = sanitize_filename(src.stem, max_length=100)
    return unique_path(folder / f"{stem}{suffix}{ext or src.suffix}")


def _video_container(src: Path) -> str:
    """Contenedor de salida compatible con la recodificación (h264/aac)."""
    suffix = src.suffix.lower()
    return suffix if suffix in {".mp4", ".m4v", ".mov", ".mkv"} else ".mp4"


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def _fit_within(width: int, height: int, max_width: int, max_height: int) -> tuple[int, int]:
    """Escala conservando la proporción, sin ampliar y con dimensiones pares."""
    if width <= 0 or height <= 0:
        return 0, 0
    scale = min(1.0, max_width / width, max_height / height)
    return _even(width * scale), _even(height * scale)


def _estimated_video_bitrate(width: int, height: int, fps: float, bpp: float) -> int:
    if width <= 0 or height <= 0:
        return 0
    return int(max(150_000, width * height * max(fps or 30.0, 1.0) * bpp))


def _estimated_size(bitrate: int, duration: float) -> int | None:
    if bitrate <= 0 or duration <= 0:
        return None
    return int(bitrate * duration / 8)


def describe_source(path: Path, data: dict) -> dict:
    """Resumen del archivo de origen para la vista previa web."""
    width = int(data.get("width") or 0)
    height = int(data.get("height") or 0)
    duration = float(data.get("duration") or 0.0)
    size = int(data.get("size") or 0)
    fps = data.get("fps")
    return {
        "path": str(path),
        "name": path.name,
        "size": size,
        "size_label": format_size(size) if size else "",
        "duration": duration,
        "duration_label": format_duration(duration) if duration else "",
        "width": width or None,
        "height": height or None,
        "resolution": f"{width}x{height}" if width and height else "",
        "fps": round(float(fps), 3) if fps else None,
        "video_codec": data.get("video_codec") or "",
        "audio_codec": data.get("audio_codec") or "",
        "format_name": data.get("format_name") or "",
        "has_video": bool(data.get("has_video")),
        "has_audio": bool(data.get("has_audio")),
    }


def estimate_output(
    data: dict,
    *,
    action: str,
    value: str | None = None,
    start: float | None = None,
    end: float | None = None,
    suffix: str | None = None,
) -> dict:
    """Estimación aproximada del archivo resultante de una conversión.

    Devuelve tamaño, resolución, códecs y el modo de metadatos que admite el
    contenedor de salida. Los valores son heurísticos y se marcan como
    aproximados; sirven para orientar antes de convertir.
    """
    duration = float(data.get("duration") or 0.0)
    width = int(data.get("width") or 0)
    height = int(data.get("height") or 0)
    fps = float(data.get("fps") or 30.0)
    source_size = int(data.get("size") or 0)
    has_audio = bool(data.get("has_audio"))
    source_suffix = (suffix or Path(str(data.get("path") or "")).suffix or ".mp4").lower()
    container = _video_container(Path(f"x{source_suffix}"))

    result: dict = {
        "action": action,
        "container": None,
        "width": None,
        "height": None,
        "resolution": None,
        "duration": duration or None,
        "duration_label": format_duration(duration) if duration else "",
        "size": None,
        "size_label": "",
        "video": None,
        "audio": None,
        "approximate": True,
        "metadata_mode": "none",
        "note": "Estimación aproximada: el tamaño final depende del contenido.",
    }

    if action == "info":
        result["note"] = "Solo muestra la información: no se crea ningún archivo."
        return result

    if action == "resolution":
        if value not in {"1080", "720", "480", "360"}:
            raise ValueError("Resolucion no valida.")
        if width <= 0 or height <= 0:
            raise ValueError("El archivo no tiene pista de video.")
        target_width, target_height, _label = RESOLUTIONS[int(value)]
        out_width, out_height = _fit_within(width, height, target_width, target_height)
        video_bitrate = _estimated_video_bitrate(out_width, out_height, fps, _VIDEO_BPP["h264"])
        audio_bitrate = 192_000 if has_audio else 0
        result.update(
            container=container,
            width=out_width,
            height=out_height,
            resolution=f"{out_width}x{out_height}",
            video="H.264 · CRF 20",
            audio="AAC 192 kb/s" if has_audio else "Sin audio",
            size=_estimated_size(video_bitrate + audio_bitrate, duration),
        )
    elif action == "format":
        if value not in {"avi", "mkv", "webm", "gif", "mp4"}:
            raise ValueError("Formato no valido.")
        if value == "mkv":
            result.update(
                container=".mkv",
                width=width or None,
                height=height or None,
                resolution=f"{width}x{height}" if width and height else None,
                video=f"Copia directa ({data.get('video_codec') or 'video'})",
                audio="Copia directa" if has_audio else "Sin audio",
                size=source_size or None,
                note="Copia directa; si falla se recodifica y el tamaño puede aumentar.",
            )
        elif value == "avi":
            video_bitrate = _estimated_video_bitrate(width, height, fps, _VIDEO_BPP["h264"] + 0.01)
            audio_bitrate = 192_000 if has_audio else 0
            result.update(
                container=".avi",
                width=width or None,
                height=height or None,
                resolution=f"{width}x{height}" if width and height else None,
                video="H.264 · CRF 21",
                audio="MP3 192 kb/s" if has_audio else "Sin audio",
                size=_estimated_size(video_bitrate + audio_bitrate, duration),
            )
        elif value == "webm":
            video_bitrate = _estimated_video_bitrate(width, height, fps, _VIDEO_BPP["vp9"])
            audio_bitrate = 128_000 if has_audio else 0
            result.update(
                container=".webm",
                width=width or None,
                height=height or None,
                resolution=f"{width}x{height}" if width and height else None,
                video="VP9 · CRF 32",
                audio="Opus 128 kb/s" if has_audio else "Sin audio",
                size=_estimated_size(video_bitrate + audio_bitrate, duration),
            )
        elif value == "mp4":
            video_bitrate = _estimated_video_bitrate(width, height, fps, _VIDEO_BPP["h264"])
            audio_bitrate = 192_000 if has_audio else 0
            result.update(
                container=".mp4",
                width=width or None,
                height=height or None,
                resolution=f"{width}x{height}" if width and height else None,
                video="H.264 · CRF 21",
                audio="AAC 192 kb/s" if has_audio else "Sin audio",
                size=_estimated_size(video_bitrate + audio_bitrate, duration),
            )
        else:
            gif_height = _even(640 * height / width) if width and height else 360
            frame_bytes = 640 * gif_height * 0.16
            result.update(
                container=".gif",
                width=640,
                height=gif_height,
                resolution=f"640x{gif_height}",
                video="GIF · 12 fps · 640 px",
                audio="Sin audio",
                size=int(frame_bytes * 12 * duration) if duration > 0 else None,
                note="GIF pesa más que el video original; se genera a 12 fps.",
            )
    elif action == "audio":
        if value not in AUDIO_FORMATS:
            raise ValueError("Formato de audio no valido.")
        if not has_audio:
            raise ValueError("El archivo no tiene pista de audio.")
        result.update(
            container=f".{value}",
            video=None,
            audio=_AUDIO_LABELS[value],
            size=_estimated_size(_AUDIO_BITRATES[value], duration),
            note="Solo se conserva el audio; el tamaño depende de la duración.",
        )
    elif action == "compress":
        if value not in {"23", "28", "33"}:
            raise ValueError("Nivel de compresion no valido.")
        if width <= 0 or height <= 0:
            raise ValueError("El archivo no tiene pista de video.")
        factor = _COMPRESSION_FACTORS[int(value)]
        audio_bitrate = 128_000 if has_audio else 0
        source_video_bits = max(0, source_size * 8 - (audio_bitrate * duration if has_audio else 0))
        size: int | None
        if source_video_bits > 0 and duration > 0:
            size = int((source_video_bits * factor + audio_bitrate * duration) / 8)
        else:
            size = int(source_size * factor) if source_size else None
        result.update(
            container=".mp4",
            width=width,
            height=height,
            resolution=f"{width}x{height}",
            video=f"H.264 · CRF {value}",
            audio="AAC 128 kb/s" if has_audio else "Sin audio",
            size=size,
            note="Recodifica con H.264; el tamaño real puede variar bastante.",
        )
    elif action == "trim":
        if start is None or end is None:
            raise ValueError("Indica el inicio y el fin del recorte.")
        if start < 0 or end <= start:
            raise ValueError("Los tiempos deben cumplir 0 <= inicio < fin.")
        if duration and end > duration + 0.5:
            raise ValueError(f"El fin ({end:.1f}s) supera la duración ({duration:.1f}s).")
        clip = end - start
        video_bitrate = _estimated_video_bitrate(width, height, fps, _VIDEO_BPP["h264"])
        audio_bitrate = 192_000 if has_audio else 0
        result.update(
            container=container,
            width=width or None,
            height=height or None,
            resolution=f"{width}x{height}" if width and height else None,
            duration=clip,
            duration_label=format_duration(clip),
            video="H.264 · CRF 20",
            audio="AAC 192 kb/s" if has_audio else "Sin audio",
            size=_estimated_size(video_bitrate + audio_bitrate, clip),
            note="Se recodifica el fragmento; el tamaño es aproximado.",
        )
    else:
        raise ValueError("Accion no valida.")

    output_suffix = str(result["container"] or source_suffix)
    result["metadata_mode"] = metadata.metadata_mode(Path(f"archivo{output_suffix}"))
    if result["size"]:
        result["size_label"] = format_size(result["size"])
    return result


def describe(path: Path) -> dict:
    data = probe(path)
    print(f"\nArchivo: {path.name}")
    print(f"Tamaño: {format_size(data['size'])}")
    print(f"Duración: {format_duration(data['duration'])}")
    if data["has_video"]:
        fps = f" @ {data['fps']:.3g}fps" if data["fps"] else ""
        print(f"Video: {data['width']}x{data['height']}{fps} ({data['video_codec']})")
    if data["has_audio"]:
        print(f"Audio: {data['audio_codec']}")
    print(f"Contenedor: {data['format_name']}")
    return data


def change_resolution(
    src: Path,
    height: int,
    *,
    duration: float | None = None,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    if height not in RESOLUTIONS:
        raise ValueError(f"Resolución no soportada: {height}")
    width, out_height, label = RESOLUTIONS[height]

    current = probe(src)
    if (current["width"] or 0) <= width and (current["height"] or 0) <= out_height:
        print(
            f"Aviso: el archivo ya es {current['width']}x{current['height']}; "
            "no se amplía (se mantiene su resolución)."
        )

    out = _output_for(
        src,
        f"_{label}",
        _video_container(src),
        output_dir=output_dir,
        name=name,
    )
    total = duration or float(current.get("duration") or 0.0)
    _run(resolution_cmd(src, out, width, out_height), f"Convirtiendo a {label}", duration=total)
    return out


def change_format(
    src: Path,
    fmt: str,
    *,
    duration: float | None = None,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    out = _output_for(src, "", f".{fmt}", output_dir=output_dir, name=name)
    if fmt == "gif":
        with tempfile.TemporaryDirectory(prefix="vd-gif-") as tmp:
            palette = Path(tmp) / "palette.png"
            commands = gif_cmd(src, out, palette)
            _run(commands[0], "Generando paleta para GIF")
            _run(commands[1], "Convirtiendo a GIF", duration=duration)
        return out

    try:
        _run(format_cmd(src, out, fmt), f"Convirtiendo a {fmt.upper()}", duration=duration)
    except FFmpegError:
        if fmt != "mkv":
            raise
        out.unlink(missing_ok=True)
        print("La copia directa falló; recodificando (puede tardar)...")
        out = unique_path(out)
        _run(reencode_cmd(src, out, fmt), f"Recodificando a {fmt.upper()}", duration=duration)
    return out


def extract_audio(
    src: Path,
    fmt: str,
    *,
    duration: float | None = None,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    if fmt not in AUDIO_FORMATS:
        raise ValueError(f"Formato de audio no soportado: {fmt}")
    out = _output_for(src, "", f".{fmt}", output_dir=output_dir, name=name)
    _run(audio_cmd(src, out, fmt), f"Extrayendo audio a {fmt.upper()}", duration=duration)
    return out


def compress(
    src: Path,
    crf: int,
    *,
    duration: float | None = None,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    out = _output_for(src, "_comprimido", ".mp4", output_dir=output_dir, name=name)
    _run(compress_cmd(src, out, crf), f"Comprimiendo (CRF {crf})", duration=duration)
    return out


def trim(
    src: Path,
    start: float,
    end: float,
    duration: float,
    *,
    output_dir: Path | str | None = None,
    name: str | None = None,
) -> Path:
    if start < 0 or end <= start:
        raise ValueError("Los tiempos deben cumplir 0 <= inicio < fin.")
    if duration and end > duration + 0.5:
        raise ValueError(f"El fin ({end:.1f}s) supera la duración ({duration:.1f}s).")
    out = _output_for(
        src,
        "_recortado",
        _video_container(src),
        output_dir=output_dir,
        name=name,
    )
    _run(trim_cmd(src, out, start, end - start), "Recortando", duration=end - start)
    return out


def _show_menu() -> None:
    print("\n=== OPCIONES DE CONVERSIÓN ===")
    print("1 - Cambiar resolución (1080p, 720p, 480p, 360p)")
    print("2 - Cambiar formato (avi, mkv, webm, gif, mp4)")
    print("3 - Solo audio (mp3, ogg, wav, m4a)")
    print("4 - Comprimir (reducir tamaño manteniendo calidad)")
    print("5 - Recortar (cortar una sección del video)")
    print("6 - Información del archivo")


def _ask(prompt: str, default: str = "") -> str:
    try:
        value = input(prompt).strip()
    except EOFError:
        return default
    return value or default


def _clean_metadata(
    title: str | None,
    genre: str | None,
    tags: list[str] | None,
    rating: int | None,
) -> tuple[str | None, str | None, list[str], int | None]:
    """Normaliza los metadatos recibidos del CLI o de la web."""
    clean_title = " ".join((title or "").replace("\x00", " ").split())[:_MAX_TITLE_LENGTH]
    clean_genre = " ".join((genre or "").replace("\x00", " ").split())[:_MAX_GENRE_LENGTH]
    clean_tags: list[str] = []
    seen: set[str] = set()
    for value in tags or []:
        tag = " ".join(str(value).replace("\x00", " ").split())[:_MAX_TAG_LENGTH]
        key = tag.casefold()
        if not tag or key in seen:
            continue
        seen.add(key)
        clean_tags.append(tag)
        if len(clean_tags) >= _MAX_TAGS:
            break
    clean_rating = None if rating is None else max(0, min(int(rating), 99))
    return clean_title or None, clean_genre or None, clean_tags, clean_rating


def _apply_metadata(
    path: Path,
    *,
    title: str | None,
    genre: str | None,
    tags: list[str],
    rating: int | None,
) -> None:
    """Incrusta los metadatos en el archivo recién convertido."""
    if not title and not genre and not tags and rating is None:
        return
    if metadata.supports_embedding(path):
        metadata.embed_if_supported(path, title=title, genre=genre, tags=tags, rating=rating)
        return
    if metadata.metadata_mode(path) == "native":
        if not title and not genre and not tags:
            print("Aviso: la clasificación solo se incrusta en MP4/M4A/M4V.")
            return
        try:
            metadata.embed_native(path, title=title, genre=genre, tags=tags)
        except metadata.MetadataError as exc:
            print(f"Aviso: no se pudieron incrustar los metadatos: {exc}")
        else:
            print(f"Metadatos incrustados en {path.name}.")
        return
    print(
        f"Aviso: {path.suffix or 'este formato'} no admite metadatos incrustados.",
        file=sys.stderr,
    )


def convert(
    path: Path | str | None = None,
    *,
    resolution: int | None = None,
    fmt: str | None = None,
    audio: str | None = None,
    compress_crf: int | None = None,
    trim_range: tuple[float, float] | None = None,
    show_info: bool = False,
    title: str | None = None,
    genre: str | None = None,
    tags: list[str] | None = None,
    rating: int | None = None,
    output_dir: Path | str | None = None,
    output_name: str | None = None,
    interactive: bool = True,
) -> int:
    require_tools("ffmpeg", "ffprobe")

    if path is None:
        raw = _ask("Ruta del archivo: ").strip().strip('"')
        if not raw:
            print("No se indicó ningún archivo.")
            return 2
        path = Path(raw)
    path = Path(path).expanduser()
    if not path.is_file():
        print(f"Archivo no encontrado: {path}")
        return 2

    try:
        data = describe(path)
    except (FFmpegError, ToolError) as exc:
        print(f"\nNo se pudo leer el archivo:\n{exc}")
        return 1

    clean_title, clean_genre, clean_tags, clean_rating = _clean_metadata(title, genre, tags, rating)

    if any([resolution, fmt, audio, compress_crf, trim_range, show_info]):
        return _run_once(
            path,
            data,
            resolution,
            fmt,
            audio,
            compress_crf,
            trim_range,
            show_info,
            clean_title,
            clean_genre,
            clean_tags,
            clean_rating,
            output_dir,
            output_name,
        )

    if not interactive:
        return 0

    while True:
        _show_menu()
        option = _ask("\nOpción (0 para salir): ", "0")
        if option == "0":
            return 0
        try:
            if option == "1":
                _menu_resolution(path, data)
            elif option == "2":
                _menu_format(path)
            elif option == "3":
                _menu_audio(path)
            elif option == "4":
                _menu_compress(path)
            elif option == "5":
                _menu_trim(path, data)
            elif option == "6":
                describe(path)
            else:
                print("Opción inválida.")
        except ValueError as exc:
            print(f"Entrada inválida: {exc}")
        except (FFmpegError, ToolError) as exc:
            print(f"Error: {exc}")
        print()


def _run_once(
    path: Path,
    data: dict,
    resolution: int | None,
    fmt: str | None,
    audio: str | None,
    crf: int | None,
    trim_range: tuple[float, float] | None,
    show_info: bool,
    title: str | None = None,
    genre: str | None = None,
    tags: list[str] | None = None,
    rating: int | None = None,
    output_dir: Path | str | None = None,
    output_name: str | None = None,
) -> int:
    clean_tags = tags or []
    total = float(data.get("duration") or 0.0)

    def save(output: Path, action: str, value: str | None = None) -> None:
        print(f"\nArchivo guardado: {output}")
        _apply_metadata(output, title=title, genre=genre, tags=clean_tags, rating=rating)
        if output is not None:
            history.record_conversion(
                source=path,
                output=output,
                action=action,
                value=value,
                title=title,
                duration=total,
            )

    try:
        if resolution:
            output = change_resolution(
                path,
                resolution,
                duration=total,
                output_dir=output_dir,
                name=output_name,
            )
            save(output, "resolution", str(resolution))
        if fmt:
            output = change_format(
                path,
                fmt,
                duration=total,
                output_dir=output_dir,
                name=output_name,
            )
            save(output, "format", fmt)
        if audio:
            output = extract_audio(
                path,
                audio,
                duration=total,
                output_dir=output_dir,
                name=output_name,
            )
            save(output, "audio", audio)
        if crf:
            output = compress(
                path,
                crf,
                duration=total,
                output_dir=output_dir,
                name=output_name,
            )
            save(output, "compress", str(crf))
        if trim_range:
            output = trim(
                path,
                trim_range[0],
                trim_range[1],
                data["duration"],
                output_dir=output_dir,
                name=output_name,
            )
            save(output, "trim", f"{trim_range[0]:g}-{trim_range[1]:g}")
        if show_info:
            return 0
    except ValueError as exc:
        print(f"Entrada inválida: {exc}")
        return 2
    except (FFmpegError, ToolError) as exc:
        print(f"\nError: {exc}")
        return 1
    return 0


def _menu_resolution(path: Path, data: dict) -> None:
    if not data["has_video"]:
        print("El archivo no tiene pista de video.")
        return
    print(f"Resolución actual: {data['width']}x{data['height']}")
    print("\nResolución objetivo:")
    for index, key in enumerate((1080, 720, 480, 360), start=1):
        print(f"{index} - {RESOLUTIONS[key][2]}")
    choice = _ask("Seleccione: ")
    mapping = {str(i): key for i, key in enumerate((1080, 720, 480, 360), start=1)}
    if choice not in mapping:
        raise ValueError("opción fuera de rango")
    print(f"\nArchivo guardado: {change_resolution(path, mapping[choice])}")


def _menu_format(path: Path) -> None:
    print("\nFormato objetivo:")
    formats = ("avi", "mkv", "webm", "gif", "mp4")
    for index, fmt in enumerate(formats, start=1):
        print(f"{index} - {fmt.upper()}")
    choice = _ask("Seleccione: ")
    mapping = {str(i): fmt for i, fmt in enumerate(formats, start=1)}
    if choice not in mapping:
        raise ValueError("opción fuera de rango")
    print(f"\nArchivo guardado: {change_format(path, mapping[choice])}")


def _menu_audio(path: Path) -> None:
    print("\nFormato de audio:")
    formats = ("mp3", "ogg", "wav", "m4a")
    for index, fmt in enumerate(formats, start=1):
        label = "M4A (AAC)" if fmt == "m4a" else fmt.upper()
        print(f"{index} - {label}")
    choice = _ask("Seleccione: ")
    mapping = {str(i): fmt for i, fmt in enumerate(formats, start=1)}
    if choice not in mapping:
        raise ValueError("opción fuera de rango")
    print(f"\nArchivo guardado: {extract_audio(path, mapping[choice])}")


def _menu_compress(path: Path) -> None:
    print("\nNivel de compresión:")
    print("1 - Ligera (CRF 23, recomendado)")
    print("2 - Media (CRF 28)")
    print("3 - Alta (CRF 33, menor tamaño)")
    mapping = {"1": 23, "2": 28, "3": 33}
    choice = _ask("Seleccione: ")
    if choice not in mapping:
        raise ValueError("opción fuera de rango")
    print(f"\nArchivo guardado: {compress(path, mapping[choice])}")


def _menu_trim(path: Path, data: dict) -> None:
    duration = data["duration"]
    if duration <= 0:
        print("No se pudo obtener la duración del archivo.")
        return
    print(f"Duración total: {duration:.1f} segundos")
    start = _ask("Tiempo inicial en segundos (Enter para 0): ", "0")
    end = _ask(f"Tiempo final en segundos (máx {duration:.0f}): ", f"{duration:.0f}")
    print(f"\nArchivo guardado: {trim(path, float(start), float(end), duration)}")
