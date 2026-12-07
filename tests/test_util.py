import json
import subprocess
from pathlib import Path

import pytest

from vd import util
from vd.cookies import load_netscape_cookies, write_netscape_cookies
from vd.util import (
    FFmpegError,
    ToolError,
    format_duration,
    format_size,
    sanitize_filename,
    unique_path,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j"),
        ("  nombre con espacios  ", "nombre con espacios"),
        ("final con puntos...", "final con puntos"),
        ("", "video"),
        ("   ", "video"),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_sanitize_reserved_names():
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("nul.txt") == "_nul.txt"
    assert sanitize_filename("COM1").startswith("_")


def test_sanitize_truncates_at_word_boundary():
    name = "palabra " * 40
    result = sanitize_filename(name, max_length=50)
    assert len(result) <= 50
    assert not result.endswith(" ")
    assert not result.endswith("pala")


def test_unique_path(tmp_path: Path):
    target = tmp_path / "video.mp4"
    assert unique_path(target) == target
    target.write_bytes(b"x")
    assert unique_path(target).name == "video (1).mp4"
    (tmp_path / "video (1).mp4").write_bytes(b"x")
    assert unique_path(target).name == "video (2).mp4"


def test_format_size_and_duration():
    assert format_size(None) == "?"
    assert format_size(0) == "?"
    assert format_size(1536) == "1.5 KB"
    assert format_size(5 * 1024 * 1024) == "5.0 MB"
    assert format_duration(None) == "desconocida"
    assert format_duration(35) == "35s"
    assert format_duration(125) == "2m 05s"
    assert format_duration(3725) == "1h 02m 05s"


def test_netscape_cookie_roundtrip(tmp_path: Path):
    cookies = [
        {
            "name": "sid",
            "value": "abc",
            "domain": ".youtube.com",
            "path": "/",
            "secure": True,
            "expires": 1900000000,
        },
        {"name": "tmp", "value": "1", "domain": "example.com", "path": "/x", "secure": False},
    ]
    path = write_netscape_cookies(cookies, tmp_path / "cookies.txt")
    loaded = load_netscape_cookies(path)

    assert [c["name"] for c in loaded] == ["sid", "tmp"]
    assert loaded[0]["domain"] == ".youtube.com"
    assert loaded[0]["secure"] is True
    assert loaded[1]["domain"] == ".example.com"
    assert loaded[1]["path"] == "/x"
    assert loaded[1]["expires"] > 0  # cookie de sesión con fecha lejana


def test_load_netscape_ignores_garbage(tmp_path: Path):
    path = tmp_path / "c.txt"
    path.write_text("# comentario\nlinea invalida\n", encoding="utf-8")
    assert load_netscape_cookies(path) == []
    assert load_netscape_cookies(tmp_path / "no-existe.txt") == []


def test_missing_tools_and_require_tools(monkeypatch):
    monkeypatch.setattr(util.shutil, "which", lambda name: None if name == "ffmpeg" else "C:/bin")

    assert util.missing_tools("ffmpeg", "ffprobe") == ["ffmpeg"]
    with pytest.raises(ToolError, match="ffmpeg"):
        util.require_tools("ffprobe", "ffmpeg")

    monkeypatch.setattr(util.shutil, "which", lambda _name: "C:/bin")
    assert util.require_tools("ffmpeg") is None


def test_sanitize_truncates_long_token_without_spaces():
    assert sanitize_filename("x" * 200, max_length=50) == "x" * 50


def test_filename_budget_keeps_full_path_short(tmp_path: Path):
    deep = tmp_path / ("carpeta" * 6)
    deep.mkdir()

    budget = util.max_filename_length(deep)
    name = sanitize_filename("x" * 500, max_length=budget)
    final = deep / f"{name}.mp4"

    assert 24 <= budget <= 150
    assert len(name) <= budget
    assert len(str(final.resolve())) <= util.MAX_SAFE_PATH


def test_filename_budget_shrinks_with_deep_directory(tmp_path: Path):
    shallow = tmp_path / "a"
    deep = tmp_path / ("b" * 60)
    shallow.mkdir()
    deep.mkdir()

    assert util.max_filename_length(deep) < util.max_filename_length(shallow)
    assert util.ytdlp_trim_length(deep) < util.ytdlp_trim_length(shallow)


def test_filename_budget_has_floor(tmp_path: Path):
    assert util.max_filename_length(tmp_path, path_limit=100) == 24
    assert util.ytdlp_trim_length(tmp_path, path_limit=100) == 40


def test_unique_path_raises_when_exhausted(monkeypatch):
    monkeypatch.setattr(util.Path, "exists", lambda _self: True)

    with pytest.raises(RuntimeError, match="nombre libre"):
        util.unique_path(Path("video.mp4"))


def test_tail_keeps_last_lines():
    assert util._tail(None) == ""
    assert util._tail("") == ""
    text = "\n".join(f"linea {index}" for index in range(20))

    assert util._tail(text, lines=3) == "linea 17\nlinea 18\nlinea 19"


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["cmd"], returncode, stdout=stdout, stderr=stderr)


def test_run_returns_result_and_raises_on_failure(monkeypatch):
    ok = _completed(stdout="salida")
    monkeypatch.setattr(util.subprocess, "run", lambda *_a, **_k: ok)
    assert util.run(["ffmpeg"]).stdout == "salida"

    failed = _completed(returncode=1, stderr="linea 1\nlinea 2")
    monkeypatch.setattr(util.subprocess, "run", lambda *_a, **_k: failed)
    with pytest.raises(FFmpegError, match="código 1") as error:
        util.run(["ffmpeg"])
    assert "linea 2" in str(error.value)
    assert util.run(["ffmpeg"], check=False) is failed


def test_run_translates_missing_executable(monkeypatch):
    def missing(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(util.subprocess, "run", missing)

    with pytest.raises(ToolError, match="ffmpeg"):
        util.run(["ffmpeg"])


def test_run_translates_timeout(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("ffmpeg", 5)

    monkeypatch.setattr(util.subprocess, "run", timeout)

    with pytest.raises(FFmpegError, match="tiempo límite"):
        util.run(["ffmpeg"], timeout=5)


class _FakeProcess:
    def __init__(self, lines: list[str], returncode: int = 0) -> None:
        self.stdout = iter(lines)
        self.pid = 4321
        self.returncode = returncode
        self.killed = False

    def wait(self) -> int:
        return self.returncode

    def poll(self) -> int | None:
        return None

    def kill(self) -> None:
        self.killed = True


def test_progress_seconds_handles_invalid_values():
    assert util._progress_seconds("sin_separador") is None
    assert util._progress_seconds("out_time=N/A") is None
    assert util._progress_seconds("out_time=00:00:02.500") == 2.5


def test_run_ffmpeg_reports_progress(monkeypatch):
    process = _FakeProcess(
        [
            "",
            "out_time_us=2500000",
            "progress=continue",
            "out_time=N/A",
            "out_time=00:00:07.500000",
            "progress=continue",
            "frame=10",
            "out_time_us=10000000",
            "progress=end",
        ]
    )
    monkeypatch.setattr(util.subprocess, "Popen", lambda *_args, **_kwargs: process)
    seen: list[float] = []

    util.run_ffmpeg(["ffmpeg"], duration=10, on_progress=seen.append)

    assert seen == [25.0, 75.0, 100.0]


class _ImmediateTimer:
    def __init__(self, _interval, function) -> None:
        self.function = function
        self.daemon = False
        self.cancelled = False

    def start(self) -> None:
        self.function()

    def cancel(self) -> None:
        self.cancelled = True


def test_run_ffmpeg_progress_times_out(monkeypatch):
    process = _FakeProcess(["frame=1"])
    monkeypatch.setattr(util.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(util.threading, "Timer", _ImmediateTimer)

    with pytest.raises(FFmpegError, match="tiempo límite"):
        util.run_ffmpeg(["ffmpeg"], duration=10, on_progress=lambda _value: None, timeout=1)

    assert process.killed is True


def test_run_ffmpeg_progress_propagates_callback_errors(monkeypatch):
    process = _FakeProcess(["out_time_us=1000000", "progress=continue"])
    monkeypatch.setattr(util.subprocess, "Popen", lambda *_args, **_kwargs: process)

    def fail(_value: float) -> None:
        raise RuntimeError("fallo del callback")

    with pytest.raises(RuntimeError, match="fallo del callback"):
        util.run_ffmpeg(["ffmpeg"], duration=10, on_progress=fail)

    assert process.killed is True


def test_run_ffmpeg_progress_reports_failure(monkeypatch):
    process = _FakeProcess(["Error de prueba"], returncode=1)
    monkeypatch.setattr(util.subprocess, "Popen", lambda *_args, **_kwargs: process)

    with pytest.raises(FFmpegError, match="Error de prueba"):
        util.run_ffmpeg(["ffmpeg"], duration=10, on_progress=lambda _value: None)


def test_run_ffmpeg_progress_translates_missing_executable(monkeypatch):
    def missing(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(util.subprocess, "Popen", missing)

    with pytest.raises(ToolError, match="ffmpeg"):
        util.run_ffmpeg(["ffmpeg"], duration=10, on_progress=lambda _value: None)


def test_run_ffmpeg_without_duration_uses_run(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(util, "run", lambda cmd, timeout=None: calls.append(list(cmd)))

    util.run_ffmpeg(["ffmpeg"], duration=10)

    assert calls == [["ffmpeg"]]


def test_probe_parses_metadata(monkeypatch):
    payload = {
        "format": {"duration": "12.5", "size": "1000", "format_name": "mp4"},
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 640,
                "height": 360,
                "r_frame_rate": "30000/1001",
            },
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    result = _completed(stdout=json.dumps(payload))
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    data = util.probe("entrada.mp4")

    assert data["path"] == "entrada.mp4"
    assert data["duration"] == 12.5
    assert data["size"] == 1000
    assert data["width"] == 640
    assert data["height"] == 360
    assert data["fps"] == pytest.approx(30000 / 1001)
    assert data["video_codec"] == "h264"
    assert data["audio_codec"] == "aac"
    assert data["has_video"] is True
    assert data["has_audio"] is True
    assert data["format_name"] == "mp4"


def test_probe_falls_back_to_video_duration(monkeypatch):
    payload = {
        "format": {"duration": "n/a", "size": "0"},
        "streams": [{"codec_type": "video", "duration": "8.0"}],
    }
    result = _completed(stdout=json.dumps(payload))
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    data = util.probe("x")

    assert data["duration"] == 8.0
    assert data["fps"] is None
    assert data["has_video"] is True
    assert data["has_audio"] is False


def test_probe_handles_invalid_durations_and_fps(monkeypatch):
    payload = {
        "format": {"duration": "n/a"},
        "streams": [{"codec_type": "video", "duration": "tampoco", "r_frame_rate": "abc"}],
    }
    result = _completed(stdout=json.dumps(payload))
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    data = util.probe("x")

    assert data["duration"] == 0.0
    assert data["fps"] is None


def test_probe_handles_zero_fps_denominator(monkeypatch):
    payload = {"streams": [{"codec_type": "video", "r_frame_rate": "1/0"}]}
    result = _completed(stdout=json.dumps(payload))
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    assert util.probe("x")["fps"] is None


def test_probe_accepts_empty_output(monkeypatch):
    result = _completed(stdout="")
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    data = util.probe("x")

    assert data["duration"] == 0.0
    assert data["has_video"] is False


def test_probe_rejects_invalid_json(monkeypatch):
    result = _completed(stdout="no-json")
    monkeypatch.setattr(util, "run", lambda *_a, **_k: result)

    with pytest.raises(FFmpegError, match="ilegible"):
        util.probe("x")


@pytest.mark.parametrize(
    "executable",
    [
        "python",
        "python.exe",
        "pythonw",
        "pythonw.exe",
        "python3",
        "python3.13",
        "C:/Python313/python.exe",
        "C:\\Python313\\pythonw.exe",
    ],
)
def test_is_python_executable_detects_historical_interpreters(executable):
    assert util.is_python_executable(executable) is True


@pytest.mark.parametrize("value", ["ffmpeg", "vd", "pythonista", "mypython3", ""])
def test_is_python_executable_rejects_other_programs(value):
    assert util.is_python_executable(value) is False


def test_strip_python_executable_removes_only_leading_interpreter():
    assert util.strip_python_executable(["python3.13", "-m", "vd", "probe", "url"]) == [
        "-m",
        "vd",
        "probe",
        "url",
    ]
    assert util.strip_python_executable([r"C:\Python313\python.exe", "-m", "vd"]) == [
        "-m",
        "vd",
    ]
    assert util.strip_python_executable(["-m", "vd", "probe", "url"]) == [
        "-m",
        "vd",
        "probe",
        "url",
    ]
    assert util.strip_python_executable(["/usr/bin/python", "-m", "vd"]) == ["-m", "vd"]
