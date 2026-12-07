import json
import threading
from pathlib import Path
from types import SimpleNamespace

from vd import wrapped_hls
from vd.util import FFmpegError

# Cabecera PNG real (70 bytes) que el proveedor de segmentos envueltos antepone a cada segmento MPEG-TS.
PNG_WRAPPER = bytes.fromhex(
    "89504e470d0a1a0a"  # pragma: allowlist secret (cabecera PNG, no es un secreto)
    "0000000d49484452"
    "00000001000000010806000000"
    "1f15c489"
    "0000000d49444154"
    "789c6360606060000000050001"
    "a5f64540"
    "0000000049454e44"
    "ae426082"
)


def _wrapped(payload: bytes) -> bytes:
    return PNG_WRAPPER + payload


def test_png_wrapper_size():
    assert len(PNG_WRAPPER) == 70


def test_strip_png_wrapper():
    assert wrapped_hls.strip_png_wrapper(_wrapped(b"\x47datos")) == b"\x47datos"
    # Sin envoltura se devuelve tal cual.
    assert wrapped_hls.strip_png_wrapper(b"\x47datos") == b"\x47datos"
    assert wrapped_hls.strip_png_wrapper(b"") == b""


def test_is_wrapped_ts_segment():
    assert wrapped_hls.is_wrapped_ts_segment(_wrapped(b"\x47" + b"x" * 32))
    # Un PNG real no es un TS envuelto.
    assert not wrapped_hls.is_wrapped_ts_segment(PNG_WRAPPER + b"\x00" * 32)
    # TS sin envoltura tampoco.
    assert not wrapped_hls.is_wrapped_ts_segment(b"\x47" + b"x" * 32)


def test_is_ts_segment_accepts_wrapped_and_raw():
    assert wrapped_hls.is_ts_segment(_wrapped(b"\x47" + b"x" * 32))
    # Segmentos de el CDN de segmentos JPEG: MPEG-TS puro con extensión .jpeg.
    assert wrapped_hls.is_ts_segment(b"\x47\x40\x11\x10" + b"x" * 32)
    assert not wrapped_hls.is_ts_segment(b"")
    assert not wrapped_hls.is_ts_segment(b"\xff\xd8\xff\xe0" + b"x" * 32)
    assert not wrapped_hls.is_ts_segment(PNG_WRAPPER + b"\x00" * 32)


def test_media_entries_and_variant():
    master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex.m3u8\n"
    media = "#EXTM3U\n#EXTINF:10,\n/a/seg1.ts\n#EXTINF:10,\nhttps://cdn/seg2.ts\n"

    assert wrapped_hls.variant_url(master, "https://cdn/x/master.m3u8") == (
        "https://cdn/x/index.m3u8"
    )
    assert wrapped_hls.variant_url(media, "https://cdn/x/index.m3u8") is None
    assert wrapped_hls.media_entries(media, "https://cdn/x/index.m3u8") == [
        "https://cdn/a/seg1.ts",
        "https://cdn/seg2.ts",
    ]


MULTI_MASTER = """#EXTM3U
#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=565000,RESOLUTION=852x480,FRAME-RATE=29.970,CODECS="avc1.64001e,mp4a.40.2"
v480.m3u8
#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=1164000,RESOLUTION=1280x720,FRAME-RATE=29.970,CODECS="avc1.64001f,mp4a.40.2"
v720.m3u8
#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=2598000,RESOLUTION=1920x1080,FRAME-RATE=29.970,CODECS="avc1.640028,mp4a.40.2"
v1080.m3u8
"""

BASE = "https://cdn.example/master.m3u8"


def test_parse_variants_fields():
    variants = wrapped_hls.parse_variants(MULTI_MASTER, BASE)
    assert [(v.width, v.height) for v in variants] == [
        (852, 480),
        (1280, 720),
        (1920, 1080),
    ]
    assert [v.bandwidth for v in variants] == [565000, 1164000, 2598000]
    assert variants[2].fps == "29.970"
    assert variants[2].codecs == "avc1.640028,mp4a.40.2"
    assert variants[2].url == "https://cdn.example/v1080.m3u8"


def test_variant_url_picks_best_and_respects_limit():
    # Sin límite: la mejor resolución (no la primera de la lista).
    assert wrapped_hls.variant_url(MULTI_MASTER, BASE).endswith("v1080.m3u8")
    # Con límite: la más alta que no lo supere.
    assert wrapped_hls.variant_url(MULTI_MASTER, BASE, max_height=720).endswith("v720.m3u8")
    assert wrapped_hls.variant_url(MULTI_MASTER, BASE, max_height=2000).endswith("v1080.m3u8")
    # Si ninguna cabe, la más baja disponible.
    assert wrapped_hls.variant_url(MULTI_MASTER, BASE, max_height=240).endswith("v480.m3u8")


def test_resolve_segments_uses_variant():
    texts = {
        BASE: MULTI_MASTER,
        "https://cdn.example/v720.m3u8": "#EXTM3U\n#EXTINF:2,\n720.image\n",
    }
    assert wrapped_hls.resolve_segments(BASE, texts.get, max_height=720) == [
        "https://cdn.example/720.image"
    ]
    assert wrapped_hls.resolve_segments(BASE, lambda _url: None) is None


def test_duration_and_size_estimate():
    playlist = "#EXTM3U\n#EXTINF:2.5,\na.ts\n#EXTINF:3.5,\nb.ts\n"
    assert wrapped_hls.duration_from_playlist(playlist) == 6.0
    assert wrapped_hls.duration_from_playlist("") == 0.0
    # 8000 bits/s durante 10 s = 1000 B/s * 10 s.
    assert wrapped_hls.estimate_size(8000, 10) == 10000
    assert wrapped_hls.estimate_size(0, 10) == 0
    assert wrapped_hls.estimate_size(8000, 0) == 0


def _playlists():
    master = "https://cdn.example/master.m3u8"
    variant = "https://cdn.example/index.m3u8"
    return (
        master,
        variant,
        {
            master: "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex.m3u8\n",
            variant: ("#EXTM3U\n#EXTINF:10,\nseg1.image\n#EXTINF:10,\nseg2.image\n"),
        },
    )


def test_looks_wrapped_detects_png_wrapped_ts():
    master, _variant, texts = _playlists()
    segments = {"https://cdn.example/seg1.image": _wrapped(b"\x47" + b"a" * 64)}

    assert wrapped_hls.looks_wrapped(
        master,
        get_text=texts.get,
        fetch_bytes=segments.get,
    )
    # Una imagen PNG auténtica no cuenta.
    assert not wrapped_hls.looks_wrapped(
        master,
        get_text=texts.get,
        fetch_bytes=lambda _url: PNG_WRAPPER + b"\x00" * 64,
    )


def test_looks_wrapped_detects_raw_ts_jpeg():
    master, _variant, texts = _playlists()
    raw = {"https://cdn.example/seg1.image": b"\x47\x40\x11\x10" + b"a" * 64}

    assert wrapped_hls.looks_wrapped(
        master,
        get_text=texts.get,
        fetch_bytes=raw.get,
    )


def test_download_wrapped_concatenates_raw_ts(tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": b"\x47aaa",
        "https://cdn.example/seg2.image": b"\x47bbb",
    }
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        concurrency=2,
    )

    assert ok
    assert output.read_bytes() == b"\x47aaa\x47bbb"
    assert not (tmp_path / "wrapped.ts").exists()


def test_download_wrapped_concatenates_in_order(tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    def remux(ts_path: Path, out: Path) -> None:
        out.write_bytes(ts_path.read_bytes())

    def probe_media(path: Path) -> dict:
        return {"has_video": True, "duration": 20.0, "size": path.stat().st_size}

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=remux,
        probe_media=probe_media,
        concurrency=2,
    )

    assert ok
    assert output.read_bytes() == b"\x47aaa\x47bbb"
    assert not (tmp_path / "wrapped.ts").exists()


def test_download_wrapped_prints_duration_and_estimate(tmp_path: Path, capsys):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {
            "has_video": True,
            "duration": 20,
            "size": 2,
            "width": 640,
            "height": 360,
        },
        concurrency=2,
    )

    captured = capsys.readouterr().out
    assert ok
    assert "Duración: 20s" in captured
    assert "Tamaño máximo estimado:" in captured
    assert "libre:" in captured
    assert "MP4 listo: 2 B · 20s · 640x360" in captured


def test_download_wrapped_rejects_plain_playlist(tmp_path: Path):
    master, _variant, texts = _playlists()
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=lambda _url: b"#EXTM3U\n",
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 1, "size": 1},
    )

    assert not ok
    assert not output.exists()


def test_download_wrapped_aborts_on_missing_segment(tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {"https://cdn.example/seg1.image": _wrapped(b"\x47aaa")}
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=0,
    )

    assert not ok
    assert not output.exists()


def test_download_wrapped_resumes_from_cache(tmp_path: Path):
    master, _variant, texts = _playlists()
    output = tmp_path / "salida.mp4"
    good = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }

    def first_fetch(url):
        return None if url.endswith("seg2.image") else good[url]

    kwargs = {
        "get_text": texts.get,
        "workdir": tmp_path,
        "remux": lambda ts, out: out.write_bytes(ts.read_bytes()),
        "probe_media": lambda path: {"has_video": True, "duration": 20, "size": 1},
        "retry_rounds": 0,
    }

    assert not wrapped_hls.download_wrapped(master, output, fetch_bytes=first_fetch, **kwargs)
    cache = tmp_path / ".vd-cache"
    assert any(cache.rglob("*.ts"))

    requested: list[str] = []

    def second_fetch(url):
        requested.append(url)
        return good[url]

    # La URL del proxy cambia entre ejecuciones (token nuevo), pero el vídeo
    # es el mismo: la caché debe reutilizarse igualmente.
    texts2 = {
        "https://cdn.example/master2.m3u8": (
            "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex2.m3u8\n"
        ),
        "https://cdn.example/index2.m3u8": (
            "#EXTM3U\n#EXTINF:10,\nseg1.image\n#EXTINF:10,\nseg2.image\n"
        ),
    }
    second_kwargs = {**kwargs, "get_text": texts2.get}

    assert wrapped_hls.download_wrapped(
        "https://cdn.example/master2.m3u8",
        output,
        fetch_bytes=second_fetch,
        **second_kwargs,
    )
    assert output.read_bytes() == b"\x47aaa\x47bbb"
    # El primer segmento ya estaba en caché: no se vuelve a pedir.
    assert requested == ["https://cdn.example/seg2.image"]
    assert not cache.exists()


def test_download_wrapped_retries_failed_segment(tmp_path: Path):
    master, _variant, texts = _playlists()
    output = tmp_path / "salida.mp4"
    calls = {"seg2": 0}

    def fetch(url):
        if url.endswith("seg2.image"):
            calls["seg2"] += 1
            return None if calls["seg2"] == 1 else _wrapped(b"\x47bbb")
        return _wrapped(b"\x47aaa")

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=fetch,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=1,
    )

    assert ok
    assert calls["seg2"] == 2
    assert output.read_bytes() == b"\x47aaa\x47bbb"


def test_download_wrapped_refreshes_segments(tmp_path: Path):
    master, _variant, texts = _playlists()
    output = tmp_path / "salida.mp4"
    refreshed: list[int] = []

    def fetch(url):
        if url.endswith("seg2.image"):
            return None  # token caducado
        if url.endswith("seg2-new.image"):
            return _wrapped(b"\x47bbb")
        return _wrapped(b"\x47aaa")

    def refresh():
        refreshed.append(1)
        return ["https://cdn.example/seg1.image", "https://cdn.example/seg2-new.image"]

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=fetch,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=1,
        refresh_segments=refresh,
    )

    assert ok
    assert refreshed == [1]
    assert output.read_bytes() == b"\x47aaa\x47bbb"


def _multi_playlists() -> tuple[str, dict, dict]:
    texts = {
        BASE: MULTI_MASTER,
        "https://cdn.example/v480.m3u8": "#EXTM3U\n#EXTINF:2,\n480.image\n",
        "https://cdn.example/v720.m3u8": "#EXTM3U\n#EXTINF:2,\n720.image\n",
        "https://cdn.example/v1080.m3u8": "#EXTM3U\n#EXTINF:2,\n1080.image\n",
    }
    segments = {
        "https://cdn.example/480.image": _wrapped(b"\x47low"),
        "https://cdn.example/720.image": _wrapped(b"\x47mid"),
        "https://cdn.example/1080.image": _wrapped(b"\x47best"),
    }
    return texts, segments


def _download_multi(tmp_path: Path, **kwargs) -> tuple[bool, Path]:
    texts, segments = _multi_playlists()
    output = tmp_path / "salida.mp4"
    ok = wrapped_hls.download_wrapped(
        BASE,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 2, "size": 1},
        **kwargs,
    )
    return ok, output


def test_download_wrapped_chooses_best_variant(tmp_path: Path):
    ok, output = _download_multi(tmp_path)
    assert ok
    # Debe usar 1080p (la mejor), no la primera de la lista (480p).
    assert output.read_bytes() == b"\x47best"


def test_download_wrapped_respects_max_height(tmp_path: Path):
    ok, output = _download_multi(tmp_path, max_height=720)
    assert ok
    assert output.read_bytes() == b"\x47mid"


def test_download_wrapped_rejects_output_without_video(tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(b"basura"),
        probe_media=lambda path: {"has_video": False, "duration": 0, "size": 1},
    )

    assert not ok
    assert not output.exists()


def test_download_wrapped_reports_ffmpeg_error(tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    def remux(ts_path: Path, out: Path) -> None:
        raise FFmpegError("fallo simulado")

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=remux,
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    assert not ok
    assert not output.exists()


def test_session_is_cached_per_thread(monkeypatch):
    monkeypatch.setattr(wrapped_hls, "_local", threading.local())
    mounted: list[str] = []

    class FakeSession:
        def mount(self, prefix, _adapter):
            mounted.append(prefix)

    monkeypatch.setattr(wrapped_hls.requests, "Session", FakeSession)

    first = wrapped_hls._session()
    second = wrapped_hls._session()

    assert first is second
    assert mounted == ["https://", "http://"]


def test_retry_delay_uses_retry_after_and_fallback(monkeypatch):
    monkeypatch.setattr(wrapped_hls.random, "uniform", lambda *_a: 0.0)

    class Response:
        def __init__(self, value):
            self.headers = {"Retry-After": value} if value is not None else {}

    assert wrapped_hls._retry_delay(0, Response("5")) == 5.0
    assert wrapped_hls._retry_delay(0, Response("999")) == 30.0
    assert wrapped_hls._retry_delay(0, Response("desconocido")) == 0.5
    assert wrapped_hls._retry_delay(0, Response(None)) == 0.5
    assert wrapped_hls._retry_delay(4) == 8.0


class _FetchResponse:
    def __init__(self, status_code=200, content=b"", headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _FetchSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _patch_fetch_session(monkeypatch, responses):
    session = _FetchSession(responses)
    monkeypatch.setattr(wrapped_hls, "_session", lambda: session)
    monkeypatch.setattr(wrapped_hls.random, "uniform", lambda *_a: 0.0)
    sleeps: list[float] = []
    monkeypatch.setattr(wrapped_hls.time, "sleep", sleeps.append)
    return session, sleeps


def test_default_fetch_returns_content_with_range(monkeypatch):
    response = _FetchResponse(200, b"datos")
    session, _sleeps = _patch_fetch_session(monkeypatch, [response])

    result = wrapped_hls._default_fetch(
        "https://x", headers={"A": "b"}, timeout=5, retries=3, first_bytes=4
    )

    assert result == b"datos"
    assert response.closed is True
    assert session.calls[0][1]["headers"] == {"A": "b", "Range": "bytes=0-3"}


def test_default_fetch_breaks_on_forbidden(monkeypatch):
    response = _FetchResponse(403)
    session, sleeps = _patch_fetch_session(monkeypatch, [response])

    assert wrapped_hls._default_fetch("u", headers={}, timeout=1, retries=5) is None
    assert len(session.calls) == 1
    assert response.closed is True
    assert sleeps == []


def test_default_fetch_retries_after_network_error(monkeypatch):
    session, sleeps = _patch_fetch_session(
        monkeypatch,
        [wrapped_hls.requests.RequestException("caída"), _FetchResponse(206, b"ok")],
    )

    result = wrapped_hls._default_fetch("u", headers={}, timeout=1, retries=2)

    assert result == b"ok"
    assert len(session.calls) == 2
    assert sleeps == [0.5]


def test_default_fetch_returns_none_when_empty(monkeypatch):
    session, sleeps = _patch_fetch_session(
        monkeypatch, [_FetchResponse(200, b""), _FetchResponse(200, b"")]
    )

    assert wrapped_hls._default_fetch("u", headers={}, timeout=1, retries=2) is None
    assert len(session.calls) == 2
    assert sleeps == [0.5]


def test_strip_png_wrapper_without_iend():
    assert wrapped_hls.strip_png_wrapper(PNG_WRAPPER[:-8]) == PNG_WRAPPER[:-8]


def test_parse_variants_skips_missing_uri_and_bad_bandwidth():
    text = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=abc\nv1.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=10\n#sin-uri\n"
    )

    variants = wrapped_hls.parse_variants(text, BASE)

    assert len(variants) == 1
    assert variants[0].bandwidth == 0


def test_resolve_playlist_none_branches():
    assert wrapped_hls._resolve_playlist(BASE, lambda _url: None) is None
    texts = {BASE: MULTI_MASTER}
    assert wrapped_hls._resolve_playlist(BASE, texts.get) is None
    assert wrapped_hls._resolve_playlist(BASE, lambda _url: "#EXTM3U\n#EXT-X-ENDLIST\n") is None


def test_looks_wrapped_uses_default_fetch(monkeypatch):
    master, _variant, texts = _playlists()
    calls: dict = {}

    def fake_fetch(url, *, headers, timeout, retries, first_bytes=None):
        calls.update(url=url, headers=headers, retries=retries, first_bytes=first_bytes)
        return _wrapped(b"\x47" + b"a" * 10)

    monkeypatch.setattr(wrapped_hls, "_default_fetch", fake_fetch)

    assert wrapped_hls.looks_wrapped(master, get_text=texts.get, headers={"Referer": "https://x"})
    assert calls["headers"]["Referer"] == "https://x"
    assert calls["first_bytes"] == 1024
    assert calls["retries"] == 2


def test_looks_wrapped_false_when_playlist_missing():
    assert not wrapped_hls.looks_wrapped(
        BASE, get_text=lambda _url: None, fetch_bytes=lambda _url: b"\x47"
    )


def test_default_remux_builds_ffmpeg_command(monkeypatch):
    recorded: list[list[str]] = []
    monkeypatch.setattr(wrapped_hls, "run_ffmpeg", lambda args: recorded.append(args))

    wrapped_hls._default_remux(Path("in.ts"), Path("out.mp4"))

    assert recorded[0][:4] == ["ffmpeg", "-y", "-v", "error"]
    assert "in.ts" in recorded[0]
    assert "out.mp4" in recorded[0]
    assert "+faststart" in recorded[0]


def test_prepare_cache_discards_and_replaces_manifest(tmp_path: Path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "viejo.ts").write_bytes(b"x")

    wrapped_hls._prepare_cache(cache, "v", 2, resume=False)

    assert not (cache / "viejo.ts").exists()
    manifest = cache / "manifest.json"
    assert json.loads(manifest.read_text(encoding="utf-8")) == {
        "variant": "v",
        "total": 2,
    }

    manifest.write_text("no-json", encoding="utf-8")
    wrapped_hls._prepare_cache(cache, "v", 2, resume=True)
    assert json.loads(manifest.read_text(encoding="utf-8")) == {
        "variant": "v",
        "total": 2,
    }

    manifest.write_text(json.dumps({"variant": "otro", "total": 9}), encoding="utf-8")
    wrapped_hls._prepare_cache(cache, "v", 2, resume=True)
    assert json.loads(manifest.read_text(encoding="utf-8")) == {
        "variant": "v",
        "total": 2,
    }


def test_store_segment_rejects_non_ts_and_write_errors(tmp_path: Path):
    assert not wrapped_hls._store_segment(tmp_path / "a.ts", b"junk")
    assert not (tmp_path / "a.ts").exists()

    missing = tmp_path / "no-existe" / "b.ts"
    assert not wrapped_hls._store_segment(missing, b"\x47ok")
    assert not missing.with_suffix(".part").exists()


def test_fetch_round_fills_buffer_and_catches_future_errors(tmp_path: Path):
    segments = [f"https://cdn/{index}" for index in range(5)]

    def fetch(url):
        index = int(url.rsplit("/", 1)[1])
        if index == 2:
            raise RuntimeError("boom")
        return b"\x47" + bytes([index])

    failures = wrapped_hls._fetch_round(
        range(5),
        segments=segments,
        fetch=fetch,
        cache_dir=tmp_path,
        total=5,
        completed=0,
        concurrency=1,
        progress=False,
    )

    assert failures == [2]
    for index in (0, 1, 3, 4):
        assert (tmp_path / f"{index:06d}.ts").read_bytes() == b"\x47" + bytes([index])


def test_download_wrapped_rejects_unresolvable_playlist(tmp_path: Path):
    assert not wrapped_hls.download_wrapped(
        BASE, tmp_path / "salida.mp4", get_text=lambda _url: None, workdir=tmp_path
    )


def test_download_wrapped_without_duration_or_estimate(tmp_path: Path, capsys):
    playlist = "#EXTM3U\nseg1.ts\nseg2.ts\n"
    texts = {BASE: playlist}
    segments = {
        "https://cdn.example/seg1.ts": b"\x47aaa",
        "https://cdn.example/seg2.ts": b"\x47bbb",
    }
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        BASE,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    out = capsys.readouterr().out
    assert ok
    assert output.read_bytes() == b"\x47aaa\x47bbb"
    assert "Duración:" not in out
    assert "Tamaño máximo estimado" not in out


def test_download_wrapped_handles_disk_usage_error(monkeypatch, tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    def disk_usage(_path):
        raise OSError("sin stat")

    monkeypatch.setattr(wrapped_hls.shutil, "disk_usage", disk_usage)

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    assert ok
    assert output.exists()


def test_download_wrapped_warns_when_estimate_exceeds_free(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(
        wrapped_hls.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=300 * 1024**2),
    )
    monkeypatch.setattr(wrapped_hls, "estimate_size", lambda *_a: 400 * 1024**2)

    ok, output = _download_multi(tmp_path)

    out = capsys.readouterr().out
    assert ok
    assert output.exists()
    assert "supera el espacio libre" in out


def test_download_wrapped_aborts_on_low_disk(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(
        wrapped_hls.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=100 * 1024**2),
    )

    ok, output = _download_multi(tmp_path)

    assert not ok
    assert not output.exists()
    assert "espacio libre suficiente" in capsys.readouterr().out


def _download_with_refresh(tmp_path: Path, refresh, *, retry_rounds: int = 0):
    master, _variant, texts = _playlists()
    segments = {"https://cdn.example/seg1.image": _wrapped(b"\x47aaa")}
    output = tmp_path / "salida.mp4"

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=retry_rounds,
        refresh_segments=refresh,
    )
    return ok, output


def test_download_wrapped_ignores_refresh_error(tmp_path: Path, capsys):
    def refresh():
        raise RuntimeError("token caído")

    ok, _output = _download_with_refresh(tmp_path, refresh)

    assert not ok
    assert "No se pudo refrescar la playlist: token caído" in capsys.readouterr().out


def test_download_wrapped_ignores_empty_refresh(tmp_path: Path):
    ok, _output = _download_with_refresh(tmp_path, lambda: None)

    assert not ok


def test_download_wrapped_ignores_refresh_with_other_size(tmp_path: Path, capsys):
    ok, _output = _download_with_refresh(tmp_path, lambda: ["https://cdn.example/seg1.image"])

    assert not ok
    assert "cambió de tamaño" in capsys.readouterr().out


def test_download_wrapped_clears_failures_when_segments_appear(monkeypatch, tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {"https://cdn.example/seg1.image": _wrapped(b"\x47aaa")}
    output = tmp_path / "salida.mp4"

    def fake_round(indices, *, cache_dir, **_kwargs):
        wrapped_hls._store_segment(wrapped_hls._segment_path(cache_dir, 1), _wrapped(b"\x47bbb"))
        return [1]

    monkeypatch.setattr(wrapped_hls, "_fetch_round", fake_round)

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=1,
    )

    assert ok
    assert output.read_bytes() == b"\x47aaa\x47bbb"


def test_download_wrapped_waits_between_retry_rounds(monkeypatch, tmp_path: Path):
    master, _variant, texts = _playlists()
    segments = {"https://cdn.example/seg1.image": _wrapped(b"\x47aaa")}
    output = tmp_path / "salida.mp4"
    sleeps: list[float] = []

    monkeypatch.setattr(wrapped_hls, "_fetch_round", lambda *_a, **_k: [1])
    monkeypatch.setattr(wrapped_hls.time, "sleep", sleeps.append)

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
        retry_rounds=2,
    )

    assert not ok
    assert sleeps == [0.5]


def test_download_wrapped_reports_concat_error(monkeypatch, tmp_path: Path, capsys):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    def fail_concat(*_args, **_kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(wrapped_hls, "_concat_segments", fail_concat)

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    assert not ok
    assert not output.exists()
    assert "No se pudieron unir" in capsys.readouterr().out


def test_download_wrapped_reports_invalid_probe(monkeypatch, tmp_path: Path, capsys):
    master, _variant, texts = _playlists()
    segments = {
        "https://cdn.example/seg1.image": _wrapped(b"\x47aaa"),
        "https://cdn.example/seg2.image": _wrapped(b"\x47bbb"),
    }
    output = tmp_path / "salida.mp4"

    def probe(_path):
        raise RuntimeError("ffprobe roto")

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=segments.get,
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=probe,
    )

    assert not ok
    assert not output.exists()
    assert not (tmp_path / "wrapped.ts").exists()
    assert "no es válido" in capsys.readouterr().out


def test_download_wrapped_tolerates_cache_root_cleanup_error(tmp_path: Path):
    cache_root = tmp_path / ".vd-cache"
    cache_root.mkdir()
    (cache_root / "keep.txt").write_text("x", encoding="utf-8")

    ok, output = _download_multi(tmp_path)

    assert ok
    assert output.exists()
    assert (cache_root / "keep.txt").exists()


def test_download_wrapped_keeps_cache_when_first_segment_invalid(tmp_path: Path):
    master, _variant, texts = _playlists()
    output = tmp_path / "salida.mp4"
    chosen = wrapped_hls.parse_variants(texts[master], master)[0]
    cache_dir = tmp_path / ".vd-cache" / wrapped_hls._cache_key(output, chosen, None, 2)
    cache_dir.mkdir(parents=True)
    (cache_dir / "manifest.json").write_text(
        json.dumps({"variant": f"{chosen.height or ''}:{chosen.bandwidth}", "total": 2}),
        encoding="utf-8",
    )
    wrapped_hls._store_segment(wrapped_hls._segment_path(cache_dir, 1), _wrapped(b"\x47bbb"))

    ok = wrapped_hls.download_wrapped(
        master,
        output,
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=lambda _url: b"no es ts",
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    assert not ok
    assert cache_dir.exists()
    assert (cache_dir / "000001.ts").exists()


def test_download_wrapped_aborts_when_first_segment_cannot_be_stored(monkeypatch, tmp_path: Path):
    master, _variant, texts = _playlists()
    monkeypatch.setattr(wrapped_hls, "_store_segment", lambda *_a, **_k: False)

    ok = wrapped_hls.download_wrapped(
        master,
        tmp_path / "salida.mp4",
        get_text=texts.get,
        workdir=tmp_path,
        fetch_bytes=lambda _url: _wrapped(b"\x47aaa"),
        remux=lambda ts, out: out.write_bytes(ts.read_bytes()),
        probe_media=lambda path: {"has_video": True, "duration": 20, "size": 1},
    )

    assert not ok
