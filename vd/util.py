"""Utilidades compartidas: nombres seguros, ejecucion de ffmpeg y errores."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

# Caracteres prohibidos en Windows (y problemáticos en general).
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class ToolError(RuntimeError):
    """Falta un ejecutable externo necesario."""


class FFmpegError(RuntimeError):
    """ffmpeg/ffprobe terminó con error."""


def missing_tools(*tools: str) -> list[str]:
    return [t for t in tools if shutil.which(t) is None]


def require_tools(*tools: str) -> None:
    missing = missing_tools(*tools)
    if missing:
        raise ToolError(
            "No se encontraron en PATH: "
            + ", ".join(missing)
            + "\nInstala ffmpeg (https://ffmpeg.org/) y anadelo al PATH, o usa 'python -m vd check'."
        )


def sanitize_filename(name: str, max_length: int = 120, fallback: str = "video") -> str:
    """Devuelve un nombre de archivo válido en Windows, Linux y macOS."""
    name = _ILLEGAL.sub("_", (name or "").replace("\n", " ").replace("\r", " "))
    name = re.sub(r"\s+", " ", name).strip(" .")

    # En Windows los nombres reservados no valen ni con extensión.
    stem = name.split(".")[0].upper()
    if stem in _RESERVED:
        name = f"_{name}"

    if len(name) > max_length:
        cut = name[:max_length].rstrip(" .")
        # Cortar en palabra completa si no se pierde demasiado texto.
        space = cut.rfind(" ")
        if space >= max_length * 0.6:
            cut = cut[:space]
        name = cut.rstrip(" .")

    return name or fallback


# Windows admite 260 caracteres de ruta, pero se deja margen para los sufijos
# que añade yt-dlp (`.fhls-audio-128000-Audio.mp4.part-Frag1904`, `.temp`, etc.).
MAX_SAFE_PATH = 230
_FILENAME_SUFFIX_RESERVE = 56
_YTDLP_SUFFIX_RESERVE = 20


def _path_prefix_length(directory: Path | str) -> int:
    """Longitud de la carpeta más el separador final."""
    return len(str(Path(directory).expanduser().resolve())) + 1


def max_filename_length(
    directory: Path | str,
    *,
    max_length: int = 150,
    path_limit: int = MAX_SAFE_PATH,
    suffix_reserve: int = _FILENAME_SUFFIX_RESERVE,
) -> int:
    """Longitud máxima del tallo para que la ruta final no sea demasiado larga.

    Descuenta la carpeta de descargas y un margen para los sufijos de yt-dlp.
    Nunca baja de 24 caracteres para que el nombre siga siendo legible.
    """
    available = path_limit - _path_prefix_length(directory) - suffix_reserve
    return max(24, min(max_length, available))


def ytdlp_trim_length(
    directory: Path | str,
    *,
    max_length: int = 160,
    path_limit: int = MAX_SAFE_PATH,
    suffix_reserve: int = _YTDLP_SUFFIX_RESERVE,
) -> int:
    """Valor de `trim_file_name` ajustado a la carpeta de descargas."""
    available = path_limit - _path_prefix_length(directory) - suffix_reserve
    return max(40, min(max_length, available))


def unique_path(path: Path) -> Path:
    """Evita sobrescribir: añade ' (1)', ' (2)'... antes de la extensión."""
    path = Path(path)
    if not path.exists():
        return path
    for i in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"No se pudo encontrar un nombre libre para {path}")


def format_size(num_bytes: float | None) -> str:
    if not num_bytes:
        return "?"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return "?"


def format_duration(seconds: float | None) -> str:
    if not seconds:
        return "desconocida"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _tail(text: str | None, lines: int = 12) -> str:
    if not text:
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])


def run(
    cmd: Sequence[str], *, timeout: float | None = None, check: bool = True
) -> subprocess.CompletedProcess:
    """Ejecuta un comando capturando la salida y con errores legibles."""
    try:
        result = subprocess.run(  # nosec B603 - lista de argumentos, sin shell
            list(cmd),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ToolError(f"No se encontró el ejecutable '{cmd[0]}' en PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"'{cmd[0]}' excedió el tiempo límite ({timeout}s).") from exc

    if check and result.returncode != 0:
        raise FFmpegError(f"'{cmd[0]}' falló (código {result.returncode}).\n{_tail(result.stderr)}")
    return result


_PROGRESS_KEYS = (
    "frame=",
    "fps=",
    "stream_0_0_q=",
    "bitrate=",
    "total_size=",
    "out_time_us=",
    "out_time_ms=",
    "out_time=",
    "dup_frames=",
    "drop_frames=",
    "speed=",
    "progress=",
)


def _progress_seconds(line: str) -> float | None:
    """Convierte una línea de ``ffmpeg -progress`` en segundos."""
    key, separator, value = line.partition("=")
    if not separator:
        return None
    try:
        if key in {"out_time_us", "out_time_ms"}:
            return float(value) / 1_000_000
        if key == "out_time":
            hours, minutes, seconds = value.split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return None
    return None


def _run_ffmpeg_with_progress(
    cmd: Sequence[str],
    *,
    duration: float,
    on_progress: Callable[[float], None],
    timeout: float | None,
) -> None:
    """Ejecuta ffmpeg leyendo ``-progress pipe:1`` y avisando del avance."""
    try:
        process = subprocess.Popen(  # nosec B603 - lista de argumentos, sin shell
            list(cmd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except FileNotFoundError as exc:
        raise ToolError(f"No se encontró el ejecutable '{cmd[0]}' en PATH.") from exc

    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        with contextlib.suppress(OSError):
            process.kill()

    timer: threading.Timer | None = None
    if timeout is not None:
        timer = threading.Timer(timeout, _kill)
        timer.daemon = True
        timer.start()

    lines: deque[str] = deque(maxlen=12)
    current = 0.0
    stdout = process.stdout
    if stdout is None:  # pragma: no cover - Popen con PIPE siempre lo define
        raise FFmpegError(f"'{cmd[0]}' no dejó una salida legible.")
    try:
        for raw in stdout:
            line = raw.strip()
            if not line:
                continue
            if line.startswith(("out_time_us=", "out_time_ms=", "out_time=")):
                seconds = _progress_seconds(line)
                if seconds is not None:
                    current = seconds
                continue
            if line.startswith("progress="):
                percent = 100.0 if line == "progress=end" else current / duration * 100
                on_progress(max(0.0, min(100.0, percent)))
                continue
            if line.startswith(_PROGRESS_KEYS):
                continue
            lines.append(line)
        code = process.wait()
    except BaseException:
        with contextlib.suppress(OSError):
            process.kill()
        with contextlib.suppress(OSError):
            process.wait()
        raise
    finally:
        if timer is not None:
            timer.cancel()

    if timed_out.is_set():
        raise FFmpegError(f"'{cmd[0]}' excedió el tiempo límite ({timeout}s).")
    if code != 0:
        raise FFmpegError(f"'{cmd[0]}' falló (código {code}).\n{_tail(chr(10).join(lines))}")


def run_ffmpeg(
    cmd: Sequence[str],
    *,
    timeout: float | None = None,
    duration: float | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> None:
    """Ejecuta ffmpeg, opcionalmente informando del porcentaje completado."""
    if duration is not None and duration > 0 and on_progress is not None:
        _run_ffmpeg_with_progress(cmd, duration=duration, on_progress=on_progress, timeout=timeout)
        return
    run(cmd, timeout=timeout)


def probe(path: Path | str) -> dict:
    """Devuelve metadatos del archivo vía ffprobe."""
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise FFmpegError("ffprobe devolvió una salida ilegible.") from exc

    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})

    duration = 0.0
    for source in (fmt.get("duration"), (video or {}).get("duration")):
        if source is None:
            continue
        try:
            duration = float(source)
            break
        except (TypeError, ValueError):
            continue

    fps = None
    if video and video.get("r_frame_rate"):
        try:
            num, _, den = video["r_frame_rate"].partition("/")
            fps = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            fps = None

    return {
        "path": str(path),
        "duration": duration,
        "size": int(fmt.get("size") or 0),
        "width": (video or {}).get("width"),
        "height": (video or {}).get("height"),
        "fps": fps,
        "video_codec": (video or {}).get("codec_name"),
        "audio_codec": (audio or {}).get("codec_name"),
        "has_audio": audio is not None,
        "has_video": video is not None,
        "format_name": fmt.get("format_name"),
    }


# Solo existe en Windows; en el resto de sistemas no hace falta ocultar consola.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def subprocess_env() -> dict[str, str]:
    """Fuerza UTF-8 y salida sin búfer para que los logs lleguen en vivo."""
    return {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
    }


def terminate_tree(process: subprocess.Popen[bytes]) -> None:
    """Termina el proceso y sus descendientes (por ejemplo, ``ffmpeg``)."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(  # nosec B603 B607 - PID propio, sin shell
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            process.terminate()
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except OSError:
        process.terminate()


def canonical_path(value: str) -> str:
    """Ruta absoluta y comparable, sin depender de mayúsculas o relativos."""
    path = Path(value).expanduser()
    try:
        path = path.resolve(strict=False)
    except OSError:
        path = path.absolute()
    return os.path.normcase(str(path))


_PYTHON_EXECUTABLE_RE = re.compile(
    r"^python(?:w)?(?:\d+(?:\.\d+)*)?(?:\.exe)?$",
    re.IGNORECASE,
)


def _executable_name(value: str) -> str:
    """Nombre base de una ruta Windows o POSIX, sin depender del sistema actual.

    ``PureWindowsPath`` y ``PurePosixPath`` interpretan la cadena con las reglas
    de su plataforma, así que una ruta ``C:\\Python\\python.exe`` funciona igual
    en Linux que en Windows. Se elige el nombre más corto de ambos para cubrir
    también entradas con separadores mezclados.
    """
    text = str(value)
    names = (PureWindowsPath(text).name, PurePosixPath(text).name)
    return min((name for name in names if name), key=len, default=text)


def is_python_executable(value: str) -> bool:
    """True si el valor parece el intérprete de Python actual o histórico."""
    return bool(_PYTHON_EXECUTABLE_RE.match(_executable_name(value)))


def strip_python_executable(command: Sequence[str]) -> list[str]:
    """Devuelve los argumentos guardados sin el intérprete inicial.

    Los comandos antiguos persistían ``[sys.executable, "-m", "vd", ...]``.
    La cola y las programaciones guardan solo los argumentos y reconstruyen el
    ejecutable al lanzar el proceso, así que esta función también sirve para
    migrar las filas existentes en SQLite.
    """
    parts = [str(part) for part in command]
    if parts and is_python_executable(parts[0]):
        return parts[1:]
    return parts


def job_key(command: list[str]) -> tuple[str, ...]:
    """Clave comparable de un comando, sin depender del ejecutable de Python.

    Acepta tanto los argumentos actuales (``["-m", "vd", ...]``) como los
    comandos históricos con el intérprete delante. Además se ordenan las
    etiquetas y se canonizan las rutas para que el mismo trabajo escrito de
    otra forma siga considerándose duplicado.
    """
    parts = [str(part) for part in command]
    if len(parts) >= 3 and is_python_executable(parts[0]) and parts[1:3] == ["-m", "vd"]:
        parts = parts[1:]
    if len(parts) < 2 or parts[:2] != ["-m", "vd"]:
        return tuple(parts)

    args = parts[2:]
    if not args:
        return ("vd",)

    subcommand = args[0]
    key: list[str] = ["vd", subcommand]
    tags: list[str] = []
    index = 1
    while index < len(args):
        argument = args[index]
        value = args[index + 1] if index + 1 < len(args) else None
        if argument == "--tag" and value is not None:
            tags.append(" ".join(value.split()).casefold())
            index += 2
            continue
        if subcommand == "convert" and index == 1:
            key.append(canonical_path(argument))
            index += 1
            continue
        if argument == "--output" and value is not None:
            key.extend([argument, canonical_path(value)])
            index += 2
            continue
        key.append(argument)
        index += 1

    key.extend(item for tag in sorted(set(tags)) for item in ("--tag", tag))
    return tuple(key)


def parse_scheduled_at(value: str | None) -> float | None:
    """Convierte una fecha/hora local del formulario en marca de tiempo Unix."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("La fecha de programación no es válida.") from exc
    if moment.tzinfo is None:
        moment = moment.astimezone()
    timestamp = moment.timestamp()
    if timestamp > time.time() + 366 * 24 * 3600:
        raise ValueError("La programación no puede superar un año.")
    return timestamp


def disk_free(path: Path | str) -> int | None:
    """Espacio libre en el disco que contiene la ruta, o None si no se sabe."""
    target = Path(path).expanduser()
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        return int(shutil.disk_usage(str(target)).free)
    except OSError:
        return None


def free_port() -> int:
    """Devuelve un puerto libre en loopback."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
