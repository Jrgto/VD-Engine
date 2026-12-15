from pathlib import Path

import pytest
from yt_dlp.utils import DownloadError

from vd import cookies, downloader, util
from vd.models import SubtitleChoice, SubtitleOptions
from vd.sites.registry import SiteRegistry


class FakeProvider:
    """Proveedor de prueba que decide por un marcador de la URL."""

    def __init__(
        self,
        name: str = "fake",
        suffix: str = "",
        *,
        code: int = 0,
        probe_result: dict | None = None,
        error: Exception | None = None,
    ) -> None:
        self.name = name
        self.suffix = suffix
        self.code = code
        self.probe_result = probe_result
        self.error = error
        self.calls: dict = {}

    def can_handle(self, url: str, html_content: str | None = None) -> bool:
        return url.endswith(self.suffix) if self.suffix else True

    def _maybe_raise(self) -> None:
        if self.error is not None:
            raise self.error

    def probe(self, url: str, *, cookiefile=None, server=None) -> dict:
        self._maybe_raise()
        if self.probe_result is not None:
            return self.probe_result
        return {
            "url": url,
            "cookie": cookiefile,
            "server": server,
        }

    def download(self, url: str, **kwargs) -> int:
        self._maybe_raise()
        self.calls.update(url=url, **kwargs)
        return self.code


INFO = {
    "title": "Demo",
    "uploader": "Canal",
    "duration": 61,
    "formats": [
        {"height": 1080, "vcodec": "vp9", "fps": 30, "filesize": 900},
        {"height": 1080, "vcodec": "avc1.640028", "fps": 60, "filesize": 1200},
        {"height": 720, "vcodec": "avc1.64001f", "fps": 30, "filesize": 500},
        {"height": 720, "vcodec": "none", "fps": None, "filesize": 50},
        {"vcodec": "avc1", "height": None, "filesize": 10},
        {"height": 360, "vcodec": "none", "format_note": "storyboard"},
    ],
    "subtitles": {"es": [{"ext": "vtt"}]},
    "automatic_captions": {"en": [{"ext": "vtt"}], "es": [{"ext": "vtt"}], "de": [{"ext": "vtt"}]},
}


def test_format_selector_keeps_height_in_fallback():
    selector = downloader.build_format_selector("video", 720)
    assert selector == "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    assert "best[height<=720]" in selector


def test_format_selector_defaults():
    assert downloader.build_format_selector("video") == "bestvideo+bestaudio/best"
    assert downloader.build_format_selector("audio") == "bestaudio/best"


def test_list_qualities_deduplicates_and_prefers_best():
    qualities = downloader.list_qualities(INFO)
    assert [q.height for q in qualities] == [1080, 720]
    assert qualities[0].fps == 60
    assert qualities[0].codec == "avc1"
    assert "1080p" in qualities[0].label


def test_list_qualities_single_format_info():
    qualities = downloader.list_qualities(
        {"url": "https://x/video.mp4", "height": 480, "vcodec": "avc1"}
    )
    assert [q.height for q in qualities] == [480]


def test_normalize_subtitles_manual_wins_and_auto_limited():
    subtitles = downloader.normalize_subtitles(INFO)
    assert subtitles == {"es": False, "en": True}


def test_first_entry_unwraps_playlist():
    info = {"_type": "playlist", "entries": [None, {"title": "uno"}, {"title": "dos"}]}
    assert downloader.first_entry(info)["title"] == "uno"
    assert downloader.first_entry({"title": "suelto"})["title"] == "suelto"
    with pytest.raises(downloader.InfoError):
        downloader.first_entry(None)


def test_build_download_config_video(tmp_path: Path):
    config = downloader.build_download_config(
        kind="video",
        height=720,
        downloads_dir=tmp_path,
        extra_headers={"Referer": "https://ejemplo/"},
        hls=True,
        quiet=True,
    )
    assert config["paths"]["home"] == str(tmp_path)
    assert config["format"] == "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    assert config["windowsfilenames"] is True
    assert config["http_headers"] == {"Referer": "https://ejemplo/"}
    assert config["hls_use_mpegts"] is True
    assert config["quiet"] is True
    assert "postprocessors" not in config
    assert "writesubtitles" not in config


def test_build_download_config_audio_and_subtitles(tmp_path: Path):
    config = downloader.build_download_config(
        kind="audio",
        subtitle="es",
        automatic_subtitle=False,
        downloads_dir=tmp_path,
    )
    assert config["format"] == "bestaudio/best"
    assert config["postprocessors"][0]["preferredcodec"] == "mp3"
    assert config["writesubtitles"] is True
    assert "writeautomaticsub" not in config

    auto = downloader.build_download_config(
        kind="video", subtitle="en", automatic_subtitle=True, downloads_dir=tmp_path
    )
    assert auto["writeautomaticsub"] is True
    assert "writesubtitles" not in auto


def test_build_download_config_with_multiple_subtitle_tracks(tmp_path: Path):
    config = downloader.build_download_config(
        kind="video",
        subtitles=SubtitleOptions(
            tracks=(
                SubtitleChoice(language="es"),
                SubtitleChoice(language="en"),
                SubtitleChoice(language="ja", automatic=True),
            ),
            format="srt",
            embed=True,
        ),
        downloads_dir=tmp_path,
    )

    assert config["subtitleslangs"] == ["en", "es", "ja"]
    assert config["subtitlesformat"] == "srt"
    assert config["writesubtitles"] is True
    assert config["writeautomaticsub"] is True
    assert config["embedsubtitles"] is True
    assert config["postprocessors"] == [
        {
            "key": "FFmpegSubtitlesConvertor",
            "format": "srt",
            "when": "before_dl",
        },
        {
            "key": "FFmpegEmbedSubtitle",
            "already_have_subtitle": False,
        },
    ]


def test_build_download_config_embeds_srt_even_when_format_is_best(tmp_path: Path):
    config = downloader.build_download_config(
        kind="video",
        subtitles=SubtitleOptions(
            tracks=(SubtitleChoice(language="en"),),
            format="best",
            embed=True,
        ),
        downloads_dir=tmp_path,
    )

    assert config["subtitlesformat"] == "srt"
    keys = [pp["key"] for pp in config["postprocessors"]]
    assert keys == ["FFmpegSubtitlesConvertor", "FFmpegEmbedSubtitle"]


def test_build_download_config_keeps_fallback_format_without_embedding(tmp_path: Path):
    config = downloader.build_download_config(
        kind="video",
        subtitles=SubtitleOptions(
            tracks=(SubtitleChoice(language="en"),),
            format="best",
            embed=False,
        ),
        downloads_dir=tmp_path,
    )

    assert config["subtitlesformat"] == "vtt/srt/best"
    assert "postprocessors" not in config
    assert "embedsubtitles" not in config


def test_build_download_config_cookiefile(tmp_path: Path):
    cookie = tmp_path / "c.txt"
    config = downloader.build_download_config(cookiefile=cookie, downloads_dir=tmp_path)
    assert config["cookiefile"] == str(cookie)


def test_archive_path_and_download_config(tmp_path: Path):
    archive = downloader.archive_path(tmp_path)
    assert archive == tmp_path / ".vd-archive.txt"

    config = downloader.build_download_config(
        downloads_dir=tmp_path,
        archive=archive,
    )
    assert config["download_archive"] == str(archive)
    assert "download_archive" not in downloader.build_download_config(downloads_dir=tmp_path)


def test_prompt_download_passes_archive(monkeypatch, tmp_path: Path):
    captured = {}
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)

    def fake_download_media(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download_media)
    archive = tmp_path / "sub" / "archivo.txt"

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        downloads_dir=tmp_path,
        archive=archive,
    )

    assert code == 0
    assert captured["config"]["download_archive"] == str(archive)
    assert archive.parent.is_dir()


def test_output_template_escapes_percent():
    assert downloader.output_template("100% Demo") == "100%% Demo.%(ext)s"


def test_prompt_download_avoids_overwriting_existing_file(monkeypatch, tmp_path: Path):
    captured = {}
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)

    def fake_download_media(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download_media)
    # El vídeo ya existe: la nueva descarga debe usar otro nombre para que
    # yt-dlp no omita el vídeo y se limite a escribir el subtítulo.
    (tmp_path / "Demo - Canal.mp4").write_bytes(b"viejo")

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        subtitle="es",
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["config"]["outtmpl"] == "Demo - Canal (1).%(ext)s"
    assert captured["config"]["writesubtitles"] is True


def test_prompt_download_best_flow(monkeypatch, tmp_path: Path):
    captured = {}

    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)

    def fake_download_media(url, config):
        captured["url"] = url
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download_media)

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["url"] == "https://example.com/video"
    assert captured["config"]["format"] == "bestvideo+bestaudio/best"
    assert captured["config"]["paths"]["home"] == str(tmp_path)


def test_prompt_download_automatic_subtitle(monkeypatch, tmp_path: Path):
    captured = {}

    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)

    def fake_download_media(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download_media)

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        subtitle="en",
        automatic_subtitle=True,
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["config"]["writeautomaticsub"] is True
    assert "writesubtitles" not in captured["config"]


def _cookie_presets(monkeypatch, tmp_path: Path, *, youtube: Path, x: Path | None = None):
    monkeypatch.setattr(
        cookies,
        "COOKIE_PRESETS",
        {
            "1": ("X/Twitter", x or tmp_path / "x_cookies.txt"),
            "2": ("YouTube", youtube),
        },
    )


def test_prompt_download_uses_auto_cookies_for_youtube(monkeypatch, tmp_path: Path):
    cookie = tmp_path / "youtube_cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    _cookie_presets(monkeypatch, tmp_path, youtube=cookie)
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)
    captured: dict = {}

    def fake_download(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://youtu.be/abc",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["config"]["cookiefile"] == str(cookie)


def test_prompt_download_auto_cookies_can_be_disabled(monkeypatch, tmp_path: Path):
    cookie = tmp_path / "youtube_cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    _cookie_presets(monkeypatch, tmp_path, youtube=cookie)
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)
    captured: dict = {}

    def fake_download(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://youtu.be/abc",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
        auto_cookies=False,
    )

    assert code == 0
    assert "cookiefile" not in captured["config"]


def test_prompt_download_reports_missing_cookies(monkeypatch, tmp_path: Path, capsys):
    missing = tmp_path / "youtube_cookies.txt"
    _cookie_presets(monkeypatch, tmp_path, youtube=missing)
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)
    monkeypatch.setattr(
        downloader,
        "download_media_result",
        lambda *_a, **_k: (False, "Sign in to confirm you're not a bot"),
    )

    code = downloader.prompt_download(
        "https://www.youtube.com/watch?v=abc",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
    )

    out = capsys.readouterr().out
    assert code == 1
    assert "necesita cookies" in out
    assert str(missing) in out
    assert "--cookies youtube" in out


def test_prompt_download_ignores_unrelated_failure(monkeypatch, tmp_path: Path, capsys):
    missing = tmp_path / "youtube_cookies.txt"
    _cookie_presets(monkeypatch, tmp_path, youtube=missing)
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)
    monkeypatch.setattr(
        downloader,
        "download_media_result",
        lambda *_a, **_k: (False, "network unreachable"),
    )

    code = downloader.prompt_download(
        "https://youtu.be/abc",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
    )

    assert code == 1
    assert "necesita cookies" not in capsys.readouterr().out


def test_probe_formats_uses_auto_cookies(monkeypatch, tmp_path: Path):
    cookie = tmp_path / "x_cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    _cookie_presets(monkeypatch, tmp_path, youtube=tmp_path / "youtube.txt", x=cookie)
    captured: dict = {}
    monkeypatch.setattr(
        downloader,
        "fetch_info",
        lambda url, cookie=None: captured.update(cookie=cookie) or INFO,
    )

    data = downloader.probe_formats("https://x.com/usuario/status/1")

    assert data["title"] == "Demo"
    assert captured["cookie"] == cookie


def test_probe_formats_can_disable_auto_cookies(monkeypatch, tmp_path: Path):
    cookie = tmp_path / "x_cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    _cookie_presets(monkeypatch, tmp_path, youtube=tmp_path / "youtube.txt", x=cookie)
    captured: dict = {}
    monkeypatch.setattr(
        downloader,
        "fetch_info",
        lambda url, cookie=None: captured.update(cookie=cookie) or INFO,
    )

    downloader.probe_formats("https://x.com/usuario/status/1", auto_cookies=False)

    assert captured["cookie"] is None


def test_prompt_download_records_history(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: INFO)
    monkeypatch.setattr(downloader, "embed_if_supported", lambda *a, **k: True)
    recorded: dict = {}
    monkeypatch.setattr(downloader, "record_download", lambda **kwargs: recorded.update(kwargs))

    def fake_download(url, config):
        (tmp_path / "Demo - Canal.mp4").write_bytes(b"video")
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
        auto_cookies=False,
        embed_tags=True,
    )

    assert code == 0
    assert recorded["url"] == "https://example.com/video"
    assert recorded["title"] == "Demo"
    assert recorded["path"] == tmp_path / "Demo - Canal.mp4"
    assert recorded["kind"] == "video"
    assert recorded["duration"] == 61
    assert recorded["embed_tags"] is True


def test_prompt_download_shortens_long_title(monkeypatch, tmp_path: Path):
    info = dict(INFO, title="x" * 500, uploader="Canal")
    monkeypatch.setattr(downloader, "fetch_info", lambda url, cookie=None: info)
    monkeypatch.setattr(downloader, "record_download", lambda **kwargs: None)
    captured: dict = {}

    def fake_download(url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://example.com/video",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
        auto_cookies=False,
    )

    stem = captured["config"]["outtmpl"].removesuffix(".%(ext)s")
    final = tmp_path / f"{stem}.fhls-audio-128000-Audio.mp4.part-Frag1904"
    assert code == 0
    assert len(stem) <= util.max_filename_length(tmp_path)
    assert len(str(final.resolve())) <= util.MAX_SAFE_PATH


def test_download_config_retries_fragments_with_backoff(tmp_path: Path):
    config = downloader.build_download_config(downloads_dir=tmp_path)

    assert config["concurrent_fragment_downloads"] == 2
    assert config["retries"] == 10
    assert config["fragment_retries"] == 20
    delays = config["retry_sleep_functions"]
    assert delays["http"](n=0) == 1.0
    assert delays["http"](n=3) == 8.0
    assert delays["fragment"](n=10) == 10.0


def test_trim_file_name_shrinks_for_deep_directory(tmp_path: Path):
    deep = tmp_path / ("carpeta" * 8)
    deep.mkdir()

    config = downloader.build_download_config(downloads_dir=deep)

    assert 40 <= config["trim_file_name"] < 160


class _TTY:
    def isatty(self) -> bool:
        return True


class _FakeYDL:
    def __init__(self, config):
        self.config = config

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_quality_label_without_optional_fields():
    quality = downloader.Quality(height=480, codec="", fps=0, filesize=None)

    assert quality.label == "480p ~?"


def test_js_runtimes_and_base_config(monkeypatch):
    monkeypatch.setattr(downloader.shutil, "which", lambda _name: None)
    assert downloader._js_runtimes() == {}
    assert "js_runtimes" not in downloader.base_config()

    monkeypatch.setattr(downloader.shutil, "which", lambda _name: "C:/node.exe")
    assert downloader._js_runtimes() == {"node": {}}

    config = downloader.base_config(Path("cookies.txt"))
    assert config["js_runtimes"] == {"node": {}}
    assert config["cookiefile"] == "cookies.txt"
    assert config["quiet"] is True


def test_first_entry_playlist_without_entries():
    info = {"_type": "playlist", "entries": [None]}

    assert downloader.first_entry(info) is info


PLAYLIST = {
    "_type": "playlist",
    "title": "Mi lista",
    "entries": [
        dict(INFO, title="Uno", webpage_url="https://example.com/1"),
        dict(INFO, title="Dos", webpage_url="https://example.com/2"),
    ],
}


def test_playlist_helpers_summarize_entries():
    assert downloader.playlist_entries(INFO) == []
    assert downloader.playlist_summary(INFO) is None
    entries = downloader.playlist_entries(PLAYLIST)
    assert [entry["title"] for entry in entries] == ["Uno", "Dos"]
    summary = downloader.playlist_summary(PLAYLIST)
    assert summary is not None
    assert summary["title"] == "Mi lista"
    assert summary["count"] == 2
    assert [entry["index"] for entry in summary["entries"]] == [1, 2]
    assert summary["entries"][0]["url"] == "https://example.com/1"


def test_info_to_dict_includes_playlist():
    data = downloader.info_to_dict(PLAYLIST, "https://example.com/list")

    assert data["title"] == "Uno"
    assert data["playlist"]["count"] == 2
    assert data["playlist"]["entries"][1]["title"] == "Dos"
    assert [fmt["height"] for fmt in data["formats"]] == [1080, 720]


def test_history_hook_records_each_finished_entry(monkeypatch, tmp_path: Path):
    media = tmp_path / "Uno.mp4"
    media.write_bytes(b"video")
    recorded: list[dict] = []
    monkeypatch.setattr(downloader, "record_download", lambda **kwargs: recorded.append(kwargs))

    hook = downloader.build_history_hook(
        url="https://example.com/list",
        kind="video",
        height=720,
        subtitle="es",
        automatic_subtitle=False,
        server="segment-server",
        genre="Drama",
        tags=["meme"],
        embed_tags=False,
    )
    payload = {
        "status": "finished",
        "filename": str(tmp_path / "Uno.webm"),
        "info_dict": {
            "title": "Uno",
            "webpage_url": "https://example.com/1",
            "extractor_key": "Generic",
            "height": 1080,
            "duration": 12,
        },
    }
    hook(payload)
    hook(payload)
    hook({"status": "downloading"})
    hook({"status": "finished", "filename": str(tmp_path / "no-existe.mp4")})

    assert len(recorded) == 1
    assert recorded[0]["url"] == "https://example.com/1"
    assert recorded[0]["title"] == "Uno"
    assert recorded[0]["path"] == media
    assert recorded[0]["height"] == 1080
    assert recorded[0]["duration"] == 12
    assert recorded[0]["server"] == "segment-server"
    assert recorded[0]["tags"] == ["meme"]
    assert recorded[0]["embed_tags"] is False


@pytest.mark.parametrize("mode", ["all", "single"])
def test_prompt_download_playlist_mode(monkeypatch, tmp_path: Path, mode: str):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda _url, _cookie=None: PLAYLIST)
    captured: dict = {}

    def fake_download(_url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://example.com/list",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        auto_cookies=False,
        playlist=mode,
        downloads_dir=tmp_path,
    )

    assert code == 0
    config = captured["config"]
    if mode == "single":
        assert config["noplaylist"] is True
        assert "progress_hooks" not in config
    else:
        assert "noplaylist" not in config
        assert config["outtmpl"] == downloader.playlist_output_template()
        assert len(config["progress_hooks"]) == 1


def test_prompt_download_playlist_items(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda _url, _cookie=None: PLAYLIST)
    captured: dict = {}

    def fake_download(_url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://example.com/list",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        auto_cookies=False,
        playlist_items=["2", "4"],
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["config"]["playlist_items"] == "2,4"
    assert captured["config"]["outtmpl"] == downloader.playlist_output_template()


def test_prompt_download_asks_about_playlist(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda _url, _cookie=None: PLAYLIST)
    captured: dict = {}

    def fake_download(_url, config):
        captured["config"] = config
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)
    answers = iter(["2", "1", "0", "2", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    code = downloader.prompt_download(
        "https://example.com/list",
        ask_cookies=False,
        auto_cookies=False,
        downloads_dir=tmp_path,
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "Mi lista (2 entradas)" in out
    assert "1. Uno" in out and "2. Dos" in out
    assert "Se descargará la lista completa" in out
    assert captured["config"]["outtmpl"] == downloader.playlist_output_template()


def test_iter_formats_fallbacks():
    assert downloader.iter_formats({}) == []
    assert downloader.iter_formats({"url": "u"}) == [{"url": "u"}]
    assert downloader.iter_formats({"formats": [None, {"a": 1}]}) == [{"a": 1}]


def test_list_qualities_skips_storyboard_and_keeps_best_duplicate():
    info = {
        "formats": [
            {"height": 720, "vcodec": "avc1.64001f", "fps": 60, "filesize": 1000},
            {"height": 720, "vcodec": "vp9", "fps": 30, "filesize": 500},
            {"height": 480, "vcodec": "vp9", "fps": 30},
            {"height": 360, "vcodec": "avc1", "format_note": "storyboard"},
            {"height": "240", "vcodec": "avc1", "fps": 24},
        ]
    }

    qualities = downloader.list_qualities(info)

    assert [q.height for q in qualities] == [720, 480, 240]
    assert qualities[0].codec == "avc1"
    assert qualities[1].codec == "vp9"


def test_build_download_config_minimal(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "_js_runtimes", dict)

    config = downloader.build_download_config(downloads_dir=tmp_path, concurrent_fragments=0)

    assert "js_runtimes" not in config
    assert config["concurrent_fragment_downloads"] == 1
    assert config["format"] == "bestvideo+bestaudio/best"
    assert "cookiefile" not in config
    assert "http_headers" not in config
    assert "hls_use_mpegts" not in config
    assert "postprocessors" not in config


def test_fetch_info_success_and_empty(monkeypatch):
    configs: list[dict] = []

    class YDL(_FakeYDL):
        def __init__(self, config):
            super().__init__(config)
            configs.append(config)

        def extract_info(self, url, download=False):
            assert download is False
            return {"title": url} if "ok" in url else None

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", YDL)

    assert downloader.fetch_info("ok") == {"title": "ok"}
    assert downloader.fetch_info("vacio") == {}
    assert configs[0]["quiet"] is True


def test_fetch_info_wraps_download_error(monkeypatch):
    class YDL(_FakeYDL):
        def extract_info(self, *_args, **_kwargs):
            raise DownloadError("boom")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", YDL)

    with pytest.raises(downloader.InfoError):
        downloader.fetch_info("u")


def test_download_media_success(monkeypatch):
    calls: list[list[str]] = []

    class YDL(_FakeYDL):
        def download(self, urls):
            calls.append(urls)

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", YDL)

    assert downloader.download_media("u", {"quiet": True}) is True
    assert calls == [["u"]]


def test_download_media_reports_errors(monkeypatch, capsys):
    class Failing(_FakeYDL):
        def download(self, _urls):
            raise DownloadError("sin red")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", Failing)

    assert downloader.download_media("u", {}) is False
    assert "Error durante la descarga" in capsys.readouterr().out

    class Broken(_FakeYDL):
        def download(self, _urls):
            raise RuntimeError("raro")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", Broken)

    assert downloader.download_media("u", {}) is False
    assert "Error inesperado" in capsys.readouterr().out


def test_download_media_result_returns_error(monkeypatch):
    class Failing(_FakeYDL):
        def download(self, _urls):
            raise DownloadError("sin red")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", Failing)

    ok, error = downloader.download_media_result("u", {})

    assert ok is False
    assert error == "sin red"


def test_prompt_returns_value_or_default(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt: "  hola  ")
    assert downloader._prompt("x") == "hola"

    monkeypatch.setattr("builtins.input", lambda _prompt: "")
    assert downloader._prompt("x", "0") == "0"

    def fail(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", fail)
    assert downloader._prompt("x", "d") == "d"


def test_select_subtitle_empty_and_choice(monkeypatch, capsys):
    monkeypatch.setattr(downloader, "_prompt", lambda *_a, **_k: pytest.fail("no debe preguntar"))
    assert downloader._select_subtitle({}) == (None, False)

    monkeypatch.setattr(downloader, "_prompt", lambda *_a, **_k: "2")
    assert downloader._select_subtitle({"es": False, "en": True}) == ("en", True)
    assert "manual" in capsys.readouterr().out

    monkeypatch.setattr(downloader, "_prompt", lambda *_a, **_k: "0")
    assert downloader._select_subtitle({"es": False}) == (None, False)


def test_select_quality_choice(monkeypatch, capsys):
    qualities = [
        downloader.Quality(height=1080, codec="h264", fps=60, filesize=1000),
        downloader.Quality(height=720, codec="h264", fps=30, filesize=500),
    ]

    monkeypatch.setattr(downloader, "_prompt", lambda *_a, **_k: "2")
    assert downloader._select_quality(qualities) == 720
    assert "1080p" in capsys.readouterr().out

    monkeypatch.setattr(downloader, "_prompt", lambda *_a, **_k: "0")
    assert downloader._select_quality(qualities) is None


def test_prompt_download_routes_jpeg_hls(monkeypatch, tmp_path: Path):
    provider = FakeProvider("jpeg-hls", code=0)
    registry = SiteRegistry([provider])

    code = downloader.prompt_download(
        "https://video.example.com/x",
        cookiefile=Path("cookies.txt"),
        height=480,
        list_formats=True,
        downloads_dir=tmp_path,
        registry=registry,
    )

    assert code == 0
    assert provider.calls["url"] == "https://video.example.com/x"
    assert provider.calls["height"] == 480
    assert provider.calls["list_formats"] is True
    assert provider.calls["interactive"] is True


def test_prompt_download_wrapped_hls_prompts_cookies(monkeypatch, tmp_path: Path):
    provider = FakeProvider("wrapped-hls")
    registry = SiteRegistry([provider])
    monkeypatch.setattr(downloader.sys, "stdin", _TTY())
    cookie = tmp_path / "cookies.txt"
    monkeypatch.setattr(downloader, "prompt_cookie_file", lambda: cookie)

    code = downloader.prompt_download(
        "https://video.example.com/x", downloads_dir=tmp_path, registry=registry
    )

    assert code == 0
    assert provider.calls["cookiefile"] == cookie


def test_prompt_download_wrapped_hls_skips_cookie_prompt_when_best(monkeypatch, tmp_path: Path):
    provider = FakeProvider("wrapped-hls")
    registry = SiteRegistry([provider])
    monkeypatch.setattr(downloader, "prompt_cookie_file", lambda: pytest.fail("no debe preguntar"))

    code = downloader.prompt_download(
        "https://video.example.com/x",
        assume_yes=True,
        best=True,
        downloads_dir=tmp_path,
        registry=registry,
    )

    assert code == 0
    assert provider.calls["cookiefile"] is None


@pytest.mark.parametrize("failure", ["exception", "nonzero"])
def test_prompt_download_falls_back_when_specialized_provider_fails(
    monkeypatch, tmp_path: Path, capsys, failure: str
):
    error = (
        RuntimeError("La fuente no parece un HLS de segmentos MPEG-TS")
        if failure == "exception"
        else None
    )
    provider = FakeProvider("jpeg-hls", code=1 if failure == "nonzero" else 0, error=error)
    registry = SiteRegistry([provider])
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: INFO)
    captured: dict = {}

    def fake_download(url, config):
        captured["url"] = url
        return True, None

    monkeypatch.setattr(downloader, "download_media_result", fake_download)

    code = downloader.prompt_download(
        "https://example.com/v",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        auto_cookies=False,
        downloads_dir=tmp_path,
        registry=registry,
    )

    out = capsys.readouterr().out.lower()
    assert code == 0
    assert captured["url"] == "https://example.com/v"
    assert "proveedor especializado falló" in out
    assert "descargador genérico" in out


def test_prompt_download_generic_list_formats(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda _url, _cookie=None: INFO)
    monkeypatch.setattr(downloader, "download_media", lambda *_a, **_k: pytest.fail("no descargar"))

    code = downloader.prompt_download(
        "https://example.com/v", list_formats=True, downloads_dir=tmp_path
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "RESOLUCIONES DISPONIBLES" in out
    assert "1080p" in out and "720p" in out


def test_prompt_download_list_formats_without_video(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: {"title": "Vacio"})

    code = downloader.prompt_download(
        "https://example.com/v", list_formats=True, downloads_dir=tmp_path
    )

    assert code == 0
    assert "No se detectaron formatos" in capsys.readouterr().out


def test_prompt_download_list_formats_info_error(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())

    def fail(*_args, **_kwargs):
        raise downloader.InfoError("sin datos")

    monkeypatch.setattr(downloader, "fetch_info", fail)

    code = downloader.prompt_download(
        "https://example.com/v", list_formats=True, downloads_dir=tmp_path
    )

    assert code == 1
    assert "No se pudo obtener" in capsys.readouterr().out


def test_prompt_download_reports_info_error(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())

    def fail(*_args, **_kwargs):
        raise downloader.InfoError("sin datos")

    monkeypatch.setattr(downloader, "fetch_info", fail)

    code = downloader.prompt_download(
        "https://example.com/v", ask_cookies=False, downloads_dir=tmp_path
    )

    assert code == 1
    assert "No se pudo obtener" in capsys.readouterr().out


def test_prompt_download_reports_unexpected_info_error(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())

    def fail(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(downloader, "fetch_info", fail)

    code = downloader.prompt_download("https://example.com/v", downloads_dir=tmp_path)

    assert code == 1
    assert "Error inesperado" in capsys.readouterr().out


def test_prompt_download_interactive_flow(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader.sys, "stdin", _TTY())
    cookie = tmp_path / "cookies.txt"
    monkeypatch.setattr(downloader, "prompt_cookie_file", lambda: cookie)
    captured: dict = {}

    def fake_fetch(_url, cookiefile=None):
        captured["cookie"] = cookiefile
        return INFO

    monkeypatch.setattr(downloader, "fetch_info", fake_fetch)
    monkeypatch.setattr(
        downloader,
        "download_media_result",
        lambda _url, config: (captured.update(config=config) or True, None),
    )
    answers = iter(["1", "0", "2", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    code = downloader.prompt_download("https://example.com/v", downloads_dir=tmp_path)

    assert code == 0
    assert captured["cookie"] == cookie
    config = captured["config"]
    assert config["format"] == "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    assert "subtitleslangs" not in config


def test_prompt_download_interactive_audio(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: INFO)
    captured: dict = {}
    monkeypatch.setattr(
        downloader,
        "download_media_result",
        lambda _url, config: (captured.update(config=config) or True, None),
    )
    answers = iter(["2", "0", "s"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    code = downloader.prompt_download(
        "https://example.com/v", ask_cookies=False, downloads_dir=tmp_path
    )

    assert code == 0
    assert captured["config"]["format"] == "bestaudio/best"
    assert captured["config"]["postprocessors"][0]["preferredcodec"] == "mp3"


def test_prompt_download_interactive_cancel(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: INFO)
    monkeypatch.setattr(
        downloader, "download_media_result", lambda *_a, **_k: pytest.fail("no descargar")
    )
    answers = iter(["1", "0", "1", "n"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    code = downloader.prompt_download(
        "https://example.com/v", ask_cookies=False, downloads_dir=tmp_path
    )

    assert code == 0
    assert "Descarga cancelada" in capsys.readouterr().out


def test_prompt_download_adds_scheme(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    captured: dict = {}
    monkeypatch.setattr(
        downloader,
        "fetch_info",
        lambda url, _cookie=None: captured.update(url=url) or INFO,
    )
    monkeypatch.setattr(downloader, "download_media_result", lambda *_a, **_k: (True, None))

    code = downloader.prompt_download(
        "example.com/v",
        assume_yes=True,
        best=True,
        ask_cookies=False,
        downloads_dir=tmp_path,
    )

    assert code == 0
    assert captured["url"] == "https://example.com/v"


def test_prompt_download_requires_url(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr("builtins.input", lambda _prompt: "")

    assert downloader.prompt_download(downloads_dir=tmp_path) == 2
    assert "No se indicó" in capsys.readouterr().out


def test_quick_download_delegates(monkeypatch, tmp_path: Path):
    captured: dict = {}
    monkeypatch.setattr(
        downloader,
        "prompt_download",
        lambda url=None, **kwargs: captured.update(url=url, **kwargs) or 9,
    )
    cookie = tmp_path / "cookies.txt"

    code = downloader.quick_download("u", audio=True, cookiefile=cookie, downloads_dir=tmp_path)

    assert code == 9
    assert captured["url"] == "u"
    assert captured["ask_cookies"] is False
    assert captured["assume_yes"] is True
    assert captured["best"] is True
    assert captured["audio"] is True
    assert captured["cookiefile"] == cookie


def test_info_to_dict_summarizes_ytdlp_info():
    data = downloader.info_to_dict(INFO, "https://example.com/v")

    assert data["url"] == "https://example.com/v"
    assert data["title"] == "Demo"
    assert data["uploader"] == "Canal"
    assert data["duration"] == 61
    assert [fmt["height"] for fmt in data["formats"]] == [1080, 720]
    assert data["formats"][0]["label"].startswith("1080p")
    assert data["subtitles"] == ["es"]
    assert data["automatic_captions"] == ["de", "en", "es"]
    assert data["subtitle_tracks"] == [
        {
            "language": "en",
            "name": None,
            "automatic": True,
            "forced": False,
            "formats": ["vtt"],
        },
        {
            "language": "es",
            "name": None,
            "automatic": False,
            "forced": False,
            "formats": ["vtt"],
        },
    ]


def test_subtitle_tracks_info_detects_forced_and_names():
    tracks = downloader.subtitle_tracks_info(
        {
            "subtitles": {
                "en": [{"ext": "vtt", "name": "English (forced)"}],
            },
            "automatic_captions": {"en": [{"ext": "vtt"}]},
        }
    )

    assert tracks == [
        {
            "language": "en",
            "name": "English (forced)",
            "automatic": False,
            "forced": True,
            "formats": ["vtt"],
        }
    ]


def test_info_to_dict_uses_channel_and_webpage_url():
    data = downloader.info_to_dict({"channel": "Canal", "webpage_url": "https://x", "formats": []})

    assert data["url"] == "https://x"
    assert data["uploader"] == "Canal"
    assert data["formats"] == []
    assert data["subtitles"] == []


def test_info_to_dict_describes_direct_media():
    data = downloader.info_to_dict(
        {
            "url": "https://cdn.example/video.mp4",
            "ext": "mp4",
            "format": "mp4 - unknown",
            "format_id": "mp4",
            "filesize_approx": 123,
            "formats": [{"format_id": "mp4", "vcodec": None}],
        }
    )

    assert data["formats"] == [
        {
            "height": None,
            "codec": None,
            "fps": None,
            "filesize": 123,
            "label": "mp4 - unknown",
        }
    ]
    assert downloader.info_to_dict({"url": "x", "vcodec": "none"})["formats"] == []


def test_probe_formats_routes_special_providers(monkeypatch):
    jpeg_provider = FakeProvider(
        "jpeg-hls", suffix="/m", probe_result={"site": "jpeg-hls", "url": "https://x/m"}
    )
    wrapped_provider = FakeProvider("wrapped-hls", suffix="/j")
    registry = SiteRegistry([wrapped_provider, jpeg_provider])

    assert downloader.probe_formats("https://x/m", registry=registry) == {
        "site": "jpeg-hls",
        "url": "https://x/m",
    }
    data = downloader.probe_formats(
        "https://x/j", cookiefile=Path("c.txt"), server="segment-server", registry=registry
    )
    assert data["cookie"] == Path("c.txt")
    assert data["server"] == "segment-server"


def test_probe_formats_falls_back_when_specialized_provider_fails(monkeypatch, capsys):
    provider = FakeProvider(
        "jpeg-hls",
        error=RuntimeError("La fuente no parece un HLS de segmentos MPEG-TS"),
    )
    registry = SiteRegistry([provider])
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: INFO)

    data = downloader.probe_formats("https://example.com/v", registry=registry)

    out = capsys.readouterr().out.lower()
    assert data["title"] == "Demo"
    assert "proveedor especializado falló" in out
    assert "descargador genérico" in out


def test_probe_formats_uses_ytdlp_for_generic_urls(monkeypatch):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())
    monkeypatch.setattr(downloader, "fetch_info", lambda *_a, **_k: INFO)

    data = downloader.probe_formats("https://example.com/v")

    assert data["title"] == "Demo"
    assert [fmt["height"] for fmt in data["formats"]] == [1080, 720]


def test_version_tuple_and_ytdlp_minimum():
    assert downloader.version_tuple("2026.11.23") == (2026, 11, 23)
    assert downloader.version_tuple("2026.11.23.232705.dev0") == (2026, 11, 23, 232705)
    assert downloader.version_tuple("NO INSTALADO") == ()

    assert downloader.ytdlp_version_ok("2026.11.23")
    assert downloader.ytdlp_version_ok("2026.12.1")
    assert not downloader.ytdlp_version_ok("2026.7.4")
    assert not downloader.ytdlp_version_ok("NO INSTALADO")


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Sign in to confirm you're not a bot", "verificación de cuenta"),
        ("The page needs to be reloaded", "reproductor"),
        ("Requested format is not available", "SABR"),
        ("n challenge solving failed", "EJS"),
        ("JavaScript runtime is missing", "EJS"),
        ("cookies have expired", "caducado"),
    ],
)
def test_error_hint_recognizes_youtube_errors(message, expected):
    hint = downloader.error_hint(message)

    assert hint is not None
    assert expected in hint


def test_error_hint_ignores_unknown_errors():
    assert downloader.error_hint("sin datos") is None
    assert downloader.with_hint("sin datos") == "sin datos"


def test_with_hint_appends_suggestion():
    text = downloader.with_hint("The page needs to be reloaded")

    assert text.startswith("The page needs to be reloaded")
    assert "Sugerencia:" in text


def test_download_media_adds_youtube_hint(monkeypatch, capsys):
    class Failing(_FakeYDL):
        def download(self, _urls):
            raise DownloadError("Requested format is not available")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", Failing)

    assert downloader.download_media("u", {}) is False
    out = capsys.readouterr().out
    assert "Sugerencia:" in out
    assert "SABR" in out


def test_prompt_download_adds_youtube_hint(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(downloader, "_default_site_registry", lambda: SiteRegistry())

    def fail(*_args, **_kwargs):
        raise downloader.InfoError("The page needs to be reloaded")

    monkeypatch.setattr(downloader, "fetch_info", fail)

    code = downloader.prompt_download(
        "https://example.com/v", ask_cookies=False, downloads_dir=tmp_path
    )

    assert code == 1
    assert "Sugerencia:" in capsys.readouterr().out
