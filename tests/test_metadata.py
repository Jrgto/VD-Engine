"""Tests de la incrustación de etiquetas y género en MP4."""

from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from vd import metadata

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe no disponibles",
)


def _box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, box_type) + payload


def _minimal_mp4(*, trailing: bytes = b"") -> bytes:
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00")
    mvhd = _box(b"mvhd", b"\x00" * 100)
    meta = _box(b"meta", b"\x00" * 4 + _box(b"hdlr", b"\x00" * 25))
    udta = _box(b"udta", meta)
    moov = _box(b"moov", mvhd + udta)
    return ftyp + moov + trailing


def _find(data: bytes, start: int, end: int, box_type: bytes) -> tuple[int, int, int] | None:
    position = start
    while position + 8 <= end:
        size, current = struct.unpack(">I4s", data[position : position + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[position + 8 : position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if current == box_type:
            return position, size, header
        position += size
    return None


def _records(xtra: bytes) -> dict[str, list[bytes]]:
    """Decodifica los registros de una caja Xtra para comprobarlos."""
    result: dict[str, list[bytes]] = {}
    position = 0
    while position + 8 <= len(xtra):
        size = struct.unpack(">I", xtra[position : position + 4])[0]
        if size == 0:
            break
        name_length = struct.unpack(">I", xtra[position + 4 : position + 8])[0]
        name = xtra[position + 8 : position + 8 + name_length].decode()
        count = struct.unpack(">I", xtra[position + 8 + name_length : position + 12 + name_length])[
            0
        ]
        values: list[bytes] = []
        cursor = position + 12 + name_length
        for _ in range(count):
            value_size = struct.unpack(">I", xtra[cursor : cursor + 4])[0]
            values.append(xtra[cursor + 4 : cursor + 4 + value_size - 4])
            cursor += value_size
        result[name] = values
        position += size
    return result


def test_build_xtra_encodes_tags_and_rating() -> None:
    xtra = metadata.build_xtra(["meme", "tutorial"], 80)
    assert xtra[:4] == struct.pack(">I", len(xtra))
    assert xtra[4:8] == b"Xtra"

    records = _records(xtra[8:])
    assert list(records) == ["WM/SharedUserRating", "WM/Category"]
    assert records["WM/SharedUserRating"] == [b"\x00\x13" + struct.pack("<I", 80) + b"\x00" * 4]
    assert records["WM/Category"] == [
        b"\x00\x08" + "meme".encode("utf-16-le") + b"\x00\x00",
        b"\x00\x08" + "tutorial".encode("utf-16-le") + b"\x00\x00",
    ]


def test_build_xtra_clamps_rating_and_ignores_empty_tags() -> None:
    records = _records(metadata.build_xtra(["", "  "], 200)[8:])
    assert records["WM/SharedUserRating"] == [b"\x00\x13" + struct.pack("<I", 99) + b"\x00" * 4]
    assert "WM/Category" not in records
    assert metadata.build_xtra([], None) == b""


def test_supports_embedding() -> None:
    assert metadata.supports_embedding("video.mp4")
    assert metadata.supports_embedding(Path("audio.M4A"))
    assert not metadata.supports_embedding("video.mkv")
    assert not metadata.supports_embedding("audio.mp3")


def test_metadata_mode_by_container() -> None:
    assert metadata.metadata_mode("video.mp4") == "xtra"
    assert metadata.metadata_mode("audio.M4A") == "xtra"
    assert metadata.metadata_mode("video.mkv") == "native"
    assert metadata.metadata_mode("audio.mp3") == "native"
    assert metadata.metadata_mode("video.xyz") == "none"


def test_embed_native_builds_ffmpeg_command(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"x")
    calls: list[list[str]] = []
    monkeypatch.setattr(metadata, "run_ffmpeg", lambda cmd, **_kwargs: calls.append(cmd))

    metadata.embed_native(source, title="Demo", genre="Drama", tags=["meme", "tutorial"])

    command = calls[0]
    assert command[command.index("-metadata") + 1] == "title=Demo"
    assert command[command.index("-metadata", command.index("-metadata") + 1) + 1] == "genre=Drama"
    assert "comment=meme, tutorial" in command
    assert command[-1].endswith(".mkv")


def test_embed_native_noop_and_rejects_mp4(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"x")
    assert metadata.embed_native(source) == source
    assert source.read_bytes() == b"x"

    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"x")
    with pytest.raises(metadata.MetadataError, match="Xtra"):
        metadata.embed_native(mp4, title="Demo")


def test_patch_mp4_adds_xtra_and_keeps_other_boxes() -> None:
    original = _minimal_mp4()
    patched = metadata.patch_mp4(original, ["meme"], 60)

    assert len(patched) > len(original)
    moov = _find(patched, 0, len(patched), b"moov")
    assert moov is not None
    moov_position, moov_size, moov_header = moov
    assert moov_position + moov_size == len(patched)

    moov_payload = patched[moov_position + moov_header : moov_position + moov_size]
    udta = _find(moov_payload, 0, len(moov_payload), b"udta")
    assert udta is not None
    udta_position, udta_size, udta_header = udta
    udta_payload = moov_payload[udta_position + udta_header : udta_position + udta_size]

    # La caja meta original sigue ahí y Xtra se añadió al final.
    assert _find(udta_payload, 0, len(udta_payload), b"meta") is not None
    xtra = _find(udta_payload, 0, len(udta_payload), b"Xtra")
    assert xtra is not None
    xtra_position, xtra_size, xtra_header = xtra
    records = _records(udta_payload[xtra_position + xtra_header : xtra_position + xtra_size])
    assert records["WM/Category"] == [b"\x00\x08" + "meme".encode("utf-16-le") + b"\x00\x00"]


def test_patch_mp4_replaces_existing_xtra() -> None:
    once = metadata.patch_mp4(_minimal_mp4(), ["meme"], 20)
    twice = metadata.patch_mp4(once, ["tutorial"], 40)

    moov = _find(twice, 0, len(twice), b"moov")
    assert moov is not None
    moov_position, moov_size, moov_header = moov
    moov_payload = twice[moov_position + moov_header : moov_position + moov_size]
    udta = _find(moov_payload, 0, len(moov_payload), b"udta")
    assert udta is not None
    udta_position, udta_size, udta_header = udta
    udta_payload = moov_payload[udta_position + udta_header : udta_position + udta_size]

    assert (
        sum(
            1
            for position in range(len(udta_payload) - 4)
            if udta_payload[position : position + 4] == b"Xtra"
        )
        == 1
    )
    xtra = _find(udta_payload, 0, len(udta_payload), b"Xtra")
    assert xtra is not None
    xtra_position, xtra_size, xtra_header = xtra
    records = _records(udta_payload[xtra_position + xtra_header : xtra_position + xtra_size])
    assert records["WM/Category"] == [b"\x00\x08" + "tutorial".encode("utf-16-le") + b"\x00\x00"]


def test_patch_mp4_requires_moov_at_end() -> None:
    with pytest.raises(metadata.MetadataError, match="moov"):
        metadata.patch_mp4(_minimal_mp4(trailing=_box(b"free", b"")))


def test_patch_mp4_without_udta() -> None:
    ftyp = _box(b"ftyp", b"isom")
    moov = _box(b"moov", _box(b"mvhd", b"\x00" * 100))
    patched = metadata.patch_mp4(ftyp + moov, ["meme"], None)

    moov_box = _find(patched, 0, len(patched), b"moov")
    assert moov_box is not None
    position, size, header = moov_box
    payload = patched[position + header : position + size]
    assert _find(payload, 0, len(payload), b"udta") is not None


def test_embed_metadata_rejects_unsupported_and_missing(tmp_path: Path) -> None:
    missing = tmp_path / "no-existe.mp4"
    with pytest.raises(metadata.MetadataError, match="No existe"):
        metadata.embed_metadata(missing)

    source = tmp_path / "clip.mkv"
    source.write_bytes(b"x")
    with pytest.raises(metadata.MetadataError, match="MP4"):
        metadata.embed_metadata(source)


def test_embed_metadata_without_values_is_noop(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    assert metadata.embed_metadata(source) == source
    assert source.read_bytes() == b"x"


def test_iter_boxes_supports_extended_and_open_ended_sizes() -> None:
    payload = b"datos"
    extended = struct.pack(">I4sQ", 1, b"free", len(payload) + 16) + payload
    open_ended = struct.pack(">I4s", 0, b"skip") + b"resto"
    data = extended + open_ended

    boxes = list(metadata._iter_boxes(data, 0, len(data)))

    assert boxes[0] == (0, len(payload) + 16, 16, b"free")
    assert boxes[1] == (len(extended), 8 + len(b"resto"), 8, b"skip")


def test_iter_boxes_rejects_corrupt_structures() -> None:
    with pytest.raises(metadata.MetadataError, match="cabecera incompleta"):
        list(metadata._iter_boxes(struct.pack(">I4sQ", 1, b"free", 20)[:12], 0, 12))

    with pytest.raises(metadata.MetadataError, match="fuera de rango"):
        list(metadata._iter_boxes(struct.pack(">I4s", 100, b"free"), 0, 8))

    with pytest.raises(metadata.MetadataError, match="fuera de rango"):
        list(metadata._iter_boxes(struct.pack(">I4s", 2, b"free"), 0, 8))


def test_patch_mp4_requires_moov() -> None:
    with pytest.raises(metadata.MetadataError, match="caja moov"):
        metadata.patch_mp4(_box(b"ftyp", b"isom"))


def test_patch_mp4_removes_udta_when_nothing_is_kept() -> None:
    ftyp = _box(b"ftyp", b"isom")
    moov = _box(b"moov", _box(b"mvhd", b"\x00" * 20))
    once = metadata.patch_mp4(ftyp + moov, ["meme"], 20)
    twice = metadata.patch_mp4(once, [], None)

    box = _find(twice, 0, len(twice), b"moov")
    assert box is not None
    position, size, header = box
    payload = twice[position + header : position + size]
    assert _find(payload, 0, len(payload), b"udta") is None


def test_ffmpeg_command_omits_empty_metadata() -> None:
    without = metadata._ffmpeg_command(
        "ffmpeg", Path("in.mp4"), Path("out.mp4"), title=None, genre=None
    )
    with_values = metadata._ffmpeg_command(
        "ffmpeg", Path("in.mp4"), Path("out.mp4"), title="Demo", genre="Drama"
    )

    assert "-metadata" not in without
    assert with_values[with_values.index("-metadata") + 1] == "title=Demo"
    assert with_values[with_values.index("-metadata", with_values.index("-metadata") + 1) + 1] == (
        "genre=Drama"
    )


def test_ffmpeg_command_drops_data_streams() -> None:
    command = metadata._ffmpeg_command(
        "ffmpeg", Path("in.mp4"), Path("out.mp4"), title=None, genre=None
    )

    # Los HLS envueltos pueden traer timed_id3, que MP4 no admite: no se copia.
    maps = [command[index + 1] for index, part in enumerate(command) if part == "-map"]
    assert maps == ["0:v?", "0:a?", "0:s?"]
    assert "-dn" in command


def test_native_ffmpeg_command_includes_optional_fields() -> None:
    without = metadata._native_ffmpeg_command(
        "ffmpeg", Path("in.mkv"), Path("out.mkv"), title=None, genre=None, tags=None
    )
    with_values = metadata._native_ffmpeg_command(
        "ffmpeg", Path("in.mkv"), Path("out.mkv"), title="Demo", genre="Drama", tags=["meme"]
    )

    assert "-metadata" not in without
    assert "title=Demo" in with_values
    assert "genre=Drama" in with_values
    assert "comment=meme" in with_values


def test_embed_metadata_persists_rating_in_xtra(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"original")

    def fake_run(command, **_kwargs):
        Path(command[-1]).write_bytes(_minimal_mp4())

    monkeypatch.setattr(metadata, "run_ffmpeg", fake_run)

    metadata.embed_metadata(source, tags=["meme"], rating=80)

    data = source.read_bytes()
    moov = _find(data, 0, len(data), b"moov")
    assert moov is not None
    position, size, header = moov
    payload = data[position + header : position + size]
    udta = _find(payload, 0, len(payload), b"udta")
    assert udta is not None
    udta_position, udta_size, udta_header = udta
    udta_payload = payload[udta_position + udta_header : udta_position + udta_size]
    xtra = _find(udta_payload, 0, len(udta_payload), b"Xtra")
    assert xtra is not None
    xtra_position, xtra_size, xtra_header = xtra
    records = _records(udta_payload[xtra_position + xtra_header : xtra_position + xtra_size])
    assert records["WM/SharedUserRating"] == [b"\x00\x13" + struct.pack("<I", 80) + b"\x00" * 4]


def test_embed_metadata_wraps_and_preserves_errors(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"original")

    def fail(_command, **_kwargs):
        raise RuntimeError("ffmpeg roto")

    monkeypatch.setattr(metadata, "run_ffmpeg", fail)

    with pytest.raises(metadata.MetadataError, match="ffmpeg roto"):
        metadata.embed_metadata(source, title="Demo")
    assert source.read_bytes() == b"original"

    def fail_known(_command, **_kwargs):
        raise metadata.MetadataError("fallo conocido")

    monkeypatch.setattr(metadata, "run_ffmpeg", fail_known)

    with pytest.raises(metadata.MetadataError, match="fallo conocido"):
        metadata.embed_metadata(source, title="Demo")


def test_embed_native_rejects_missing_file(monkeypatch, tmp_path: Path) -> None:
    with pytest.raises(metadata.MetadataError, match="No existe"):
        metadata.embed_native(tmp_path / "nope.mkv", title="Demo")


def test_embed_native_wraps_and_preserves_errors(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"original")

    def fail(_command, **_kwargs):
        raise RuntimeError("ffmpeg roto")

    monkeypatch.setattr(metadata, "run_ffmpeg", fail)

    with pytest.raises(metadata.MetadataError, match="ffmpeg roto"):
        metadata.embed_native(source, title="Demo")
    assert source.read_bytes() == b"original"

    def fail_known(_command, **_kwargs):
        raise metadata.MetadataError("fallo conocido")

    monkeypatch.setattr(metadata, "run_ffmpeg", fail_known)

    with pytest.raises(metadata.MetadataError, match="fallo conocido"):
        metadata.embed_native(source, title="Demo")


def test_embed_if_supported_reports_result(monkeypatch, tmp_path: Path, capsys) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"x")

    assert metadata.embed_if_supported(source) is False
    assert "no admite incrustar metadatos" in capsys.readouterr().err

    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"x")
    monkeypatch.setattr(metadata, "embed_metadata", lambda *args, **kwargs: mp4)

    assert metadata.embed_if_supported(mp4, title="Demo") is True
    assert "Metadatos incrustados en clip.mp4" in capsys.readouterr().out

    def fail(*_args, **_kwargs):
        raise metadata.MetadataError("roto")

    monkeypatch.setattr(metadata, "embed_metadata", fail)

    assert metadata.embed_if_supported(mp4, title="Demo") is False
    assert "no se pudieron incrustar" in capsys.readouterr().err


def _make_clip(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=32x32:rate=10:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


@requires_ffmpeg
def test_embed_metadata_writes_native_and_xtra(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    _make_clip(source)
    original_size = source.stat().st_size

    metadata.embed_metadata(
        source,
        title="Título de prueba",
        genre="Comedia",
        tags=["meme", "tutorial"],
        rating=80,
    )

    data = source.read_bytes()
    moov = _find(data, 0, len(data), b"moov")
    assert moov is not None
    position, size, header = moov
    assert position + size == len(data)
    payload = data[position + header : position + size]
    udta = _find(payload, 0, len(payload), b"udta")
    assert udta is not None
    udta_position, udta_size, udta_header = udta
    udta_payload = payload[udta_position + udta_header : udta_position + udta_size]
    xtra = _find(udta_payload, 0, len(udta_payload), b"Xtra")
    assert xtra is not None
    xtra_position, xtra_size, xtra_header = xtra
    records = _records(udta_payload[xtra_position + xtra_header : xtra_position + xtra_size])
    assert len(records["WM/Category"]) == 2

    # El archivo sigue siendo reproducible y no se recodificó.
    assert source.stat().st_size > 0
    assert source.stat().st_size >= original_size // 2
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:format_tags=title,genre",
            "-of",
            "default=noprint_wrappers=1",
            str(source),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert "duration=" in probe.stdout
    assert "Título de prueba" in probe.stdout
    assert "Comedia" in probe.stdout
