"""Tests del adaptador que traduce el progreso de yt-dlp y ffmpeg."""

from __future__ import annotations

import pytest

from vd.infrastructure.progress_parser import ProgressParser


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("[download]   0.0% of  123.45MiB at  Unknown B/s ETA Unknown", 0.0),
        ("[download]  12.3% of  123.45MiB at    2.34MiB/s ETA 00:50", 12.3),
        ("[download] 100% of  123.45MiB in 00:52", 100.0),
        ("[download] 100.0% of ~  1.00GiB at  5.00MiB/s ETA 00:00", 100.0),
        ("[download]  42,5% of  10.00MiB at  1.00MiB/s ETA 00:09", 42.5),
        ("[download]  12.3 % of  123.45MiB", 12.3),
        ("Descargando 42.5%", 42.5),
        ("Progreso: 42%", 42.0),
        ("  Progreso: 3/10 (30%) · 1.2 MB/s · ETA 00:10", 30.0),
        ("0%", 0.0),
        ("99.9%", 99.9),
    ],
)
def test_parse_line_detects_percentages(line: str, expected: float) -> None:
    assert ProgressParser().parse_line(line) == pytest.approx(expected)


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "[download] Destination: video.mp4",
        "[info] Downloading 1 format(s): 137+140",
        "Progreso: sin datos",
        "progress=continue",
        "out_time=N/A",
        "frame=  120 fps= 60 q=28.0 size=    256kB time=N/A",
        "Sin porcentaje",
    ],
)
def test_parse_line_ignores_lines_without_progress(line: str) -> None:
    assert ProgressParser().parse_line(line) is None


def test_parse_line_clamps_out_of_range_values() -> None:
    parser = ProgressParser()

    assert parser.parse_line("150%") == 100.0
    assert parser.parse_line("0%") == 0.0


def test_parse_ffmpeg_progress_end() -> None:
    assert ProgressParser().parse_line("progress=end") == 100.0
    assert ProgressParser().parse_line("progress = end") == 100.0


@pytest.mark.parametrize(
    "line",
    [
        "out_time_us=2500000",
        "out_time_ms=2500000",
        "out_time=00:00:02.500000",
    ],
)
def test_parse_ffmpeg_out_time_with_duration(line: str) -> None:
    parser = ProgressParser(duration=10)

    assert parser.parse_line(line) == pytest.approx(25.0)


def test_parse_ffmpeg_out_time_without_duration_is_ignored() -> None:
    assert ProgressParser().parse_line("out_time_us=2500000") is None


def test_parse_ffmpeg_stats_time_with_duration() -> None:
    parser = ProgressParser(duration=10)
    line = "frame=  120 fps= 60 q=28.0 size=    256kB time=00:00:05.00 bitrate= 419.4kbits/s"

    assert parser.parse_line(line) == pytest.approx(50.0)


def test_duration_must_be_positive_to_compute_percentage() -> None:
    assert ProgressParser(duration=0).parse_line("out_time_us=1000000") is None
    assert ProgressParser(duration=-1).parse_line("out_time_us=1000000") is None
