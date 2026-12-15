import base64
import types
from pathlib import Path

import pytest

from vd import jobs
from vd.sites import wrapped_hls_provider as wrapped
from vd.util import ToolError


def test_can_handle_detects_obfuscated_embeds():
    encoded = base64.b64encode(b"https://embed.example.com/1").decode()
    html = f'<a data-name="Servidor" data-embed="{encoded}">x</a>'
    assert wrapped.can_handle("https://video.example.com/video/123", html)
    assert wrapped.can_handle(
        "https://video.example.com/video/123",
        '<script>"hls4": "https://cdn.example.com/master.m3u8"</script>',
    )
    assert wrapped.can_handle(
        "https://video.example.com/video/123",
        '<iframe src="javascript:void(0)"></iframe>',
    )
    assert not wrapped.can_handle("https://video.example.com/video/123", None)
    assert not wrapped.can_handle("https://video.example.com/video/123", "<html>nada</html>")


@pytest.mark.parametrize(
    ("number", "expected"),
    [(0, "0"), (1, "1"), (9, "9"), (10, "a"), (35, "z"), (36, "10"), (1295, "zz"), (1296, "100")],
)
def test_to_base36(number, expected):
    assert wrapped.to_base36(number) == expected


@pytest.mark.parametrize(
    ("number", "radix", "expected"),
    [
        (0, 36, "0"),
        (35, 36, "z"),
        (36, 36, "10"),
        (61, 62, "Z"),
        (36, 62, "A"),
        (62, 62, "10"),
    ],
)
def test_packer_token(number, radix, expected):
    assert wrapped.packer_token(number, radix) == expected


def test_decode_embed():
    encoded = base64.b64encode(b"https://embed.example.com/e/abc").decode()
    assert wrapped.decode_embed(encoded) == "https://embed.example.com/e/abc"
    assert wrapped.decode_embed("https://plano.example.com/e/1") == "https://plano.example.com/e/1"
    assert wrapped.decode_embed("no-es-base64-valido-%%%") is None


def test_extract_embeds_reads_name_from_same_tag():
    encoded = base64.b64encode(b"https://embed.example.com/1").decode()
    html = (
        f'<div><a data-name="Servidor" data-embed="{encoded}">x</a></div>'
        f'<div><a data-embed="{base64.b64encode(b"https://embed.example.com/2").decode()}">y</a></div>'
    )
    embeds = wrapped.extract_embeds(html)
    assert embeds == [
        ("Servidor", "https://embed.example.com/1"),
        ("Servidor 2", "https://embed.example.com/2"),
    ]


def test_find_media_urls_unescapes_and_filters():
    html = (
        '{"file":"https:\\/\\/cdn.example.com\\/v\\/uno.m3u8?token=1&amp;x=2"},'
        '"https://cdn.example.com/v/dos.mp4" '
        '"https://cdn.example.com/thumb.png" '
        '"https://cdn.example.com/preview.mp4" '
        '"https://cdn.example.com/v/uno.m3u8?token=1&x=2"'
    )
    urls = wrapped.find_media_urls(html)
    assert urls == [
        "https://cdn.example.com/v/uno.m3u8?token=1&x=2",
        "https://cdn.example.com/v/dos.mp4",
    ]


def test_find_media_urls_ignores_analytics_with_mp4_in_query():
    html = (
        '"https://www.google-analytics.com/g/collect?v=2&dt=mimk-058_video_demo.mp4"'
        '"https://mc.yandex.ru/watch/1?page-url=https%3A%2F%2Fx%2Fmimk.mp4"'
        '"https://proxy.example.com/stream/x/index-v1-a1.m3u8"'
    )
    assert wrapped.find_media_urls(html) == ["https://proxy.example.com/stream/x/index-v1-a1.m3u8"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://cdn/v/master.m3u8", True),
        ("https://cdn/v/master.m3u8?token=1", True),
        ("https://cdn/v/video.mp4", True),
        ("https://cdn/v/video.MP4", True),
        ("https://www.google-analytics.com/g/collect?dt=x.mp4", False),
        ("https://cdn/v/page.html", False),
    ],
)
def test_media_path_ok(url, expected):
    assert wrapped._media_path_ok(url) is expected


def test_unpack_packed_js():
    dictionary = "https://cdn.example.com/v/video.m3u8|fallback"
    html = (
        "eval(function(p,a,c,k,e,d){e=function(c){return c};"
        "return p}( '0.1', 36, 2, '" + dictionary + "'.split('|'), 0, {}))"
    )
    unpacked = wrapped.unpack_packed_js(html)
    assert "https://cdn.example.com/v/video.m3u8" in unpacked
    assert wrapped.find_media_urls(unpacked)[0] == "https://cdn.example.com/v/video.m3u8"


def test_unpack_packed_js_ignores_plain_html():
    assert wrapped.unpack_packed_js("<html>nada</html>") == ""


def test_unpack_packed_js_with_radix_62():
    url = "https://cdn.example.com/v/radix62.m3u8"
    dictionary = "|".join([url] + ["x"] * 36)
    html = f"eval(function(p,a,c,k,e,d){{}}( '0', 62, 37, '{dictionary}'.split('|'), 0, {{}}))"
    unpacked = wrapped.unpack_packed_js(html)
    assert url in unpacked


def test_extract_title():
    assert wrapped.extract_title("<title>Mi Vídeo</title>") == "Mi Vídeo"
    assert wrapped.extract_title("<title>Otro | sitio</title>") == "Otro | sitio"
    assert wrapped.extract_title("<title>Otro</title>") == "Otro"
    assert wrapped.extract_title("<html></html>") == "video"


def test_server_names_and_filter():
    sources = [
        ("Proxy", "https://proxy.example.com/e/1", "https://cdn.a/x.m3u8", None),
        ("Proxy", "https://proxy.example.com/e/1", "https://cdn.b/y.m3u8", None),
        ("CDN", "https://cdn.example.com/v/2", "https://cdn.c/z.m3u8", None),
    ]
    assert wrapped._server_names(sources) == ["Proxy", "CDN"]

    assert len(wrapped._filter_sources(sources, "proxy")) == 2
    assert len(wrapped._filter_sources(sources, "PROXY")) == 2
    # "cdn" aparece en el nombre CDN y en los hosts de los segmentos.
    assert len(wrapped._filter_sources(sources, "cdn")) == 3
    assert len(wrapped._filter_sources(sources, "cdn.example.com")) == 1
    assert wrapped._filter_sources(sources, "noexiste") == []


def test_rank_sources():
    sources = [
        ("Google", "https://embed/1", "https://googleusercontent.com/a.m3u8", None),
        ("Normal", "https://embed/2", "https://cdn.example.com/x.m3u8", None),
        ("Servidor", "https://embed.example.net/e/3", "https://cdn.other.com/y.m3u8", None),
        ("Directo", "https://embed/4", "https://cdn.example.com/z.mp4", None),
        ("Duplicado", "https://embed/5", "https://cdn.example.com/x.m3u8", None),
    ]
    ranked = wrapped._rank_sources(sources)
    urls = [item[2] for item in ranked]

    assert urls == [
        "https://cdn.example.com/z.mp4",
        "https://cdn.example.com/x.m3u8",
        "https://cdn.other.com/y.m3u8",
        "https://googleusercontent.com/a.m3u8",
    ]
    assert len(urls) == 4  # el duplicado se elimina


def test_rank_sources_prefers_same_host_media():
    sources = [
        ("Proxy", "https://proxy.example.com/e/1", "https://proxy.example.com/x.m3u8", None),
        ("CDN", "https://cdn.example.com/v/2", "https://cdn.example.com/z.m3u8", None),
        ("Otra", "https://embed/1", "https://cdn.example.com/directo.m3u8", None),
    ]

    ranked = wrapped._rank_sources(sources)

    assert [item[0] for item in ranked] == ["Proxy", "CDN", "Otra"]


def test_slideshow_playlist_checks_segment_content(monkeypatch):
    master = "https://cdn.example/master.m3u8"
    variant = "https://cdn.example/index.m3u8"
    playlists = {
        master: "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex.m3u8",
        variant: "#EXTM3U\n#EXTINF:2,\nseg1.image\n",
    }

    def fake_get(url, *, timeout=30):
        return playlists.get(url)

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "_segment_kind", lambda url, **kw: "image")
    assert wrapped.is_slideshow_playlist(master)

    # Un TS envuelto en PNG parece imagen por cabeceras, pero es vídeo.
    monkeypatch.setattr(wrapped, "_segment_kind", lambda url, **kw: "video")
    assert not wrapped.is_slideshow_playlist(master)


def test_extract_player_sources_resolves_and_orders():
    js = (
        'var links={"hls2":"https://cdn.a/master.m3u8",'
        '"hls4":"/stream/x/master.m3u8",'
        '"hls3":"https://cdn.b/master.txt"};'
    )
    assert wrapped.extract_player_sources(js, "https://proxy.example.com/e/1") == [
        "https://proxy.example.com/stream/x/master.m3u8",
        "https://cdn.b/master.txt",
        "https://cdn.a/master.m3u8",
    ]
    assert wrapped.extract_player_sources("", "https://proxy.example.com/e/1") == []
    assert wrapped.extract_player_sources("nada", "https://proxy.example.com/e/1") == []


def test_download_orchestration_uses_headers_and_cookies(monkeypatch, tmp_path: Path, capsys):
    embed_url = "https://embed.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Vídeo de prueba</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    embed_page = 'var file="https://cdn.example.com/v/video.m3u8?token=abc";'

    def fake_get(url, *, timeout=30):
        return page if "video.example.com" in url else embed_page

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *a, **k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: False)

    captured: dict = {}

    def fake_download(media_url, config):
        captured["url"] = media_url
        captured["config"] = config
        return True

    monkeypatch.setattr(wrapped, "download_media", fake_download)
    monkeypatch.setattr(wrapped, "embed_if_supported", lambda *a, **k: True)
    recorded: dict = {}
    monkeypatch.setattr(wrapped, "record_download", lambda **kwargs: recorded.update(kwargs))

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    code = wrapped.download(
        "https://video.example.com/video/1/ejemplo/",
        cookiefile=cookie_file,
        downloads_dir=tmp_path,
        embed_tags=True,
    )

    assert code == 0
    assert recorded["site"] == "wrapped-hls"
    assert recorded["title"] == "Vídeo de prueba"
    assert recorded["embed_tags"] is True
    assert captured["url"] == "https://cdn.example.com/v/video.m3u8?token=abc"
    assert captured["config"]["http_headers"]["Referer"].startswith("https://video.example.com/")
    assert captured["config"]["cookiefile"] == str(cookie_file)
    assert captured["config"]["hls_use_mpegts"] is True
    assert captured["config"]["outtmpl"] == "Vídeo de prueba.%(ext)s"

    expected = (tmp_path / "Vídeo de prueba.mp4").resolve()
    out = capsys.readouterr().out
    line = next(line for line in out.splitlines() if line.startswith("Archivo guardado:"))
    assert line == f"Archivo guardado: {expected}"

    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="wrapped-hls", kind="download", command=[])
    try:
        manager._handle_line(job, line)
        assert job.result_path == str(expected)
    finally:
        manager.shutdown()


def test_download_avoids_overwriting_existing_file(monkeypatch, tmp_path: Path):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var file="https://cdn.example.com/v/video.m3u8";'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)

    captured: dict = {}

    def fake_download(media_url, config):
        captured["config"] = config
        return True

    monkeypatch.setattr(wrapped, "download_media", fake_download)
    (tmp_path / "Demo.mp4").write_bytes(b"viejo")

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
    )

    assert code == 0
    assert captured["config"]["outtmpl"] == "Demo (1).%(ext)s"


def test_download_prefers_requested_server(monkeypatch, tmp_path: Path):
    page = (
        "<title>Demo</title>"
        f'<a data-name="Proxy" data-embed="{base64.b64encode(b"https://proxy.example.com/e/1").decode()}">x</a>'
        f'<a data-name="CDN" data-embed="{base64.b64encode(b"https://cdn.example.com/v/2").decode()}">y</a>'
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://cdn.cloud/v/cloud.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.my/v/cloudz.m3u8"',
    }

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        return embeds.get(url, "")

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *a, **k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: False)

    seen: list[str] = []
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: seen.append(media) or True)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert seen == ["https://cdn.cloud/v/cloud.m3u8"]


def test_download_prefers_same_host_source(monkeypatch, tmp_path: Path):
    # En la página aparecen al revés: el orden debe imponerlo el ranking.
    page = _embed_page(
        ("CDN", "https://cdn.example.com/v/2"),
        ("Proxy", "https://proxy.example.com/e/1"),
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://proxy.example.com/stream/cloud.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.my/cloudz.m3u8"',
    }
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embeds.get(url, ""),
    )
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *_a, **_k: pytest.fail("no debe abrir el navegador si el proxy responde"),
    )

    seen: list[str] = []

    def fake_download(media, config):
        seen.append(media)
        return media == "https://cdn.my/cloudz.m3u8"

    monkeypatch.setattr(wrapped, "download_media", fake_download)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
    )

    assert code == 0
    assert seen == [
        "https://proxy.example.com/stream/cloud.m3u8",
        "https://cdn.my/cloudz.m3u8",
    ]


def test_download_skips_browser_for_secondary_servers(monkeypatch, tmp_path: Path):
    # Dood no expone URL directa; no debe abrir Chromium si Proxy responde.
    page = _embed_page(
        ("Dood", "https://dooood.com/e/1"),
        ("Proxy", "https://proxy.example.com/e/2"),
    )
    embeds = {
        "https://proxy.example.com/e/2": 'f="https://cdn.cloud/v/cloud.m3u8"',
    }
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embeds.get(url, ""),
    )
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *_a, **_k: pytest.fail("no debe abrir el navegador para un servidor secundario"),
    )

    seen: list[str] = []
    monkeypatch.setattr(
        wrapped,
        "download_media",
        lambda media, config: seen.append(media) or True,
    )

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
    )

    assert code == 0
    assert seen == ["https://cdn.cloud/v/cloud.m3u8"]


def test_download_falls_back_to_all_sources_in_auto_mode(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(
        ("Dood", "https://dooood.com/e/1"),
        ("Lulustream", "https://lulustream.fit/e/2"),
    )

    def fake_get(url, **_k):
        return page if "video.example.com" in url else 'f="https://cdn.other/v.m3u8"'

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *_a, **_k: pytest.fail("no debe abrir el navegador si hay URLs directas"),
    )
    seen: list[str] = []
    monkeypatch.setattr(
        wrapped,
        "download_media",
        lambda media, config: seen.append(media) or True,
    )

    code = wrapped.download(
        "https://video.example.com/video/1/", downloads_dir=tmp_path, interactive=False
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "Modo automático" in out
    assert seen == ["https://cdn.other/v.m3u8"]


def test_download_uses_secondary_when_requested(monkeypatch, tmp_path: Path):
    page = _embed_page(("Dood", "https://dooood.com/e/1"))
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else 'f="https://cdn.other/v.m3u8"',
    )
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    seen: list[str] = []
    monkeypatch.setattr(
        wrapped,
        "download_media",
        lambda media, config: seen.append(media) or True,
    )

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="dood",
    )

    assert code == 0
    assert seen == ["https://cdn.other/v.m3u8"]


def test_download_refreshes_with_browser_when_direct_url_fails(monkeypatch, tmp_path: Path):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    stale = "https://cdn.stale/v/viejo.m3u8"
    fresh = "https://proxy.example.com/stream/x/index-v1-a1.m3u8"

    def fake_get(url, *, timeout=30):
        return page if "video.example.com" in url else f'f="{stale}"'

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *a, **k: False)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: False)

    fresh_cookies = tmp_path / "embed_cookies.txt"
    fresh_cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    captures: list[str] = []

    def fake_capture(embed, workdir, *, cookie_file=None, **kwargs):
        captures.append(embed)
        return [stale, fresh], fresh_cookies

    monkeypatch.setattr(wrapped, "capture_media_with_browser", fake_capture)

    attempts: list[tuple[str, dict]] = []

    def fake_download(media_url, config):
        attempts.append((media_url, config))
        return media_url == fresh

    monkeypatch.setattr(wrapped, "download_media", fake_download)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert captures == [embed_url]  # solo se abre el navegador una vez
    assert [url for url, _ in attempts] == [stale, fresh]  # el fresco primero
    fresh_config = attempts[1][1]
    assert fresh_config["http_headers"]["Referer"] == embed_url
    assert fresh_config["cookiefile"] == str(fresh_cookies)


def test_download_uses_player_source_without_browser(monkeypatch, tmp_path: Path):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8","hls2":"https://cdn.a/master.m3u8"};'

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        if url == embed_url:
            return embed_html
        return None

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *a, **k: False)
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *a, **k: pytest.fail("no debería abrir el navegador"),
    )

    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        wrapped,
        "download_media",
        lambda media, config: seen.append((media, config)) or True,
    )

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert [url for url, _ in seen] == ["https://proxy.example.com/stream/x/master.m3u8"]
    headers = seen[0][1]["http_headers"]
    assert headers["Referer"] == embed_url
    assert headers["Origin"] == "https://proxy.example.com"


def test_download_server_skips_other_embeds(monkeypatch, tmp_path: Path):
    good = "https://proxy.example.com/e/1"
    other = "https://streambeast.upn.one/e/2"
    page = (
        "<title>Demo</title>"
        f'<a data-name="Proxy" data-embed="{base64.b64encode(good.encode()).decode()}">x</a>'
        f'<a data-name="Upnshare" data-embed="{base64.b64encode(other.encode()).decode()}">y</a>'
    )

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        if url == good:
            return 'var links={"hls4":"/stream/x/master.m3u8"};'
        return None  # upnshare no tiene URL directa

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *a, **k: False)
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *a, **k: pytest.fail("no debe abrir el navegador para otro servidor"),
    )

    seen: list[str] = []
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: seen.append(media) or True)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert seen == ["https://proxy.example.com/stream/x/master.m3u8"]


def test_download_uses_wrapped_hls_downloader(monkeypatch, tmp_path: Path):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    media = "https://proxy.example.com/stream/x/master.m3u8"
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        return embed_html if url == embed_url else None

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: True)
    monkeypatch.setattr(
        wrapped, "download_media", lambda *a, **k: pytest.fail("no debe usar yt-dlp")
    )

    calls: dict = {}

    def fake_wrapped(url, output, **kwargs):
        calls["url"] = url
        calls["headers"] = kwargs["headers"]
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(wrapped, "download_wrapped", fake_wrapped)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert calls["url"] == media
    assert calls["headers"]["Referer"] == embed_url
    assert (tmp_path / "Demo.mp4").exists()


def test_download_passes_height_to_wrapped(monkeypatch, tmp_path: Path):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        return embed_html if url == embed_url else None

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: True)

    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(wrapped, "download_wrapped", fake_wrapped)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
        height=720,
    )

    assert code == 0
    assert captured["max_height"] == 720


def test_download_list_formats_prints_variants(monkeypatch, tmp_path: Path, capsys):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    master = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=565000,RESOLUTION=852x480\nv480.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=1164000,RESOLUTION=1280x720\nv720.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=2598000,RESOLUTION=1920x1080\nv1080.m3u8\n"
    )

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        if url == embed_url:
            return embed_html
        if url.endswith("master.m3u8"):
            return master
        return None

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "download_media", lambda *a, **k: pytest.fail("no debe descargar"))

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
        list_formats=True,
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "852x480" in out
    assert "1280x720" in out
    assert "1920x1080" in out
    assert "se descargaría: 1920x1080" in out


def test_download_prompts_resolution(monkeypatch, tmp_path: Path, capsys):
    embed_url = "https://proxy.example.com/e/1"
    encoded = base64.b64encode(embed_url.encode()).decode()
    page = f'<title>Demo</title><a data-name="Proxy" data-embed="{encoded}">x</a>'
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    master = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=565000,RESOLUTION=852x480\nv480.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=1164000,RESOLUTION=1280x720\nv720.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=2598000,RESOLUTION=1920x1080\nv1080.m3u8\n"
    )

    def fake_get(url, *, timeout=30):
        if "video.example.com" in url:
            return page
        if url == embed_url:
            return embed_html
        if url.endswith("master.m3u8"):
            return master
        return None

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *a, **k: True)

    captured: dict = {}

    def fake_wrapped(url, output, **kwargs):
        captured.update(kwargs)
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(wrapped, "download_wrapped", fake_wrapped)

    class _TTY:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(wrapped.sys, "stdin", _TTY())
    monkeypatch.setattr("builtins.input", lambda *a: "2")

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=True,
        server="proxy",
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "1920x1080" in out and "1280x720" in out
    # La opción 2 es 720p (el orden mostrado es 1080, 720, 480).
    assert captured["max_height"] == 720
    assert "Resolución seleccionada: 720p" in out


def test_download_unknown_server_reports_available(monkeypatch, tmp_path: Path, capsys):
    page = (
        "<title>Demo</title>"
        f'<a data-name="Proxy" data-embed="{base64.b64encode(b"https://proxy.example.com/e/1").decode()}">x</a>'
    )

    def fake_get(url, *, timeout=30):
        return page if "video.example.com" in url else 'f="https://cdn.cloud/v/cloud.m3u8"'

    monkeypatch.setattr(wrapped, "http_get", fake_get)
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: False)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="inexistente",
    )

    assert code == 1
    assert "Servidores disponibles: Proxy" in capsys.readouterr().out


class _TTY:
    def isatty(self) -> bool:
        return True


def _embed_page(*items: tuple[str, str]) -> str:
    links = "".join(
        f'<a data-name="{name}" data-embed="{base64.b64encode(url.encode()).decode()}">x</a>'
        for name, url in items
    )
    return f"<title>Demo</title>{links}"


class _HttpResponse:
    def __init__(self, status_code: int = 200, text: str = ""):
        self.status_code = status_code
        self.text = text
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _HttpClient:
    def __init__(self, response):
        self.response = response
        self.last: tuple | None = None

    def get(self, url, **kwargs):
        self.last = (url, kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_client_creates_scraper_once(monkeypatch):
    created: list[object] = []

    def create():
        created.append(object())
        return created[-1]

    monkeypatch.setattr(wrapped, "_scraper", None)
    monkeypatch.setattr(wrapped.cloudscraper, "create_scraper", create)

    first = wrapped._client()
    second = wrapped._client()

    assert first is second
    assert len(created) == 1


def test_http_get_success_errors_and_close(monkeypatch):
    response = _HttpResponse(200, "hola")
    client = _HttpClient(response)
    monkeypatch.setattr(wrapped, "_client", lambda: client)

    assert wrapped.http_get("https://x") == "hola"
    assert response.closed is True
    assert client.last[1]["headers"]["Referer"] == "https://x"

    missing = _HttpResponse(404)
    monkeypatch.setattr(wrapped, "_client", lambda: _HttpClient(missing))
    assert wrapped.http_get("https://x") is None
    assert missing.closed is True

    monkeypatch.setattr(wrapped, "_client", lambda: _HttpClient(RuntimeError("caída")))
    assert wrapped.http_get("https://x") is None


def test_packer_token_zero_radix_uses_base36():
    assert wrapped.packer_token(36, 0) == "10"


def test_extract_embeds_skips_invalid_base64():
    assert wrapped.extract_embeds('<a data-embed="%%%">x</a>') == []


def test_extract_player_sources_skips_non_http():
    js = '{"hls4":"ftp://cdn/x.m3u8","hls3":"https://ok/x.m3u8"}'

    assert wrapped.extract_player_sources(js, "https://e/") == ["https://ok/x.m3u8"]


def test_media_path_ok_handles_invalid_url():
    assert wrapped._media_path_ok("http://[::1/x.mp4") is False


@pytest.mark.parametrize(
    "html",
    [
        "function(p,a,c,k,e,d){ return p }",
        "function(p,a,c,k,e,d){}( 'abc', 0, {}))",
        "function(p,a,c,k,e,d){}( '0', 36, 2, 'dict', 0, {}))",
    ],
)
def test_unpack_packed_js_ignores_malformed(html):
    assert wrapped.unpack_packed_js(html) == ""


def test_unpack_packed_js_ignores_missing_dictionary_entries():
    html = "function(p,a,c,k,e,d){}( '0.1', 36, 4, 'uno|dos'.split('|'), 0, {}))"

    assert wrapped.unpack_packed_js(html) == "uno.dos"


def test_unpack_packed_js_keeps_literal_token_for_empty_entry():
    dictionary = (
        "m3u8|4adc25aaf29f|a3d2|4987|71e3|272e190c|com|cdn|https|video|"
        "1080p|source1280||720p|source842|playlist|source"
    )
    html = (
        "function(p,a,c,k,e,d){}( 'source='8://c.7.6/5-4-3-2-1/f.0';', "
        f"17, 17, '{dictionary}'.split('|'), 0, {{}}))"
    )

    unpacked = wrapped.unpack_packed_js(html)

    assert "https://c.cdn.com/272e190c-71e3-4987-a3d2-4adc25aaf29f/playlist.m3u8" in unpacked


def test_first_media_line():
    assert wrapped._first_media_line("#EXTM3U\n#EXTINF:2,", "https://x/") is None
    assert wrapped._first_media_line("\nseg.ts\n", "https://x/") == "https://x/seg.ts"


class _StreamResponse:
    def __init__(self, headers: dict | None = None, chunks: list[bytes] | None = None):
        self.headers = headers or {}
        self.chunks = chunks or []
        self.closed = False

    def iter_content(self, _size):
        return iter(self.chunks)

    def close(self) -> None:
        self.closed = True


class _StreamClient:
    def __init__(self, response=None, error: Exception | None = None):
        self.response = response
        self.error = error

    def get(self, *_args, **_kwargs):
        if self.error:
            raise self.error
        return self.response


@pytest.mark.parametrize(
    ("headers", "chunks", "expected"),
    [
        ({}, [b"\x47datos"], "video"),
        ({}, [b"\x00\x00\x00\x18ftypmp42"], "video"),
        ({"content-type": "image/png"}, [b"datos"], "image"),
        ({}, [b"\x89PNG\r\n"], "image"),
        ({}, [b"datos"], "unknown"),
        ({}, [], "unknown"),
    ],
)
def test_segment_kind(monkeypatch, headers, chunks, expected):
    response = _StreamResponse(headers, chunks)
    monkeypatch.setattr(wrapped, "_client", lambda: _StreamClient(response))

    assert wrapped._segment_kind("https://cdn/seg") == expected
    assert response.closed is True


def test_segment_kind_returns_unknown_on_error(monkeypatch):
    monkeypatch.setattr(wrapped, "_client", lambda: _StreamClient(error=RuntimeError("caída")))

    assert wrapped._segment_kind("https://cdn/seg") == "unknown"


def test_slideshow_playlist_handles_missing_and_google(monkeypatch):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: None)
    assert wrapped.is_slideshow_playlist("https://cdn/m.m3u8") is False

    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "https://googleusercontent.com/x")
    assert wrapped.is_slideshow_playlist("https://cdn/m.m3u8") is True


def test_slideshow_playlist_handles_broken_master(monkeypatch):
    master = "https://cdn/master.m3u8"
    texts = {
        master: "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n",
    }
    monkeypatch.setattr(wrapped, "http_get", lambda url, **_k: texts.get(url))
    assert wrapped.is_slideshow_playlist(master) is False

    texts[master] = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nv.m3u8\n"
    monkeypatch.setattr(wrapped, "http_get", lambda url, **_k: texts.get(url))
    assert wrapped.is_slideshow_playlist(master) is False


def test_slideshow_playlist_media_without_segments(monkeypatch):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "#EXTM3U\n#EXTINF:2,\n")

    assert wrapped.is_slideshow_playlist("https://cdn/m.m3u8") is False


def test_slideshow_playlist_media_is_video(monkeypatch):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "#EXTM3U\n#EXTINF:2,\nseg.ts\n")
    monkeypatch.setattr(wrapped, "_segment_kind", lambda *_a, **_k: "video")

    assert wrapped.is_slideshow_playlist("https://cdn/m.m3u8") is False


class _EventResponse:
    def __init__(self, url: str, headers: dict | None = None):
        self.url = url
        self.headers = headers or {}


class _BadEventResponse:
    @property
    def url(self):
        raise RuntimeError("respuesta abortada")


class _FakePage:
    def __init__(self):
        self.handlers: dict = {}
        self.goto_url: str | None = None
        self.on_goto = None
        self.selector_error: Exception | None = None
        self.evaluate_error: Exception | None = None
        self.evaluated: list[str] = []

    def on(self, event, handler):
        self.handlers[event] = handler

    def goto(self, url, **_kwargs):
        self.goto_url = url
        if self.on_goto:
            self.on_goto()

    def wait_for_selector(self, *_args, **_kwargs):
        if self.selector_error:
            raise self.selector_error

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, script):
        self.evaluated.append(script)
        if self.evaluate_error:
            raise self.evaluate_error


class _FakeContext:
    def __init__(self, page, cookies, add_error: Exception | None = None):
        self.page = page
        self._cookies = cookies
        self.add_error = add_error
        self.added: list = []

    def add_cookies(self, cookies):
        self.added.append(cookies)
        if self.add_error:
            raise self.add_error

    def new_page(self):
        return self.page

    def cookies(self):
        return self._cookies


class _FakeBrowser:
    def __init__(self, context):
        self.context = context
        self.closed = False

    def new_context(self, **_kwargs):
        return self.context

    def close(self):
        self.closed = True


class _FakePlaywright:
    def __init__(self, browser):
        self.chromium = types.SimpleNamespace(launch=lambda **_kwargs: browser)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _patch_playwright(monkeypatch, browser):
    import playwright.sync_api as pw_api

    monkeypatch.setattr(pw_api, "sync_playwright", lambda: _FakePlaywright(browser))


def test_capture_media_with_browser_collects_candidates(monkeypatch, tmp_path: Path):
    page = _FakePage()
    context = _FakeContext(
        page,
        [
            {
                "name": "sid",
                "value": "1",
                "domain": ".example.com",
                "path": "/",
                "secure": True,
            }
        ],
    )
    browser = _FakeBrowser(context)
    _patch_playwright(monkeypatch, browser)
    empty_cookie_file = tmp_path / "vacio.txt"
    empty_cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    def on_goto():
        handler = page.handlers["response"]
        handler(
            _EventResponse("https://cdn/v/master.m3u8", {"content-type": "application/x-mpegURL"})
        )
        handler(_EventResponse("https://cdn/v/master.m3u8", {"content-type": "video/mp4"}))
        handler(_EventResponse("https://cdn/thumb.jpg", {"content-type": "image/jpeg"}))
        handler(_EventResponse("https://cdn/page.html", {"content-type": "text/html"}))
        handler(_EventResponse("https://cdn/v/fake.mp4", {"content-type": "image/png"}))
        handler(_EventResponse("https://cdn/v/fake.m3u8", {"content-type": "text/html"}))
        handler(_EventResponse("https://cdn/no-media", {"content-type": "video/mp4"}))
        handler(_EventResponse("https://cdn/v/seg.mp4", {"content-type": "video/mp4"}))
        handler(_BadEventResponse())

    page.on_goto = on_goto
    ticks = iter([0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    monkeypatch.setattr(wrapped.time, "monotonic", lambda: next(ticks))

    candidates, cookies_path = wrapped.capture_media_with_browser(
        "https://embed/x", tmp_path, cookie_file=empty_cookie_file, grace=2
    )

    assert candidates == [
        "https://cdn/v/master.m3u8",
        "https://cdn/v/seg.mp4",
    ]
    assert cookies_path == tmp_path / "embed_cookies.txt"
    assert "sid" in cookies_path.read_text(encoding="utf-8")
    assert browser.closed is True
    assert page.evaluated


def test_capture_media_with_browser_suppresses_errors(monkeypatch, tmp_path: Path):
    page = _FakePage()
    page.selector_error = RuntimeError("selector")
    page.evaluate_error = RuntimeError("play")
    context = _FakeContext(page, [], add_error=RuntimeError("cookies"))
    browser = _FakeBrowser(context)
    _patch_playwright(monkeypatch, browser)
    cookie_file = tmp_path / "entrada.txt"
    cookie_file.write_text(".example.com\tTRUE\t/\tFALSE\t0\tsid\t1\n", encoding="utf-8")

    def on_goto():
        page.handlers["response"](
            _EventResponse("https://cdn/v.mp4", {"content-type": "video/mp4"})
        )

    page.on_goto = on_goto
    ticks = iter([0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    monkeypatch.setattr(wrapped.time, "monotonic", lambda: next(ticks))

    candidates, cookies_path = wrapped.capture_media_with_browser(
        "https://embed/x", tmp_path, cookie_file=cookie_file, grace=2
    )

    assert candidates == ["https://cdn/v.mp4"]
    assert context.added
    assert cookies_path is None
    assert browser.closed is True


def test_capture_media_with_browser_stops_at_max_wait(monkeypatch, tmp_path: Path):
    page = _FakePage()
    context = _FakeContext(page, [])
    browser = _FakeBrowser(context)
    _patch_playwright(monkeypatch, browser)
    ticks = iter([0.0, 100.0])
    monkeypatch.setattr(wrapped.time, "monotonic", lambda: next(ticks))

    candidates, cookies_path = wrapped.capture_media_with_browser(
        "https://embed/x", tmp_path, max_wait=5
    )

    assert candidates == []
    assert cookies_path is None
    assert page.evaluated
    assert browser.closed is True


def test_filter_sources_with_empty_needle():
    sources = [("A", "https://e/1", "https://cdn/x.m3u8", None)]

    assert wrapped._filter_sources(sources, "   ") == sources


def test_print_formats_handles_missing_and_single(monkeypatch, capsys):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: None)
    wrapped._print_formats([("A", "e", "m", None)])
    assert "Sin respuesta" in capsys.readouterr().out

    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "#EXTM3U\n#EXTINF:1,\nseg.ts\n")
    wrapped._print_formats([("A", "e", "m", None)])
    assert "una sola calidad" in capsys.readouterr().out


def test_available_variants_skips_missing_and_single(monkeypatch):
    texts = {
        "m1": None,
        "m2": "#EXTM3U\n#EXTINF:1,\nseg.ts\n",
        "m3": (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1x1\nv1.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2,RESOLUTION=2x2\nv2.m3u8\n"
        ),
    }
    monkeypatch.setattr(wrapped, "http_get", lambda url, **_k: texts[url])
    sources = [("A", "e", "m1", None), ("B", "e", "m2", None)]

    assert wrapped._available_variants(sources) == []
    assert len(wrapped._available_variants([*sources, ("C", "e", "m3", None)])) == 2


def test_download_page_error(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: None)

    assert wrapped.download("https://video.example.com/x", downloads_dir=tmp_path) == 1
    assert "Error al acceder a la página" in capsys.readouterr().out


def test_download_without_embeds(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "<title>Demo</title>")

    assert wrapped.download("https://video.example.com/x", downloads_dir=tmp_path) == 1
    assert "No se encontraron servidores" in capsys.readouterr().out


def test_download_captures_with_browser_when_embed_has_no_url(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    monkeypatch.setattr(
        wrapped, "http_get", lambda url, **_k: page if "video.example.com" in url else None
    )
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *_a, **_k: (["https://cdn.example/v.mp4"], None),
    )
    seen: list[str] = []
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: seen.append(media) or True)

    code = wrapped.download(
        "https://video.example.com/video/1/", downloads_dir=tmp_path, interactive=False
    )

    assert code == 0
    assert seen == ["https://cdn.example/v.mp4"]
    expected = (tmp_path / "Demo.mp4").resolve()
    assert f"Archivo guardado: {expected}" in capsys.readouterr().out


def test_download_reports_browser_tool_error(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    monkeypatch.setattr(
        wrapped, "http_get", lambda url, **_k: page if "video.example.com" in url else None
    )

    def fail(*_args, **_kwargs):
        raise ToolError("Playwright no está instalado")

    monkeypatch.setattr(wrapped, "capture_media_with_browser", fail)
    monkeypatch.setattr(wrapped, "download_media", lambda *_a, **_k: pytest.fail("no descargar"))

    code = wrapped.download(
        "https://video.example.com/video/1/", downloads_dir=tmp_path, interactive=False
    )

    out = capsys.readouterr().out
    assert code == 1
    assert "Playwright no está instalado" in out
    assert "Sin video detectable" in out


def test_download_reports_browser_error(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    monkeypatch.setattr(
        wrapped, "http_get", lambda url, **_k: page if "video.example.com" in url else None
    )

    def fail(*_args, **_kwargs):
        raise RuntimeError("navegador roto")

    monkeypatch.setattr(wrapped, "capture_media_with_browser", fail)

    code = wrapped.download(
        "https://video.example.com/video/1/", downloads_dir=tmp_path, interactive=False
    )

    assert code == 1
    assert "Error del navegador: navegador roto" in capsys.readouterr().out


def test_download_server_menu_selects_source(monkeypatch, tmp_path: Path):
    page = _embed_page(
        ("Proxy", "https://proxy.example.com/e/1"),
        ("CDN", "https://cdn.example.com/v/2"),
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://cdn.a/one.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.b/two.m3u8"',
    }
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embeds.get(url, ""),
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped.sys, "stdin", _TTY())
    monkeypatch.setattr("builtins.input", lambda *_a: "2")
    seen: list[str] = []
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: seen.append(media) or True)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=True,
        height=720,
    )

    assert code == 0
    assert seen == ["https://cdn.b/two.m3u8"]


def test_download_server_menu_ignores_invalid_choice(monkeypatch, tmp_path: Path):
    page = _embed_page(
        ("Proxy", "https://proxy.example.com/e/1"),
        ("CDN", "https://cdn.example.com/v/2"),
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://cdn.a/one.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.b/two.m3u8"',
    }
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embeds.get(url, ""),
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped.sys, "stdin", _TTY())
    monkeypatch.setattr("builtins.input", lambda *_a: "9")
    seen: list[str] = []
    monkeypatch.setattr(wrapped, "download_media", lambda media, config: seen.append(media) or True)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=True,
        height=720,
    )

    assert code == 0
    assert seen == ["https://cdn.a/one.m3u8"]


def test_download_without_resolution_selection(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: True)
    monkeypatch.setattr(wrapped, "_prompt_height", lambda *_a, **_k: None)
    monkeypatch.setattr(wrapped.sys, "stdin", _TTY())

    def fake_wrapped(_url, output, **_kwargs):
        output.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(wrapped, "download_wrapped", fake_wrapped)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=True,
        server="proxy",
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "Resolución seleccionada" not in out


def test_download_wrapped_failure_falls_back_to_browser(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: True)
    monkeypatch.setattr(wrapped, "download_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "capture_media_with_browser", lambda *_a, **_k: ([], None))

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 1
    assert "No se pudo descargar" in capsys.readouterr().out


def test_download_wrapped_error_falls_back_to_ytdlp(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )

    def fail(*_args, **_kwargs):
        raise RuntimeError("roto")

    monkeypatch.setattr(wrapped, "looks_wrapped", fail)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "download_media", lambda *_a, **_k: True)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 0
    assert "No se pudo usar el descargador especial" in capsys.readouterr().out


def test_download_skips_slideshow_playlist(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: True)
    monkeypatch.setattr(wrapped, "capture_media_with_browser", lambda *_a, **_k: ([], None))

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 1
    assert "presentación de imágenes" in capsys.readouterr().out


def test_download_duplicate_embed_opens_browser_once(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'f="https://cdn.a/one.m3u8" g="https://cdn.a/two.m3u8"'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "download_media", lambda *_a, **_k: False)
    captures: list[str] = []

    def fake_capture(embed, *_args, **_kwargs):
        captures.append(embed)
        return [], None

    monkeypatch.setattr(wrapped, "capture_media_with_browser", fake_capture)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 1
    assert captures == ["https://proxy.example.com/e/1"]
    assert "Esta fuente falló" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ToolError("Playwright no está instalado"), "Playwright no está instalado"),
        (RuntimeError("navegador roto"), "Error del navegador: navegador roto"),
    ],
)
def test_download_browser_refresh_errors(monkeypatch, tmp_path: Path, capsys, error, expected):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    embed_html = 'var links={"hls4":"/stream/x/master.m3u8"};'
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else embed_html,
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "download_media", lambda *_a, **_k: False)

    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(wrapped, "capture_media_with_browser", fail)

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 1
    assert expected in capsys.readouterr().out


def test_download_fresh_urls_all_fail(monkeypatch, tmp_path: Path, capsys):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    stale = "https://cdn.stale/v/viejo.m3u8"
    fresh = "https://proxy.example.com/stream/x/index-v1-a1.m3u8"
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else f'f="{stale}"',
    )
    monkeypatch.setattr(wrapped, "looks_wrapped", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "is_slideshow_playlist", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "download_media", lambda *_a, **_k: False)
    monkeypatch.setattr(wrapped, "capture_media_with_browser", lambda *_a, **_k: ([fresh], None))

    code = wrapped.download(
        "https://video.example.com/video/1/",
        downloads_dir=tmp_path,
        interactive=False,
        server="proxy",
    )

    assert code == 1
    assert "No se pudo descargar" in capsys.readouterr().out


def test_probe_returns_sources_and_variants(monkeypatch):
    page = _embed_page(
        ("Proxy", "https://proxy.example.com/e/1"),
        ("CDN", "https://cdn.example.com/v/2"),
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://cdn.a/one.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.b/two.m3u8"',
    }
    master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000,RESOLUTION=640x360\n360.m3u8\n"
    media = "#EXTM3U\n#EXTINF:2,\nseg.ts\n"
    texts = {
        **embeds,
        "https://cdn.a/one.m3u8": master,
        "https://cdn.a/360.m3u8": media,
    }

    def fake_get(url, **_kwargs):
        if "video.example.com" in url:
            return page
        return texts.get(url)

    monkeypatch.setattr(wrapped, "http_get", fake_get)

    data = wrapped.probe("https://video.example.com/video/1/")

    assert data["site"] == "wrapped-hls"
    assert data["url"] == "https://video.example.com/video/1/"
    assert data["title"] == "Demo"
    assert [entry["server"] for entry in data["sources"]] == [
        "Proxy",
        "CDN",
    ]
    assert data["sources"][0]["formats"][0]["height"] == 360
    assert data["sources"][0]["duration"] == 2.0
    assert data["sources"][1]["formats"] == []
    assert data["sources"][1]["duration"] == 0.0


def test_probe_filters_by_server(monkeypatch):
    page = _embed_page(
        ("Proxy", "https://proxy.example.com/e/1"),
        ("CDN", "https://cdn.example.com/v/2"),
    )
    embeds = {
        "https://proxy.example.com/e/1": 'f="https://cdn.a/one.m3u8"',
        "https://cdn.example.com/v/2": 'f="https://cdn.b/two.m3u8"',
    }

    def fake_get(url, **_kwargs):
        if "video.example.com" in url:
            return page
        return embeds.get(url, "#EXTM3U\n")

    monkeypatch.setattr(wrapped, "http_get", fake_get)

    data = wrapped.probe("https://video.example.com/video/1/", server="cdn")

    assert [entry["server"] for entry in data["sources"]] == ["CDN"]


def test_probe_reports_unknown_server(monkeypatch):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))

    def fake_get(url, **_kwargs):
        if "video.example.com" in url:
            return page
        return 'f="https://cdn.a/one.m3u8"'

    monkeypatch.setattr(wrapped, "http_get", fake_get)

    with pytest.raises(RuntimeError, match="Servidores disponibles: Proxy"):
        wrapped.probe("https://video.example.com/video/1/", server="inexistente")


def test_probe_reports_page_error(monkeypatch):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: None)

    with pytest.raises(RuntimeError, match="Error al acceder"):
        wrapped.probe("https://video.example.com/x")


def test_probe_reports_missing_embeds(monkeypatch):
    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "<title>Demo</title>")

    with pytest.raises(RuntimeError, match="servidores"):
        wrapped.probe("https://video.example.com/x")


def test_probe_falls_back_to_all_sources_in_auto_mode(monkeypatch):
    page = _embed_page(
        ("Dood", "https://dooood.com/e/1"),
        ("Lulustream", "https://lulustream.fit/e/2"),
    )
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else 'f="https://cdn.other/v.m3u8"',
    )
    monkeypatch.setattr(
        wrapped,
        "capture_media_with_browser",
        lambda *_a, **_k: pytest.fail("no debe abrir el navegador si hay URLs directas"),
    )

    data = wrapped.probe("https://video.example.com/x")

    assert [entry["media_url"] for entry in data["sources"]] == ["https://cdn.other/v.m3u8"]


def test_probe_reports_no_sources(monkeypatch):
    page = _embed_page(("Proxy", "https://proxy.example.com/e/1"))
    monkeypatch.setattr(
        wrapped,
        "http_get",
        lambda url, **_k: page if "video.example.com" in url else "",
    )
    monkeypatch.setattr(wrapped, "capture_media_with_browser", lambda *_a, **_k: ([], None))

    with pytest.raises(RuntimeError, match="No se pudo detectar"):
        wrapped.probe("https://video.example.com/x")


@pytest.mark.parametrize(
    "error",
    [ToolError("falta playwright"), RuntimeError("driver roto")],
)
def test_collect_sources_ignores_browser_errors_quietly(monkeypatch, tmp_path: Path, error):
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(wrapped, "http_get", lambda *_a, **_k: "")
    monkeypatch.setattr(wrapped, "capture_media_with_browser", fail)

    sources = wrapped._collect_sources(
        [("Proxy", "https://proxy.example.com/e/1")],
        cookiefile=None,
        workdir=tmp_path,
        verbose=False,
    )

    assert sources == []
