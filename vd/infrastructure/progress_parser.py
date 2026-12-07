"""Adaptador que interpreta el progreso emitido por yt-dlp y ffmpeg.

Tanto las descargas como las conversiones se ejecutan en un subproceso cuyos
logs llegan línea a línea. Este módulo concentra las expresiones regulares que
traducen esas líneas a un porcentaje, de forma que ``JobManager`` no tenga que
conocer los formatos de cada herramienta.
"""

from __future__ import annotations

import re

_NUMBER = r"(\d{1,3}(?:[.,]\d+)?)"
_PERCENT_RE = re.compile(rf"(?<![\d.,]){_NUMBER}\s*%")
_YTDLP_PERCENT_RE = re.compile(rf"^\[download\]\s+{_NUMBER}\s*%", re.IGNORECASE)
_FFMPEG_PERCENT_RE = re.compile(rf"\bProgreso:\s*{_NUMBER}\s*%", re.IGNORECASE)
_FFMPEG_OUT_TIME_RE = re.compile(r"^(out_time_us|out_time_ms|out_time)\s*=\s*(.*)$", re.IGNORECASE)
_FFMPEG_STATS_TIME_RE = re.compile(r"(?:^|\s)time=(\d+:\d{2}:\d{2}(?:\.\d+)?)")
_FFMPEG_END_RE = re.compile(r"^progress\s*=\s*end$", re.IGNORECASE)


def _clamp(value: float) -> float:
    """Limita un porcentaje al rango que entiende la interfaz."""
    return max(0.0, min(100.0, value))


def _number(value: str) -> float | None:
    """Convierte un porcentaje con punto o coma decimal."""
    try:
        return float(value.replace(",", "."))
    except (TypeError, ValueError):
        return None


def _clock_seconds(value: str) -> float | None:
    """Convierte ``HH:MM:SS.mmm`` o microsegundos en segundos."""
    text = value.strip()
    if not text or text.upper() == "N/A":
        return None
    if ":" in text:
        try:
            hours, minutes, seconds = text.split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        except (TypeError, ValueError):
            return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


class ProgressParser:
    """Traduce líneas de log de yt-dlp/ffmpeg a un porcentaje de 0 a 100.

    ``duration`` es opcional y solo se usa con la salida de ``ffmpeg
    -progress``, que informa tiempos en lugar de porcentajes. Sin duración, esas
    líneas se ignoran y se aprovecha ``progress=end`` para cerrar al 100 %.
    """

    def __init__(self, duration: float | None = None) -> None:
        self.duration = duration

    def _from_seconds(self, seconds: float | None) -> float | None:
        if seconds is None or self.duration is None or self.duration <= 0:
            return None
        return _clamp(seconds / self.duration * 100)

    def parse_line(self, line: str) -> float | None:
        """Devuelve el progreso de la línea o ``None`` si no lo contiene."""
        text = line.strip()
        if not text:
            return None

        match = _YTDLP_PERCENT_RE.match(text)
        if match:
            value = _number(match.group(1))
            return None if value is None else _clamp(value)

        match = _FFMPEG_PERCENT_RE.search(text)
        if match:
            value = _number(match.group(1))
            return None if value is None else _clamp(value)

        if _FFMPEG_END_RE.match(text):
            return 100.0

        match = _FFMPEG_OUT_TIME_RE.match(text)
        if match:
            seconds = _clock_seconds(match.group(2))
            if seconds is not None and match.group(1).lower() != "out_time":
                seconds /= 1_000_000
            return self._from_seconds(seconds)

        match = _FFMPEG_STATS_TIME_RE.search(text)
        if match:
            return self._from_seconds(_clock_seconds(match.group(1)))

        # Las herramientas también emiten mensajes como "Descargando 42.5 %".
        # Se deja como último recurso para no perder el progreso de formatos
        # desconocidos, pero después de haber probado los patrones específicos.
        match = _PERCENT_RE.search(text)
        if match:
            value = _number(match.group(1))
            return None if value is None else _clamp(value)

        return None
