import shutil
from pathlib import Path

import pytest

from vd import converter, history
from vd.util import FFmpegError, ToolError, probe

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe no disponibles",
)


def test_scale_filter_avoids_upscaling_and_distortion():
    expression = converter.scale_filter(1280, 720)
    assert "min(iw\\,1280)" in expression
    assert "min(ih\\,720)" in expression
    assert "force_original_aspect_ratio=decrease" in expression
    assert "force_divisible_by=2" in expression


def test_resolution_command_encodes_and_maps():
    cmd = converter.resolution_cmd(Path("in.mkv"), Path("out.mp4"), 1280, 720)
    assert "-vf" in cmd
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert "0:a:0?" in cmd
    assert cmd[-1] == "out.mp4"


def test_format_commands():
    mkv = converter.format_cmd(Path("in.mp4"), Path("out.mkv"), "mkv")
    assert "copy" in mkv

    avi = converter.format_cmd(Path("in.mp4"), Path("out.avi"), "avi")
    assert "libx264" in avi and "libmp3lame" in avi

    webm = converter.format_cmd(Path("in.mp4"), Path("out.webm"), "webm")
    assert "libvpx-vp9" in webm and "libopus" in webm

    mp4 = converter.format_cmd(Path("in.mkv"), Path("out.mp4"), "mp4")
    assert mp4[mp4.index("-c:v") + 1] == "libx264"
    assert mp4[mp4.index("-c:a") + 1] == "aac"
    assert "+faststart" in mp4

    with pytest.raises(ValueError):
        converter.format_cmd(Path("in.mp4"), Path("out.ts"), "ts")


def test_gif_commands_use_palette():
    palette = Path("paleta.png")
    first, second = converter.gif_cmd(Path("in.mp4"), Path("out.gif"), palette)
    assert "palettegen" in first[first.index("-vf") + 1]
    assert "paletteuse" in second[second.index("-lavfi") + 1]
    assert str(palette) in first


def test_audio_command_optional_bitrate():
    wav = converter.audio_cmd(Path("in.mp4"), Path("out.wav"), "wav")
    assert "pcm_s16le" in wav and "-b:a" not in wav

    mp3 = converter.audio_cmd(Path("in.mp4"), Path("out.mp3"), "mp3")
    assert mp3[mp3.index("-b:a") + 1] == "192k"


def test_trim_places_ss_before_input():
    cmd = converter.trim_cmd(Path("in.mp4"), Path("out.mp4"), 12.5, 10.0)
    assert cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "10.000"
    assert "libx264" in cmd
    assert "copy" not in cmd

    fast = converter.trim_cmd(Path("in.mp4"), Path("out.mp4"), 0, 5, copy=True)
    assert "copy" in fast


def test_compress_uses_faststart():
    cmd = converter.compress_cmd(Path("in.webm"), Path("out.mp4"), 28)
    assert "+faststart" in cmd
    assert cmd[cmd.index("-crf") + 1] == "28"


def test_video_container():
    assert converter._video_container(Path("a.webm")) == ".mp4"
    assert converter._video_container(Path("a.avi")) == ".mp4"
    assert converter._video_container(Path("a.mkv")) == ".mkv"
    assert converter._video_container(Path("a.MP4")) == ".mp4"


PREVIEW_INFO = {
    "path": "clip.mp4",
    "duration": 60.0,
    "size": 12_000_000,
    "width": 1920,
    "height": 1080,
    "fps": 30.0,
    "video_codec": "h264",
    "audio_codec": "aac",
    "has_video": True,
    "has_audio": True,
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
}


def test_describe_source_summarizes_media():
    data = converter.describe_source(Path("clip.mp4"), PREVIEW_INFO)

    assert data["name"] == "clip.mp4"
    assert data["size_label"] == "11.4 MB"
    assert data["duration_label"] == "1m 00s"
    assert data["resolution"] == "1920x1080"
    assert data["fps"] == 30.0


def test_estimate_output_resolution_and_metadata_mode():
    estimate = converter.estimate_output(
        PREVIEW_INFO, action="resolution", value="720", suffix=".mp4"
    )

    assert estimate["resolution"] == "1280x720"
    assert estimate["video"] == "H.264 · CRF 20"
    assert estimate["audio"] == "AAC 192 kb/s"
    assert estimate["size"] and estimate["size_label"]
    assert estimate["metadata_mode"] == "xtra"


def test_estimate_output_does_not_upscale():
    data = dict(PREVIEW_INFO, width=640, height=360)

    estimate = converter.estimate_output(data, action="resolution", value="1080", suffix=".mp4")

    assert estimate["resolution"] == "640x360"


def test_estimate_output_mkv_copies_source():
    estimate = converter.estimate_output(PREVIEW_INFO, action="format", value="mkv", suffix=".mp4")

    assert estimate["container"] == ".mkv"
    assert estimate["size"] == PREVIEW_INFO["size"]
    assert estimate["metadata_mode"] == "native"


def test_estimate_output_audio_uses_bitrate():
    estimate = converter.estimate_output(PREVIEW_INFO, action="audio", value="mp3", suffix=".mp4")

    assert estimate["size"] == 1_440_000
    assert estimate["audio"] == "MP3 192 kb/s"
    assert estimate["metadata_mode"] == "native"


def test_estimate_output_gif_and_compress():
    gif = converter.estimate_output(PREVIEW_INFO, action="format", value="gif", suffix=".mp4")
    compressed = converter.estimate_output(
        PREVIEW_INFO, action="compress", value="33", suffix=".mp4"
    )

    assert gif["width"] == 640 and gif["size"] > 0
    assert gif["audio"] == "Sin audio"
    assert compressed["size"] and compressed["size"] < PREVIEW_INFO["size"]
    assert compressed["container"] == ".mp4"


def test_estimate_output_trim_and_info():
    trimmed = converter.estimate_output(
        PREVIEW_INFO, action="trim", start=10, end=25, suffix=".mp4"
    )
    info = converter.estimate_output(PREVIEW_INFO, action="info", suffix=".mp4")

    assert trimmed["duration"] == 15.0
    assert trimmed["duration_label"] == "15s"
    assert trimmed["size"]
    assert info["size"] is None
    assert info["metadata_mode"] == "none"


@pytest.mark.parametrize(
    ("action", "value", "message"),
    [
        ("resolution", "9000", "Resolucion no valida."),
        ("format", "ts", "Formato no valido."),
        ("audio", "flac", "Formato de audio no valido."),
        ("compress", "50", "Nivel de compresion no valido."),
        ("tri", None, "Accion no valida."),
    ],
)
def test_estimate_output_rejects_invalid(action, value, message):
    with pytest.raises(ValueError, match=message):
        converter.estimate_output(PREVIEW_INFO, action=action, value=value, suffix=".mp4")


def test_clean_metadata_normalizes_values():
    title, genre, tags, rating = converter._clean_metadata(
        "  Hola  ", " Drama ", [" meme ", "MEME", "", "tutorial"], 150
    )

    assert title == "Hola"
    assert genre == "Drama"
    assert tags == ["meme", "tutorial"]
    assert rating == 99


def test_apply_metadata_uses_xtra_for_mp4(monkeypatch, tmp_path: Path):
    calls: dict = {}
    monkeypatch.setattr(converter.metadata, "supports_embedding", lambda _path: True)
    monkeypatch.setattr(
        converter.metadata,
        "embed_if_supported",
        lambda path, **kwargs: calls.update(path=path, **kwargs),
    )

    converter._apply_metadata(
        tmp_path / "clip.mp4", title="Demo", genre="Drama", tags=["meme"], rating=20
    )

    assert calls["rating"] == 20
    assert calls["tags"] == ["meme"]


def _make_clip(path: Path, size: str, seconds: int = 1) -> None:
    import subprocess

    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={size}:rate=10:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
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
def test_change_resolution_preserves_aspect_ratio(tmp_path: Path):
    source = tmp_path / "vertical.mp4"
    _make_clip(source, "240x320")

    output = converter.change_resolution(source, 720)
    data = probe(output)

    assert data["width"] == 240  # no se amplía
    assert data["height"] == 320
    assert data["width"] % 2 == 0 and data["height"] % 2 == 0

    landscape = tmp_path / "landscape.mp4"
    _make_clip(landscape, "640x360")
    out_landscape = converter.change_resolution(landscape, 360)
    data_landscape = probe(out_landscape)
    assert data_landscape["width"] == 640
    assert abs((data_landscape["width"] / data_landscape["height"]) - (16 / 9)) < 0.02


@requires_ffmpeg
def test_change_resolution_downscales_landscape(tmp_path: Path):
    source = tmp_path / "grande.mp4"
    _make_clip(source, "1280x720", seconds=1)

    output = converter.change_resolution(source, 360)
    data = probe(output)

    assert data["height"] == 360
    assert data["width"] <= 640
    assert data["width"] % 2 == 0


@requires_ffmpeg
def test_extract_audio_and_trim(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    _make_clip(source, "320x240", seconds=2)

    audio = converter.extract_audio(source, "mp3")
    assert audio.suffix == ".mp3" and audio.stat().st_size > 0

    trimmed = converter.trim(source, 0.5, 1.5, duration=2.0)
    assert trimmed.exists() and trimmed.stat().st_size > 0


@requires_ffmpeg
def test_change_format_mkv_copy(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    _make_clip(source, "320x240")

    output = converter.change_format(source, "mkv")
    assert output.suffix == ".mkv" and output.stat().st_size > 0


@requires_ffmpeg
def test_change_format_mp4_transcodes(tmp_path: Path):
    source = tmp_path / "clip.mkv"
    _make_clip(source, "320x240")

    output = converter.change_format(source, "mp4")
    data = probe(output)

    assert output.suffix == ".mp4" and output.stat().st_size > 0
    assert data["has_video"] and data["has_audio"]
    assert data["video_codec"] == "h264"
    assert data["audio_codec"] == "aac"


INFO = {
    "path": "clip.mp4",
    "duration": 10.0,
    "size": 2048,
    "width": 1920,
    "height": 1080,
    "fps": 30.0,
    "video_codec": "h264",
    "audio_codec": "aac",
    "has_audio": True,
    "has_video": True,
    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
}


def _patch_probe(monkeypatch, **overrides):
    info = dict(INFO, **overrides)
    monkeypatch.setattr(converter, "probe", lambda _path: info)
    return info


def _record_runs(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))

    monkeypatch.setattr(converter, "run_ffmpeg", fake_run)
    return calls


def test_reencode_command_variants():
    webm = converter.reencode_cmd(Path("in.mkv"), Path("out.webm"), "webm")
    assert "libvpx-vp9" in webm and "libopus" in webm

    fallback = converter.reencode_cmd(Path("in.mkv"), Path("out.mkv"), "mkv")
    assert "libx264" in fallback and "aac" in fallback


def test_output_for_adds_suffix_and_avoids_overwrite(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")

    assert converter._output_for(source, "_720").name == "clip_720.mp4"

    (tmp_path / "clip_720.mp4").write_bytes(b"x")
    assert converter._output_for(source, "_720").name == "clip_720 (1).mp4"


def test_output_for_uses_output_dir_and_name(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    folder = tmp_path / "salida" / "anidada"

    out = converter._output_for(source, "_720", ".mp4", output_dir=folder, name="Mi vídeo.mp4")

    assert folder.is_dir()
    assert out.parent == folder
    assert out.name == "Mi vídeo_720.mp4"


def test_output_for_keeps_unknown_extension_in_name(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")

    out = converter._output_for(source, "", ".mp3", name="tema.abc")

    assert out.name == "tema.abc.mp3"


def test_output_for_blank_name_falls_back_to_source(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")

    assert converter._output_for(source, "", ".wav", name="   ").name == "clip.wav"


def test_convert_propagates_output_selection(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)
    seen: dict = {}

    def fake_action(*_args, **kwargs):
        seen.update(kwargs)
        return tmp_path / "resultado.mkv"

    monkeypatch.setattr(converter, "change_format", fake_action)

    code = converter.convert(
        source,
        fmt="mkv",
        output_dir=tmp_path / "salida",
        output_name="corto",
        interactive=False,
    )

    assert code == 0
    assert seen == {"duration": 10.0, "output_dir": tmp_path / "salida", "name": "corto"}


def test_describe_prints_metadata(monkeypatch, capsys):
    _patch_probe(monkeypatch)

    data = converter.describe(Path("clip.mp4"))
    out = capsys.readouterr().out

    assert data["width"] == 1920
    assert "Archivo: clip.mp4" in out
    assert "Tamaño: 2.0 KB" in out
    assert "Duración: 10s" in out
    assert "Video: 1920x1080 @ 30fps (h264)" in out
    assert "Audio: aac" in out
    assert "Contenedor: mov,mp4,m4a,3gp,3g2,mj2" in out


def test_describe_without_video_or_audio(monkeypatch, capsys):
    _patch_probe(monkeypatch, has_video=False, has_audio=False, fps=None)

    converter.describe(Path("audio.mp3"))
    out = capsys.readouterr().out

    assert "Video:" not in out
    assert "Audio:" not in out


def test_change_resolution_builds_scaled_output(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    _patch_probe(monkeypatch)
    calls = _record_runs(monkeypatch)

    output = converter.change_resolution(source, 720)

    assert output.name == "clip_720p.mp4"
    assert len(calls) == 1
    scale = calls[0][calls[0].index("-vf") + 1]
    assert "min(iw\\,1280)" in scale
    assert "min(ih\\,720)" in scale


def test_change_resolution_warns_when_not_upscaling(monkeypatch, tmp_path: Path, capsys):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    _patch_probe(monkeypatch, width=640, height=360)
    _record_runs(monkeypatch)

    converter.change_resolution(source, 720)

    assert "no se amplía" in capsys.readouterr().out


def test_change_resolution_rejects_unknown_height(tmp_path: Path):
    with pytest.raises(ValueError):
        converter.change_resolution(tmp_path / "x.mp4", 999)


def test_change_format_gif_uses_palette(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    calls = _record_runs(monkeypatch)

    output = converter.change_format(source, "gif")

    assert output.name == "clip.gif"
    assert len(calls) == 2
    assert "palettegen" in calls[0][calls[0].index("-vf") + 1]
    assert "paletteuse" in calls[1][calls[1].index("-lavfi") + 1]


def test_change_format_mkv_falls_back_to_reencode(monkeypatch, tmp_path: Path, capsys):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        if len(calls) == 1:
            raise FFmpegError("copy failed")

    monkeypatch.setattr(converter, "run_ffmpeg", fake_run)

    output = converter.change_format(source, "mkv")

    assert output.name == "clip.mkv"
    assert len(calls) == 2
    assert "libx264" in calls[1]
    assert "La copia directa falló" in capsys.readouterr().out


def test_change_format_non_mkv_propagates_error(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")

    def fail(*_args, **_kwargs):
        raise FFmpegError("boom")

    monkeypatch.setattr(converter, "run_ffmpeg", fail)

    with pytest.raises(FFmpegError):
        converter.change_format(source, "avi")


def test_extract_audio_valid_and_invalid(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    calls = _record_runs(monkeypatch)

    output = converter.extract_audio(source, "mp3")

    assert output.name == "clip.mp3"
    assert "libmp3lame" in calls[0]

    with pytest.raises(ValueError):
        converter.extract_audio(source, "flac")


def test_compress_and_trim_outputs(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    calls = _record_runs(monkeypatch)

    assert converter.compress(source, 28).name == "clip_comprimido.mp4"
    assert converter.trim(source, 1.0, 4.0, duration=10.0).name == "clip_recortado.mp4"
    assert calls[1][calls[1].index("-t") + 1] == "3.000"


@pytest.mark.parametrize("start,end", [(-1, 2), (3, 3), (4, 3)])
def test_trim_rejects_bad_range(start, end, tmp_path: Path):
    with pytest.raises(ValueError):
        converter.trim(tmp_path / "x.mp4", start, end, duration=10)


def test_trim_rejects_end_beyond_duration(tmp_path: Path):
    with pytest.raises(ValueError):
        converter.trim(tmp_path / "x.mp4", 0, 20, duration=10)


def test_run_prints_elapsed(monkeypatch, capsys):
    monkeypatch.setattr(converter, "run_ffmpeg", lambda _cmd, **_kwargs: None)
    ticks = iter([10.0, 12.5])
    monkeypatch.setattr(converter.time, "monotonic", lambda: next(ticks))

    converter._run(["ffmpeg"], "Probando")

    out = capsys.readouterr().out
    assert "Probando..." in out
    assert "Listo en 2.5s" in out


def test_run_reports_progress(monkeypatch, capsys):
    def fake_run(_cmd, *, duration=None, on_progress=None):
        assert duration == 10.0
        assert on_progress is not None
        on_progress(42.4)
        on_progress(100.0)

    monkeypatch.setattr(converter, "run_ffmpeg", fake_run)

    converter._run(["ffmpeg"], "Convirtiendo", duration=10.0)

    out = capsys.readouterr().out
    assert "Progreso: 42%" in out
    assert "Progreso: 100%" in out
    assert "Listo en" in out


def test_ffmpeg_commands_request_progress():
    command = converter.resolution_cmd(Path("in.mp4"), Path("out.mp4"), 1280, 720)

    assert command[command.index("-progress") + 1] == "pipe:1"
    assert "-nostats" in command


def test_ask_returns_default_on_eof(monkeypatch):
    def fake_input(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)

    assert converter._ask("x", "0") == "0"


def test_convert_without_path_reports_cancel(monkeypatch, capsys):
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    monkeypatch.setattr("builtins.input", lambda _prompt: "")

    assert converter.convert() == 2
    assert "No se indicó" in capsys.readouterr().out


def test_convert_missing_file(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)

    assert converter.convert(tmp_path / "nope.mp4") == 2
    assert "Archivo no encontrado" in capsys.readouterr().out


def test_convert_reports_probe_error(monkeypatch, tmp_path: Path, capsys):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)

    def fail(_path):
        raise FFmpegError("roto")

    monkeypatch.setattr(converter, "probe", fail)

    assert converter.convert(source) == 1
    assert "No se pudo leer" in capsys.readouterr().out


def test_convert_non_interactive_without_options(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    assert converter.convert(source, interactive=False) == 0


def test_convert_runs_requested_actions(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    called: list[tuple] = []
    monkeypatch.setattr(
        converter, "change_resolution", lambda _p, h, **_kwargs: called.append(("res", h))
    )
    monkeypatch.setattr(
        converter, "change_format", lambda _p, f, **_kwargs: called.append(("fmt", f))
    )
    monkeypatch.setattr(
        converter, "extract_audio", lambda _p, f, **_kwargs: called.append(("audio", f))
    )
    monkeypatch.setattr(converter, "compress", lambda _p, c, **_kwargs: called.append(("crf", c)))
    monkeypatch.setattr(
        converter,
        "trim",
        lambda _p, a, b, d, **_kwargs: called.append(("trim", a, b, d)),
    )

    code = converter.convert(
        source,
        resolution=720,
        fmt="mkv",
        audio="mp3",
        compress_crf=28,
        trim_range=(1, 5),
        show_info=True,
        interactive=False,
    )

    assert code == 0
    assert called == [
        ("res", 720),
        ("fmt", "mkv"),
        ("audio", "mp3"),
        ("crf", 28),
        ("trim", 1, 5, 10.0),
    ]


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ValueError("x"), 2), (FFmpegError("x"), 1), (ToolError("x"), 1)],
)
def test_convert_reports_action_errors(monkeypatch, tmp_path: Path, error, expected):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(converter, "change_resolution", fail)

    assert converter.convert(source, resolution=720, interactive=False) == expected


def test_convert_interactive_menu_resolution(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    answers = iter(["1", "2", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    called: list[int] = []
    monkeypatch.setattr(converter, "change_resolution", lambda _p, h: called.append(h))

    assert converter.convert(source) == 0
    assert called == [720]


def test_convert_interactive_handles_invalid_option(monkeypatch, tmp_path: Path, capsys):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    answers = iter(["9", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert converter.convert(source) == 0
    assert "Opción inválida" in capsys.readouterr().out


def test_convert_interactive_handles_action_errors(monkeypatch, tmp_path: Path, capsys):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    _patch_probe(monkeypatch)

    answers = iter(["1", "9", "2", "1", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    def fail(*_args, **_kwargs):
        raise FFmpegError("boom")

    monkeypatch.setattr(converter, "change_format", fail)

    assert converter.convert(source) == 0
    out = capsys.readouterr().out
    assert "Entrada inválida" in out
    assert "Error:" in out


def test_menu_helpers_reject_out_of_range(monkeypatch):
    monkeypatch.setattr(converter, "_ask", lambda *_args, **_kwargs: "9")

    with pytest.raises(ValueError):
        converter._menu_resolution(Path("x"), dict(INFO))
    with pytest.raises(ValueError):
        converter._menu_format(Path("x"))
    with pytest.raises(ValueError):
        converter._menu_audio(Path("x"))
    with pytest.raises(ValueError):
        converter._menu_compress(Path("x"))


def test_menu_resolution_requires_video(capsys):
    converter._menu_resolution(Path("x"), dict(INFO, has_video=False))

    assert "no tiene pista de video" in capsys.readouterr().out


def test_menu_helpers_dispatch(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(converter, "_ask", lambda *_args, **_kwargs: "1")

    called: list[tuple] = []
    monkeypatch.setattr(converter, "change_resolution", lambda _p, h: called.append(("res", h)))
    monkeypatch.setattr(converter, "change_format", lambda _p, f: called.append(("fmt", f)))
    monkeypatch.setattr(converter, "extract_audio", lambda _p, f: called.append(("audio", f)))
    monkeypatch.setattr(converter, "compress", lambda _p, c: called.append(("crf", c)))

    converter._menu_resolution(tmp_path / "x", dict(INFO))
    converter._menu_format(tmp_path / "x")
    converter._menu_audio(tmp_path / "x")
    converter._menu_compress(tmp_path / "x")

    assert called == [("res", 1080), ("fmt", "avi"), ("audio", "mp3"), ("crf", 23)]


def test_menu_trim_requires_duration(capsys):
    converter._menu_trim(Path("x"), dict(INFO, duration=0))

    assert "No se pudo obtener la duración" in capsys.readouterr().out


def test_menu_trim_uses_inputs(monkeypatch, tmp_path: Path):
    answers = iter(["1.5", "4"])
    monkeypatch.setattr(converter, "_ask", lambda *_args, **_kwargs: next(answers))

    captured: dict = {}
    monkeypatch.setattr(
        converter,
        "trim",
        lambda _p, a, b, d: captured.update(start=a, end=b, duration=d),
    )

    converter._menu_trim(tmp_path / "x", dict(INFO, duration=10.0))

    assert captured == {"start": 1.5, "end": 4.0, "duration": 10.0}


def test_convert_prompts_for_path(monkeypatch, tmp_path: Path):
    source = tmp_path / "entrada.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    monkeypatch.setattr(converter, "describe", lambda _path: dict(INFO))
    monkeypatch.setattr("builtins.input", lambda _prompt: f'"{source}"')

    assert converter.convert(interactive=False) == 0


def test_convert_interactive_dispatches_every_menu_option(monkeypatch, tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "require_tools", lambda *_args: None)
    calls: list[str] = []

    def fake_describe(_path):
        calls.append("describe")
        return dict(INFO)

    monkeypatch.setattr(converter, "describe", fake_describe)
    for name in (
        "_menu_resolution",
        "_menu_format",
        "_menu_audio",
        "_menu_compress",
        "_menu_trim",
    ):
        monkeypatch.setattr(
            converter,
            name,
            lambda _path, _data=None, _name=name: calls.append(_name),
        )

    answers = iter(["1", "2", "3", "4", "5", "6", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert converter.convert(source) == 0
    assert calls == [
        "describe",
        "_menu_resolution",
        "_menu_format",
        "_menu_audio",
        "_menu_compress",
        "_menu_trim",
        "describe",
    ]


@pytest.mark.parametrize(
    ("resolution", "fmt", "audio", "crf", "trim_range", "show_info", "expected"),
    [
        (720, None, None, None, None, False, [("res", 720)]),
        (None, "mkv", None, None, None, False, [("fmt", "mkv")]),
        (None, None, "mp3", None, None, False, [("audio", "mp3")]),
        (None, None, None, 28, None, False, [("crf", 28)]),
        (None, None, None, None, (1, 5), False, [("trim", 1, 5, 10.0)]),
        (None, None, None, None, None, True, []),
        (None, None, None, None, None, False, []),
    ],
)
def test_run_once_action_combinations(
    monkeypatch,
    resolution,
    fmt,
    audio,
    crf,
    trim_range,
    show_info,
    expected,
):
    called: list[tuple] = []
    monkeypatch.setattr(
        converter, "change_resolution", lambda _p, h, **_kwargs: called.append(("res", h))
    )
    monkeypatch.setattr(
        converter, "change_format", lambda _p, f, **_kwargs: called.append(("fmt", f))
    )
    monkeypatch.setattr(
        converter, "extract_audio", lambda _p, f, **_kwargs: called.append(("audio", f))
    )
    monkeypatch.setattr(converter, "compress", lambda _p, c, **_kwargs: called.append(("crf", c)))
    monkeypatch.setattr(
        converter,
        "trim",
        lambda _p, a, b, d, **_kwargs: called.append(("trim", a, b, d)),
    )

    code = converter._run_once(
        Path("x"),
        dict(INFO),
        resolution,
        fmt,
        audio,
        crf,
        trim_range,
        show_info,
    )

    assert code == 0
    assert called == expected


def test_run_once_applies_metadata_once_per_action(monkeypatch, tmp_path: Path):
    first = tmp_path / "primero.mp4"
    second = tmp_path / "segundo.mkv"
    applied: list[tuple[Path, str | None]] = []
    monkeypatch.setattr(converter, "change_resolution", lambda *_args, **_kwargs: first)
    monkeypatch.setattr(converter, "change_format", lambda *_args, **_kwargs: second)
    monkeypatch.setattr(
        converter,
        "_apply_metadata",
        lambda path, **kwargs: applied.append((path, kwargs["title"])),
    )

    code = converter._run_once(
        tmp_path / "entrada.mp4",
        dict(INFO),
        720,
        "mkv",
        None,
        None,
        None,
        False,
        title="Demo",
    )

    assert code == 0
    assert applied == [(first, "Demo"), (second, "Demo")]


def test_estimate_output_format_avi_and_webm():
    avi = converter.estimate_output(PREVIEW_INFO, action="format", value="avi", suffix=".mp4")
    webm = converter.estimate_output(PREVIEW_INFO, action="format", value="webm", suffix=".mp4")

    assert avi["container"] == ".avi"
    assert avi["video"] == "H.264 · CRF 21"
    assert avi["size"] and avi["size_label"]
    assert webm["container"] == ".webm"
    assert webm["video"] == "VP9 · CRF 32"
    assert webm["size"]


def test_estimate_output_format_mp4():
    estimate = converter.estimate_output(PREVIEW_INFO, action="format", value="mp4", suffix=".mkv")

    assert estimate["container"] == ".mp4"
    assert estimate["video"] == "H.264 · CRF 21"
    assert estimate["audio"] == "AAC 192 kb/s"
    assert estimate["size"] and estimate["size_label"]
    assert estimate["metadata_mode"] == "xtra"


def test_estimate_output_without_audio_or_video():
    silent = dict(PREVIEW_INFO, has_audio=False)
    no_video = dict(PREVIEW_INFO, width=0, height=0)

    avi = converter.estimate_output(silent, action="format", value="avi", suffix=".mp4")
    assert avi["audio"] == "Sin audio"

    with pytest.raises(ValueError, match="pista de audio"):
        converter.estimate_output(silent, action="audio", value="mp3", suffix=".mp4")

    with pytest.raises(ValueError, match="pista de video"):
        converter.estimate_output(no_video, action="resolution", value="720", suffix=".mp4")

    with pytest.raises(ValueError, match="pista de video"):
        converter.estimate_output(no_video, action="compress", value="28", suffix=".mp4")


def test_estimate_output_mkv_without_size_has_no_label():
    estimate = converter.estimate_output(
        dict(PREVIEW_INFO, size=0), action="format", value="mkv", suffix=".mp4"
    )

    assert estimate["size"] is None
    assert estimate["size_label"] == ""


def test_estimate_output_compress_falls_back_to_source_size():
    estimate = converter.estimate_output(
        dict(PREVIEW_INFO, duration=0.0),
        action="compress",
        value="28",
        suffix=".mp4",
    )

    assert estimate["size"] == int(PREVIEW_INFO["size"] * converter._COMPRESSION_FACTORS[28])


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"start": None, "end": 5}, "Indica el inicio"),
        ({"start": 5, "end": 5}, "Los tiempos deben cumplir"),
        ({"start": 0, "end": 70}, "supera la duración"),
    ],
)
def test_estimate_output_trim_rejects_invalid(kwargs, message):
    with pytest.raises(ValueError, match=message):
        converter.estimate_output(PREVIEW_INFO, action="trim", suffix=".mp4", **kwargs)


def test_geometry_helpers_handle_empty_values():
    assert converter._fit_within(0, 1080, 1280, 720) == (0, 0)
    assert converter._fit_within(1920, 0, 1280, 720) == (0, 0)
    assert converter._estimated_video_bitrate(0, 1080, 30, 0.1) == 0
    assert converter._estimated_size(0, 10) is None
    assert converter._estimated_size(1000, 0) is None


def test_clean_metadata_limits_number_of_tags():
    tags = [f"tag{i}" for i in range(converter._MAX_TAGS + 5)]

    _, _, clean, _ = converter._clean_metadata(None, None, tags, None)

    assert clean == tags[: converter._MAX_TAGS]


def test_run_skips_repeated_progress(monkeypatch, capsys):
    def fake_run(_cmd, *, duration=None, on_progress=None):
        assert duration == 10.0
        on_progress(42.4)
        on_progress(42.9)
        on_progress(100.0)

    monkeypatch.setattr(converter, "run_ffmpeg", fake_run)

    converter._run(["ffmpeg"], "Convirtiendo", duration=10.0)

    out = capsys.readouterr().out
    assert out.count("Progreso: 42%") == 1
    assert "Progreso: 100%" in out


def test_apply_metadata_native_only_rating_warns(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(converter.metadata, "supports_embedding", lambda _path: False)
    monkeypatch.setattr(converter.metadata, "metadata_mode", lambda _path: "native")

    converter._apply_metadata(tmp_path / "clip.mkv", title=None, genre=None, tags=[], rating=20)

    assert "solo se incrusta en MP4" in capsys.readouterr().out


def test_apply_metadata_native_reports_success_and_failure(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(converter.metadata, "supports_embedding", lambda _path: False)
    monkeypatch.setattr(converter.metadata, "metadata_mode", lambda _path: "native")
    monkeypatch.setattr(converter.metadata, "embed_native", lambda *_args, **_kwargs: None)

    converter._apply_metadata(tmp_path / "clip.mkv", title="Demo", genre=None, tags=[], rating=None)
    assert "Metadatos incrustados en clip.mkv" in capsys.readouterr().out

    def fail(*_args, **_kwargs):
        raise converter.metadata.MetadataError("roto")

    monkeypatch.setattr(converter.metadata, "embed_native", fail)

    converter._apply_metadata(tmp_path / "clip.mkv", title="Demo", genre=None, tags=[], rating=None)
    assert "no se pudieron incrustar" in capsys.readouterr().out


def test_apply_metadata_rejects_unknown_format(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(converter.metadata, "supports_embedding", lambda _path: False)
    monkeypatch.setattr(converter.metadata, "metadata_mode", lambda _path: "none")

    converter._apply_metadata(tmp_path / "clip.xyz", title="Demo", genre=None, tags=[], rating=None)

    assert "no admite metadatos incrustados" in capsys.readouterr().err


def test_run_once_records_conversions(monkeypatch, tmp_path: Path):
    source = tmp_path / "entrada.mp4"
    output = tmp_path / "entrada_720.mp4"
    output.write_bytes(b"x" * 80)

    def fake_resolution(_path, _height, **_kwargs):
        return output

    monkeypatch.setattr(converter, "change_resolution", fake_resolution)

    code = converter._run_once(
        source,
        dict(INFO),
        720,
        None,
        None,
        None,
        None,
        False,
        title="Demo",
    )

    assert code == 0
    rows = history.list_conversions()
    assert len(rows) == 1
    assert rows[0]["title"] == "Demo"
    assert rows[0]["action"] == "resolution"
    assert rows[0]["value"] == "720"
    assert rows[0]["source_path"] == str(source)
    assert rows[0]["output_path"] == str(output)
    assert rows[0]["size_bytes"] == 80
