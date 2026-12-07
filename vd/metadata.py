"""Incrustar género y etiquetas en archivos multimedia.

Windows muestra «Etiquetas» y «Clasificación» leyendo el bloque ``udta/Xtra``
del MP4 (claves ``WM/Category`` y ``WM/SharedUserRating``). ``ffmpeg`` no escribe
ese bloque: con ``-movflags use_metadata_tags`` lo manda a ``mdta``, que Explorer
ignora.

Para MP4/M4A/M4V este módulo remuxa primero con ``ffmpeg -c copy`` (sin
recodificar) para dejar ``moov`` al final y escribe el género en los átomos
nativos; después parchea el bloque ``Xtra`` en una copia temporal y sustituye el
archivo de forma atómica. Para el resto de contenedores compatibles se escribe
título, género y etiquetas (en ``comment``) con ffmpeg. Si algo falla, el archivo
original no se toca.
"""

from __future__ import annotations

import contextlib
import os
import struct
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

from .util import run_ffmpeg

# Windows solo lee estos campos en MP4/M4A/M4V; el resto de formatos usan los
# metadatos nativos de ffmpeg (título, género y etiquetas en comment).
SUPPORTED_SUFFIXES = {".mp4", ".m4a", ".m4v"}
NATIVE_SUFFIXES = SUPPORTED_SUFFIXES | {
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".mp3",
    ".ogg",
    ".wav",
}

# Cajas que contienen otras cajas (para recorrer el árbol MP4).
_CONTAINERS = {
    b"moov",
    b"trak",
    b"mdia",
    b"minf",
    b"stbl",
    b"udta",
    b"meta",
    b"ilst",
    b"edts",
    b"dinf",
}

_STRING_TYPE = b"\x00\x08"  # valor de cadena UTF-16LE en Xtra
_UINT32_TYPE = b"\x00\x13"  # valor entero de 32 bits en Xtra


class MetadataError(RuntimeError):
    """No se pudieron incrustar los metadatos en el archivo."""


def supports_embedding(path: Path | str) -> bool:
    """Indica si la extensión admite la incrustación soportada por Windows."""
    return Path(path).suffix.lower() in SUPPORTED_SUFFIXES


def metadata_mode(path: Path | str) -> str:
    """Modo de metadatos según el contenedor: ``xtra``, ``native`` o ``none``."""
    suffix = Path(path).suffix.lower()
    if suffix in SUPPORTED_SUFFIXES:
        return "xtra"
    if suffix in NATIVE_SUFFIXES:
        return "native"
    return "none"


def _iter_boxes(data: bytes, start: int, end: int) -> Iterator[tuple[int, int, int, bytes]]:
    """Recorre las cajas de un rango: (posición, tamaño, cabecera, tipo)."""
    position = start
    while position + 8 <= end:
        size, box_type = struct.unpack(">I4s", data[position : position + 8])
        header = 8
        if size == 1:
            if position + 16 > end:
                raise MetadataError("Estructura MP4 no válida: cabecera incompleta.")
            size = struct.unpack(">Q", data[position + 8 : position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            raise MetadataError("Estructura MP4 no válida: caja fuera de rango.")
        yield position, size, header, box_type
        position += size


def _find_box(data: bytes, start: int, end: int, box_type: bytes) -> tuple[int, int, int] | None:
    for position, size, header, current in _iter_boxes(data, start, end):
        if current == box_type:
            return position, size, header
    return None


def _make_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, box_type) + payload


def _string_value(text: str) -> bytes:
    return _STRING_TYPE + text.encode("utf-16-le") + b"\x00\x00"


def _uint32_value(value: int) -> bytes:
    return _UINT32_TYPE + struct.pack("<I", value) + b"\x00" * 4


def _xtra_record(name: str, values: Sequence[bytes]) -> bytes:
    """Un registro de Xtra: longitud + nombre + número de valores + valores."""
    encoded = name.encode("utf-8")
    body = struct.pack(">I", len(encoded)) + encoded + struct.pack(">I", len(values))
    for value in values:
        body += struct.pack(">I", len(value) + 4) + value
    return struct.pack(">I", len(body) + 4) + body


def build_xtra(tags: Sequence[str] | None = None, rating: int | None = None) -> bytes:
    """Construye la caja ``Xtra`` con etiquetas y clasificación opcional.

    ``rating`` usa la escala de Windows: 0-99, donde cada estrella son 20 puntos.
    Devuelve ``b""`` si no hay nada que escribir.
    """
    records: list[bytes] = []
    if rating is not None:
        clamped = max(0, min(int(rating), 99))
        records.append(_xtra_record("WM/SharedUserRating", [_uint32_value(clamped)]))
    clean = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
    if clean:
        records.append(_xtra_record("WM/Category", [_string_value(tag) for tag in clean]))
    if not records:
        return b""
    return _make_box(b"Xtra", b"".join(records))


def patch_mp4(data: bytes, tags: Sequence[str] | None = None, rating: int | None = None) -> bytes:
    """Devuelve el MP4 con su bloque ``Xtra`` reemplazado.

    Requiere que ``moov`` esté al final del archivo (lo que deja ``ffmpeg`` al
    remuxar sin ``faststart``); así no hay que reescribir ``stco``.
    """
    moov = _find_box(data, 0, len(data), b"moov")
    if moov is None:
        raise MetadataError("El archivo no tiene caja moov.")
    moov_position, moov_size, moov_header = moov
    if moov_position + moov_size != len(data):
        raise MetadataError("La caja moov no está al final; hace falta remuxar antes.")

    moov_payload = data[moov_position + moov_header : moov_position + moov_size]
    xtra = build_xtra(tags, rating)
    udta = _find_box(moov_payload, 0, len(moov_payload), b"udta")

    if udta is None:
        new_moov_payload = moov_payload + (_make_box(b"udta", xtra) if xtra else b"")
    else:
        udta_position, udta_size, udta_header = udta
        udta_payload = moov_payload[udta_position + udta_header : udta_position + udta_size]
        kept = b"".join(
            moov_payload[
                udta_position + udta_header + position : udta_position
                + udta_header
                + position
                + size
            ]
            for position, size, _header, box_type in _iter_boxes(udta_payload, 0, len(udta_payload))
            if box_type != b"Xtra"
        )
        udta_content = kept + xtra
        if udta_content:
            new_udta = _make_box(b"udta", udta_content)
            new_moov_payload = (
                moov_payload[:udta_position] + new_udta + moov_payload[udta_position + udta_size :]
            )
        else:
            new_moov_payload = (
                moov_payload[:udta_position] + moov_payload[udta_position + udta_size :]
            )

    new_moov = _make_box(b"moov", new_moov_payload)
    return data[:moov_position] + new_moov + data[moov_position + moov_size :]


def _ffmpeg_command(
    ffmpeg: str,
    source: Path,
    target: Path,
    *,
    title: str | None,
    genre: str | None,
) -> list[str]:
    # Algunos HLS envueltos traen un flujo de datos ``timed_id3`` que el
    # contenedor MP4 no admite. Se copian solo vídeo, audio y subtítulos para
    # que ``-c copy`` no intente escribir esos flujos y rompa el remux.
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v?",
        "-map",
        "0:a?",
        "-map",
        "0:s?",
        "-dn",
        "-c",
        "copy",
        "-map_metadata",
        "0",
    ]
    if title:
        command += ["-metadata", f"title={title}"]
    if genre:
        command += ["-metadata", f"genre={genre}"]
    command.append(str(target))
    return command


def embed_metadata(
    path: Path | str,
    *,
    title: str | None = None,
    genre: str | None = None,
    tags: Sequence[str] | None = None,
    rating: int | None = None,
    ffmpeg: str = "ffmpeg",
    timeout: float | None = None,
) -> Path:
    """Escribe título, género, etiquetas y clasificación dentro del MP4.

    Remuxa a un temporal, parchea el bloque ``Xtra`` y sustituye el original de
    forma atómica. Lanza ``MetadataError`` si el archivo no es compatible o si
    algo falla; en ese caso el original queda intacto.
    """
    target = Path(path).expanduser()
    if not target.is_file():
        raise MetadataError(f"No existe el archivo: {target}")
    if not supports_embedding(target):
        raise MetadataError("Solo se pueden incrustar metadatos en MP4, M4A o M4V.")

    clean_tags = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
    clean_genre = (genre or "").strip() or None
    clean_title = (title or "").strip() or None
    if not clean_tags and clean_genre is None and rating is None and clean_title is None:
        return target

    handle, temp_name = tempfile.mkstemp(
        prefix=f".{target.stem}.vdmeta.", suffix=target.suffix, dir=str(target.parent)
    )
    os.close(handle)
    temp = Path(temp_name)
    try:
        run_ffmpeg(
            _ffmpeg_command(ffmpeg, target, temp, title=clean_title, genre=clean_genre),
            timeout=timeout,
        )
        patched = patch_mp4(temp.read_bytes(), clean_tags, rating)
        temp.write_bytes(patched)
        os.replace(temp, target)
    except Exception as exc:
        if isinstance(exc, MetadataError):
            raise
        raise MetadataError(f"No se pudieron incrustar los metadatos: {exc}") from exc
    finally:
        if temp.exists():
            with contextlib.suppress(OSError):
                temp.unlink()
    return target


def _native_ffmpeg_command(
    ffmpeg: str,
    source: Path,
    target: Path,
    *,
    title: str | None,
    genre: str | None,
    tags: Sequence[str] | None,
) -> list[str]:
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0",
        "-c",
        "copy",
        "-map_metadata",
        "0",
    ]
    if title:
        command += ["-metadata", f"title={title}"]
    if genre:
        command += ["-metadata", f"genre={genre}"]
    clean_tags = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
    if clean_tags:
        command += ["-metadata", f"comment={', '.join(clean_tags)}"]
    command.append(str(target))
    return command


def embed_native(
    path: Path | str,
    *,
    title: str | None = None,
    genre: str | None = None,
    tags: Sequence[str] | None = None,
    ffmpeg: str = "ffmpeg",
    timeout: float | None = None,
) -> Path:
    """Escribe título, género y etiquetas con los metadatos del contenedor.

    Se usa en formatos sin soporte ``Xtra`` (MKV, WebM, MP3...). Las etiquetas
    se guardan juntas en ``comment`` porque no todos los contenedores admiten
    valores múltiples. El archivo se reemplaza de forma atómica.
    """
    target = Path(path).expanduser()
    if not target.is_file():
        raise MetadataError(f"No existe el archivo: {target}")
    if metadata_mode(target) != "native":
        raise MetadataError("Este formato usa la incrustación Xtra o no admite metadatos.")

    clean_tags = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
    clean_genre = (genre or "").strip() or None
    clean_title = (title or "").strip() or None
    if not clean_tags and clean_genre is None and clean_title is None:
        return target

    handle, temp_name = tempfile.mkstemp(
        prefix=f".{target.stem}.vdmeta.", suffix=target.suffix, dir=str(target.parent)
    )
    os.close(handle)
    temp = Path(temp_name)
    try:
        run_ffmpeg(
            _native_ffmpeg_command(
                ffmpeg,
                target,
                temp,
                title=clean_title,
                genre=clean_genre,
                tags=clean_tags,
            ),
            timeout=timeout,
        )
        os.replace(temp, target)
    except Exception as exc:
        if isinstance(exc, MetadataError):
            raise
        raise MetadataError(f"No se pudieron incrustar los metadatos: {exc}") from exc
    finally:
        if temp.exists():
            with contextlib.suppress(OSError):
                temp.unlink()
    return target


def embed_if_supported(
    path: Path | str,
    *,
    title: str | None = None,
    genre: str | None = None,
    tags: Sequence[str] | None = None,
    rating: int | None = None,
    ffmpeg: str = "ffmpeg",
    timeout: float | None = None,
) -> bool:
    """Intenta incrustar sin romper la descarga; avisa por stderr si falla.

    Los formatos no soportados (MKV, MP3...) se dejan intactos: las etiquetas
    siguen guardadas en el historial.
    """
    target = Path(path)
    if not supports_embedding(target):
        print(
            f"Aviso: {target.suffix or 'este formato'} no admite incrustar metadatos; "
            "las etiquetas quedan solo en el historial.",
            file=sys.stderr,
        )
        return False
    try:
        embed_metadata(
            target,
            title=title,
            genre=genre,
            tags=tags,
            rating=rating,
            ffmpeg=ffmpeg,
            timeout=timeout,
        )
    except MetadataError as exc:
        print(f"Aviso: no se pudieron incrustar los metadatos: {exc}", file=sys.stderr)
        return False
    print(f"Metadatos incrustados en {target.name}.")
    return True
