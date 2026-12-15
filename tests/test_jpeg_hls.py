import sys
import types
from pathlib import Path

import pytest

from vd import jobs
from vd.sites import jpeg_hls_provider as jpeg

PAGE_URL = "https://video.example.com/watch/123"
PAGE_HTML = (
    "<html><head>"
    "<title>MUDR-159 Demo</title>"
    '<meta property="og:title" content="MUDR-159 Demo">'
    "</head><body>"
    "<script>source='https://cdn.example.com/uuid/playlist.m3u8';"
    "source842='https://cdn.example.com/uuid/720p/video.m3u8';"
    "source1280='https://cdn.example.com/uuid/720p/video.m3u8';</script>"
    "<script>var segmentPattern='video0.jpeg';</script>"
    "<div>challenge-platform</div>"
    "</body></html>"
)
MASTER = (
    "#EXTM3U\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=1417158,RESOLUTION=640x360\n360p/video.m3u8\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=2444882,RESOLUTION=854x480\n480p/video.m3u8\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=4743459,RESOLUTION=1280x720\n720p/video.m3u8\n"
)


def test_can_handle_requires_image_segments():
    assert jpeg.can_handle(PAGE_URL, PAGE_HTML)
    assert jpeg.can_handle(
        PAGE_URL,
        "<script>source='https://cdn.example.com/x.m3u8';</script>"
        "<img src='https://cdn.example.com/seg.jpeg'>",
    )
    assert jpeg.can_handle(
        PAGE_URL,
        "<script>source='https://cdn.example.com/x.m3u8';</script>"
        "<img src='https://cdn.example.com/seg.png'>",
    )
    cloudflare_only = (
        "<script>source='https://cdn.example.com/x.m3u8';</script><div>challenge-platform</div>"
    )
    static_images = (
        "<script>source='https://cdn.example.com/x.m3u8';</script>"
        "<link rel='icon' href='/favicon.png'>"
        "<img src='https://abs.example.com/emoji/v2/72x72/1f600.png'>"
        "<div>challenge-platform</div>"
    )
    assert not jpeg.can_handle(PAGE_URL, cloudflare_only)
    assert not jpeg.can_handle(PAGE_URL, static_images)
    assert not jpeg.can_handle(PAGE_URL, "<html>nada</html>")
    assert not jpeg.can_handle(PAGE_URL, None)


def test_extract_title_from_og_title():
    assert jpeg.extract_title(PAGE_HTML) == "MUDR-159 Demo"


def test_extract_sources_prefers_master_and_dedupes():
    sources = jpeg.extract_sources(PAGE_HTML)
    assert sources == [
        "https://cdn.example.com/uuid/playlist.m3u8",
        "https://cdn.example.com/uuid/720p/video.m3u8",
    ]


def test_http_get_reports_missing_dependency(monkeypatch):
    def boom():
        raise RuntimeError(jpeg.MISSING_DEPENDENCY)

    monkeypatch.setattr(jpeg, "_client", boom)
    with pytest.raises(RuntimeError):
        jpeg.http_get(PAGE_URL)


def _fake_get(extra: dict | None = None):
    responses = {
        PAGE_URL: PAGE_HTML,
        "https://cdn.example.com/uuid/playlist.m3u8": MASTER,
    }
    responses.update(extra or {})

    def fake_get(url, *, timeout=30, referer=None):
        return responses.get(url)

    return fake_get


def test_download_uses_wrapped_downloader(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *a, **k: True)

    calls: dict = {}

    def fake_wrapped(url, output, **kwargs):
        calls["url"] = url
        calls["headers"] = kwargs["headers"]
        calls["max_height"] = kwargs["max_height"]
        calls["get_text"] = kwargs["get_text"]
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)
    recorded: dict = {}
    monkeypatch.setattr(jpeg, "record_download", lambda **kwargs: recorded.update(kwargs))

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False)

    assert code == 0
    assert recorded["site"] == "jpeg-hls"
    assert recorded["title"] == "MUDR-159 Demo"
    assert recorded["path"] == tmp_path / "MUDR-159 Demo.mp4"
    assert calls["url"] == "https://cdn.example.com/uuid/playlist.m3u8"
    assert calls["headers"]["Referer"] == PAGE_URL
    assert calls["headers"]["Origin"] == "https://video.example.com"
    assert calls["max_height"] is None
    # El getter de playlists debe mandar el Referer de la página.
    assert calls["get_text"]("https://cdn.example.com/uuid/playlist.m3u8") == MASTER
    assert (tmp_path / "MUDR-159 Demo.mp4").exists()

    expected = (tmp_path / "MUDR-159 Demo.mp4").resolve()
    out = capsys.readouterr().out
    line = next(line for line in out.splitlines() if line.startswith("Archivo guardado:"))
    assert line == f"Archivo guardado: {expected}"

    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="jpeg-hls", kind="download", command=[])
    try:
        manager._handle_line(job, line)
        assert job.result_path == str(expected)
    finally:
        manager.shutdown()


def test_download_refreshes_expired_token(monkeypatch, tmp_path: Path):
    media = "https://cdn.example.com/uuid/720p/video.m3u8"
    monkeypatch.setattr(
        jpeg,
        "http_get",
        _fake_get({media: "#EXTM3U\n#EXTINF:4,\nvideo0.jpeg\n"}),
    )
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *a, **k: True)

    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False)

    assert code == 0
    refresh = captured["refresh_segments"]
    assert callable(refresh)
    assert refresh() == ["https://cdn.example.com/uuid/720p/video0.jpeg"]


def test_download_list_formats_prints_variants(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "download_wrapped", lambda *a, **k: pytest.fail("no debe descargar"))

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False, list_formats=True)

    out = capsys.readouterr().out
    assert code == 0
    assert "640x360" in out
    assert "854x480" in out
    assert "1280x720" in out
    assert "se descargaría: 1280x720" in out


def test_download_passes_height_and_prompts(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *a, **k: True)

    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)

    class _TTY:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(jpeg.sys, "stdin", _TTY())
    monkeypatch.setattr("builtins.input", lambda *a: "2")

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=True)

    out = capsys.readouterr().out
    assert code == 0
    assert "1280x720" in out and "854x480" in out
    # Orden mostrado: 720, 480, 360; la opción 2 es 480p.
    assert captured["max_height"] == 480
    assert "Resolución seleccionada: 480p" in out


class _Response:
    def __init__(self, status_code: int = 200, text: str = ""):
        self.status_code = status_code
        self.text = text
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _Client:
    def __init__(self, response):
        self.response = response
        self.calls: list[tuple] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_client_creates_session_once_with_chrome_fingerprint(monkeypatch):
    created: list[dict] = []

    class Session:
        def __init__(self, **kwargs):
            created.append(kwargs)

    fake_module = types.ModuleType("curl_cffi")
    fake_module.requests = types.SimpleNamespace(Session=Session)
    monkeypatch.setitem(sys.modules, "curl_cffi", fake_module)
    monkeypatch.setattr(jpeg, "_session", None)

    first = jpeg._client()
    second = jpeg._client()

    assert first is second
    assert created == [{"impersonate": "chrome"}]


def test_http_get_returns_text_and_closes(monkeypatch):
    response = _Response(200, "<html>ok</html>")
    client = _Client(response)
    monkeypatch.setattr(jpeg, "_client", lambda: client)

    assert jpeg.http_get(PAGE_URL) == "<html>ok</html>"
    assert response.closed is True
    assert client.calls[0][1]["headers"]["Referer"] == "https://video.example.com"
    assert client.calls[0][1]["timeout"] == 30


def test_http_get_non_200_and_network_error(monkeypatch):
    response = _Response(503)
    monkeypatch.setattr(jpeg, "_client", lambda: _Client(response))

    assert jpeg.http_get(PAGE_URL) is None
    assert response.closed is True

    monkeypatch.setattr(jpeg, "_client", lambda: _Client(ValueError("sin conexión")))
    assert jpeg.http_get(PAGE_URL) is None


def test_extract_title_fallbacks():
    assert jpeg.extract_title("") == "video"
    assert jpeg.extract_title("<title>Solo título</title>") == "Solo título"
    html = '<meta property="og:title" content=""><title>Real</title>'
    assert jpeg.extract_title(html) == "Real"


def test_extract_sources_unpacks_escapes_and_dedupes(monkeypatch):
    packed = (
        "source='https:\\/\\/cdn.example\\/v\\/playlist.m3u8?a=1&amp;b=2';"
        "source480='https:\\/\\/cdn.example\\/v\\/480.m3u8'"
    )
    monkeypatch.setattr(jpeg, "unpack_packed_js", lambda _html: packed)

    assert jpeg.extract_sources("js empaquetado") == [
        "https://cdn.example/v/playlist.m3u8?a=1&b=2",
        "https://cdn.example/v/480.m3u8",
    ]


def test_extract_sources_without_absolute_urls(monkeypatch):
    monkeypatch.setattr(jpeg, "unpack_packed_js", lambda _html: "")

    assert jpeg.extract_sources("") == []
    assert jpeg.extract_sources("source='//cdn.example/x.m3u8'") == []


def test_extract_sources_strips_trailing_punctuation(monkeypatch):
    monkeypatch.setattr(jpeg, "unpack_packed_js", lambda _html: "")

    sources = jpeg.extract_sources("source='https://cdn.example/x.m3u8,;'")

    assert sources == ["https://cdn.example/x.m3u8"]


def test_print_formats_skips_unreadable_and_single_quality(monkeypatch, capsys):
    texts = {"s2": "#EXTM3U\n#EXTINF:1,\nseg.ts\n"}
    monkeypatch.setattr(jpeg, "http_get", lambda url, **_k: texts.get(url))

    jpeg._print_formats(["s1", "s2"], page_url=PAGE_URL)

    assert "una sola calidad" in capsys.readouterr().out


def test_print_formats_without_any_playlist(monkeypatch, capsys):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: None)

    jpeg._print_formats(["s1"], page_url=PAGE_URL)

    assert "No se pudo leer la playlist" in capsys.readouterr().out


def test_prompt_height_scans_sources(monkeypatch):
    texts = {"s2": MASTER}
    monkeypatch.setattr(jpeg, "http_get", lambda url, **_k: texts.get(url))
    monkeypatch.setattr(jpeg, "prompt_variant_height", lambda _variants: 480)

    assert jpeg._prompt_height(["s1", "s2"], page_url=PAGE_URL) == 480


def test_prompt_height_without_variants(monkeypatch):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: None)
    monkeypatch.setattr(jpeg, "prompt_variant_height", lambda _v: pytest.fail("no debe preguntar"))

    assert jpeg._prompt_height(["s1"], page_url=PAGE_URL) is None


def test_resolve_segments_tries_next_source(monkeypatch):
    media = "https://cdn.example.com/uuid/720p/video.m3u8"
    texts = {media: "#EXTM3U\n#EXTINF:4,\nvideo0.jpeg\n"}
    monkeypatch.setattr(jpeg, "http_get", lambda url, **_k: texts.get(url))

    segments = jpeg._resolve_segments(
        ["https://dead.example/x.m3u8", media], page_url=PAGE_URL, height=720
    )

    assert segments == ["https://cdn.example.com/uuid/720p/video0.jpeg"]


def test_resolve_segments_all_fail(monkeypatch):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: None)

    assert jpeg._resolve_segments(["s1"], page_url=PAGE_URL, height=None) is None


def test_download_reports_missing_dependency(monkeypatch, tmp_path: Path, capsys):
    def boom(*_args, **_kwargs):
        raise RuntimeError(jpeg.MISSING_DEPENDENCY)

    monkeypatch.setattr(jpeg, "http_get", boom)

    assert jpeg.download(PAGE_URL, downloads_dir=tmp_path) == 1
    assert "curl_cffi" in capsys.readouterr().out


def test_download_reports_blocked_page(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: None)

    assert jpeg.download(PAGE_URL, downloads_dir=tmp_path) == 1
    assert "Cloudflare" in capsys.readouterr().out


def test_download_without_sources(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: "<html><title>x</title></html>")

    assert jpeg.download(PAGE_URL, downloads_dir=tmp_path) == 1
    assert "No se encontró" in capsys.readouterr().out


def test_download_rejects_non_wrapped_source(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *_a, **_k: False)

    assert jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False) == 1
    assert "no parece" in capsys.readouterr().out


def test_download_reports_wrapped_failure(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *_a, **_k: True)
    monkeypatch.setattr(jpeg, "download_wrapped", lambda *_a, **_k: False)

    assert jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False) == 1


def test_download_interactive_without_selected_height(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *_a, **_k: True)
    monkeypatch.setattr(jpeg, "_prompt_height", lambda *_a, **_k: 0)

    class _TTY:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(jpeg.sys, "stdin", _TTY())
    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=True)

    assert code == 0
    assert captured["max_height"] == 0
    assert "Resolución seleccionada" not in capsys.readouterr().out


def _refresh_after_first_page(next_page: str):
    calls = {"page": 0}

    def fake_get(url, **_kwargs):
        if url == PAGE_URL:
            calls["page"] += 1
            return PAGE_HTML if calls["page"] == 1 else next_page
        return MASTER

    return fake_get


def test_download_refresh_returns_none_without_page(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(jpeg, "http_get", _refresh_after_first_page(""))
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *_a, **_k: True)
    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False)

    assert code == 0
    assert captured["refresh_segments"]() is None


def test_download_refresh_returns_none_without_sources(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        jpeg, "http_get", _refresh_after_first_page("<html><title>x</title></html>")
    )
    monkeypatch.setattr(jpeg, "looks_wrapped", lambda *_a, **_k: True)
    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(jpeg, "download_wrapped", fake_wrapped)

    code = jpeg.download(PAGE_URL, downloads_dir=tmp_path, interactive=False)

    assert code == 0
    assert captured["refresh_segments"]() is None


def test_probe_returns_title_source_and_variants(monkeypatch):
    monkeypatch.setattr(jpeg, "http_get", _fake_get())

    data = jpeg.probe(PAGE_URL)

    assert data["site"] == "jpeg-hls"
    assert data["url"] == PAGE_URL
    assert data["title"] == "MUDR-159 Demo"
    assert data["source"] == "https://cdn.example.com/uuid/playlist.m3u8"
    assert [fmt["height"] for fmt in data["formats"]] == [360, 480, 720]
    assert data["formats"][2]["url"].endswith("720p/video.m3u8")


def test_probe_accepts_single_quality_playlist(monkeypatch):
    media = "https://cdn.example.com/uuid/playlist.m3u8"
    texts = {
        PAGE_URL: PAGE_HTML,
        media: "#EXTM3U\n#EXTINF:2,\nseg.jpeg\n",
    }
    monkeypatch.setattr(jpeg, "http_get", lambda url, **_k: texts.get(url))

    data = jpeg.probe(PAGE_URL)

    assert data["formats"] == []
    assert data["duration"] == 0.0


def test_probe_reports_blocked_page(monkeypatch):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: None)

    with pytest.raises(RuntimeError, match="Cloudflare"):
        jpeg.probe(PAGE_URL)


def test_probe_reports_missing_sources(monkeypatch):
    monkeypatch.setattr(jpeg, "http_get", lambda *_a, **_k: "<html><title>x</title></html>")

    with pytest.raises(RuntimeError, match="lista HLS"):
        jpeg.probe(PAGE_URL)


def test_probe_reports_unreadable_playlist(monkeypatch):
    monkeypatch.setattr(
        jpeg,
        "http_get",
        lambda url, **_k: PAGE_HTML if url == PAGE_URL else None,
    )

    with pytest.raises(RuntimeError, match="No se pudo leer"):
        jpeg.probe(PAGE_URL)
