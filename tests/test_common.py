"""Tests de los helpers compartidos por los sitios."""

import pytest

from vd.sites import common
from vd.wrapped_hls import Variant

MASTER = (
    "#EXTM3U\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=565000,RESOLUTION=852x480\nv480.m3u8\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=1164000,RESOLUTION=1280x720\nv720.m3u8\n"
)


def test_origin():
    assert common.origin("https://video.example.com/watch/123") == "https://video.example.com"


def test_variants_from_reads_master():
    texts = {"https://cdn.example/master.m3u8": MASTER}
    variants = common.variants_from("https://cdn.example/master.m3u8", texts.get)
    assert [v.height for v in variants] == [480, 720]
    assert common.variants_from("https://cdn.example/master.m3u8", lambda _url: None) == []


def test_playlist_duration_samples_first_variant():
    playlist = "#EXTM3U\n#EXTINF:2.5,\na.ts\n#EXTINF:3.5,\nb.ts\n"
    texts = {
        "https://cdn.example/master.m3u8": MASTER,
        "https://cdn.example/v480.m3u8": playlist,
    }
    variants = common.variants_from("https://cdn.example/master.m3u8", texts.get)
    assert common.playlist_duration(variants, texts.get) == 6.0
    assert common.playlist_duration([], texts.get) == 0.0
    assert common.playlist_duration(variants, lambda _url: None) == 0.0


def test_print_variants_includes_duration_and_estimates(capsys):
    variants = [
        Variant(url="https://cdn.example/v480.m3u8", width=852, height=480, bandwidth=565000),
        Variant(url="https://cdn.example/v720.m3u8", width=1280, height=720, bandwidth=1164000),
    ]
    common.print_variants(variants, duration=60.0)
    out = capsys.readouterr().out
    assert "Duración: 1m 00s" in out
    assert "852x480" in out
    assert "1280x720" in out
    assert "máx. ~" in out
    assert "se descargaría: 1280x720" in out


def test_print_variants_without_duration_has_no_estimates(capsys):
    variants = [
        Variant(url="https://cdn.example/v720.m3u8", width=1280, height=720, bandwidth=1164000)
    ]
    common.print_variants(variants)
    out = capsys.readouterr().out
    assert "Duración" not in out
    assert "máx. ~" not in out
    assert "se descargaría: 1280x720" in out


def test_print_variants_without_variants(capsys):
    common.print_variants([])

    assert capsys.readouterr().out == ""


def test_prompt_variant_height_single_variant_skips_prompt(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("no debe preguntar"))
    assert common.prompt_variant_height([]) is None
    assert common.prompt_variant_height([Variant(url="u", bandwidth=1, height=720)]) is None


def test_prompt_variant_height_choices(monkeypatch, capsys):
    variants = [
        Variant(url="u480", bandwidth=565000, height=480),
        Variant(url="u720", bandwidth=1164000, height=720),
    ]

    monkeypatch.setattr("builtins.input", lambda *a: "1")
    assert common.prompt_variant_height(variants) == 720

    monkeypatch.setattr("builtins.input", lambda *a: "0")
    assert common.prompt_variant_height(variants) is None

    monkeypatch.setattr("builtins.input", lambda *a: "9")
    assert common.prompt_variant_height(variants) is None

    out = capsys.readouterr().out
    assert "=== RESOLUCIONES DISPONIBLES ===" in out
    assert "0 - Mejor disponible" in out
