"""Tests de la interfaz de línea de comandos."""

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from vd import cli, diagnostics, downloader, web
from vd.models import SubtitleChoice
from vd.util import FFmpegError, ToolError


def test_parser_probe_requires_url():
    parser = cli.build_parser()
    args = parser.parse_args(["probe", "https://example.com/video"])
    assert args.command == "probe"
    assert args.url == "https://example.com/video"
    assert args.cookies is None
    assert args.json_output is False
    assert args.server is None

    args = parser.parse_args(
        ["probe", "https://example.com/video", "--json", "--server", "segment-server"]
    )
    assert args.json_output is True
    assert args.server == "segment-server"


def test_parser_web_defaults_and_options():
    parser = cli.build_parser()

    args = parser.parse_args(["web"])
    assert args.command == "web"
    assert args.port == 0
    assert args.no_browser is False

    args = parser.parse_args(["web", "--port", "9000", "--no-browser"])
    assert args.port == 9000
    assert args.no_browser is True


def test_main_web_dispatches(monkeypatch):
    captured: dict = {}

    def fake_run(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(web, "run", fake_run)

    assert cli.main(["web", "--port", "9000", "--no-browser"]) == 0
    assert captured["port"] == 9000
    assert captured["open_browser"] is False
    assert isinstance(captured["settings"], cli.Settings)


def test_main_download_passes_auto_subs(monkeypatch):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    code = cli.main(["download", "https://example.com/video", "-y", "--subs", "en", "--auto-subs"])

    assert code == 0
    assert captured["subtitles"].tracks == (SubtitleChoice(language="en", automatic=True),)
    assert captured["auto_cookies"] is True


def test_main_download_parses_multiple_subtitle_modes(monkeypatch):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    code = cli.main(
        [
            "download",
            "https://example.com/video",
            "-y",
            "--write-subs",
            "--sub-langs",
            "es,en",
            "--write-auto-subs",
            "--sub-langs",
            "ja",
            "--sub-format",
            "srt",
            "--embed-subs",
        ]
    )

    assert code == 0
    assert captured["subtitles"].tracks == (
        SubtitleChoice(language="es"),
        SubtitleChoice(language="en"),
        SubtitleChoice(language="ja", automatic=True),
    )
    assert captured["subtitles"].format == "srt"
    assert captured["subtitles"].embed is True


def test_main_download_explicit_no_cookies_disables_auto(monkeypatch):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    code = cli.main(["download", "https://youtu.be/abc", "-y", "--cookies", "none"])

    assert code == 0
    assert captured["cookiefile"] is None
    assert captured["auto_cookies"] is False


def test_main_probe_lists_formats(monkeypatch):
    captured: dict = {}

    def fake_prompt(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    code = cli.main(["probe", "https://example.com/video", "-c", "x", "--server", "segment-server"])

    assert code == 0
    assert captured["url"] == "https://example.com/video"
    assert captured["assume_yes"] is True
    assert captured["best"] is True
    assert captured["list_formats"] is True
    assert captured["server"] == "segment-server"
    assert captured["cookiefile"] is not None
    assert captured["auto_cookies"] is False


def test_main_probe_json_prints_payload(monkeypatch, capsys):
    captured: dict = {}

    def fake_probe(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return {"url": url, "title": "Demo", "formats": [{"height": 720}]}

    monkeypatch.setattr(downloader, "probe_formats", fake_probe)

    code = cli.main(
        ["probe", "https://example.com/video", "--json", "-c", "x", "--server", "segment-server"]
    )

    assert code == 0
    assert captured["url"] == "https://example.com/video"
    assert captured["server"] == "segment-server"
    assert captured["cookiefile"] is not None
    assert captured["auto_cookies"] is False
    assert json.loads(capsys.readouterr().out) == {
        "url": "https://example.com/video",
        "title": "Demo",
        "formats": [{"height": 720}],
    }


def test_main_probe_json_reports_error(monkeypatch, capsys):
    def fail(*_args, **_kwargs):
        raise RuntimeError("sin datos")

    monkeypatch.setattr(downloader, "probe_formats", fail)

    code = cli.main(["probe", "https://example.com/video", "--json"])

    assert code == 1
    assert json.loads(capsys.readouterr().out) == {
        "url": "https://example.com/video",
        "error": "sin datos",
    }


def test_main_probe_json_adds_hint_for_known_errors(monkeypatch, capsys):
    def fail(*_args, **_kwargs):
        raise RuntimeError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(downloader, "probe_formats", fail)

    code = cli.main(["probe", "https://example.com/video", "--json"])

    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "Sign in to confirm you're not a bot"
    assert "verificación de cuenta" in payload["hint"]


def test_main_download_dispatches_all_options(monkeypatch):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    code = cli.main(
        [
            "download",
            "https://example.com/video",
            "-y",
            "-q",
            "720",
            "--audio",
            "-F",
            "--server",
            "segment-server",
            "-o",
            "salida",
        ]
    )

    assert code == 0
    assert captured["url"] == "https://example.com/video"
    assert captured["assume_yes"] is True
    assert captured["best"] is True
    assert captured["ask_cookies"] is False
    assert captured["height"] == 720
    assert captured["audio"] is True
    assert captured["list_formats"] is True
    assert captured["server"] == "segment-server"
    assert captured["downloads_dir"] == Path("salida")
    assert captured["auto_cookies"] is True
    assert captured["playlist"] == "ask"
    assert captured["playlist_items"] is None


def test_main_download_playlist_options(monkeypatch):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    assert cli.main(["download", "https://example.com/list", "--no-playlist"]) == 0
    assert captured["playlist"] == "single"

    assert cli.main(["download", "https://example.com/list", "--playlist"]) == 0
    assert captured["playlist"] == "all"

    assert (
        cli.main(
            [
                "download",
                "https://example.com/list",
                "--playlist-items",
                "1, 3-5",
            ]
        )
        == 0
    )
    assert captured["playlist_items"] == ["1", "3-5"]


def test_main_download_only_new_and_archive(monkeypatch, tmp_path: Path):
    captured: dict = {}

    def fake_prompt(url=None, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(downloader, "prompt_download", fake_prompt)

    assert (
        cli.main(
            [
                "download",
                "https://example.com/list",
                "--only-new",
                "-o",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert captured["archive"] == downloader.archive_path(tmp_path)

    archive = tmp_path / "otro" / "archivo.txt"
    assert (
        cli.main(
            [
                "download",
                "https://example.com/list",
                "--download-archive",
                str(archive),
            ]
        )
        == 0
    )
    assert captured["archive"] == archive


def test_main_download_requires_url_when_not_tty(monkeypatch):
    class _Stdin:
        def isatty(self) -> bool:
            return False

    monkeypatch.setattr(cli.sys, "stdin", _Stdin())

    with pytest.raises(SystemExit) as exc:
        cli.main(["download"])

    assert exc.value.code == 2


def test_main_convert_dispatches_all_options(monkeypatch):
    captured: dict = {}

    def fake_convert(path=None, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(cli.converter, "convert", fake_convert)

    code = cli.main(
        [
            "convert",
            "entrada.mp4",
            "-r",
            "720",
            "-f",
            "mkv",
            "-a",
            "mp3",
            "--compress",
            "28",
            "--trim",
            "1",
            "5",
            "--info",
        ]
    )

    assert code == 0
    assert captured["path"] == "entrada.mp4"
    assert captured["resolution"] == 720
    assert captured["fmt"] == "mkv"
    assert captured["audio"] == "mp3"
    assert captured["compress_crf"] == 28
    assert captured["trim_range"] == (1.0, 5.0)
    assert captured["show_info"] is True


def test_parser_convert_accepts_mp4_format():
    parser = cli.build_parser()

    args = parser.parse_args(["convert", "video.mkv", "-f", "mp4"])

    assert args.fmt == "mp4"


def test_parser_convert_output_and_name():
    parser = cli.build_parser()

    args = parser.parse_args(["convert", "video.mp4", "-o", "salida", "--name", "corto"])

    assert args.output == Path("salida")
    assert args.name == "corto"

    defaults = parser.parse_args(["convert", "video.mp4"])
    assert defaults.output is None
    assert defaults.name is None


def test_main_convert_passes_output_selection(monkeypatch):
    captured: dict = {}

    def fake_convert(path=None, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(cli.converter, "convert", fake_convert)

    code = cli.main(["convert", "entrada.mp4", "--output", "salida", "--name", "corto"])

    assert code == 0
    assert captured["output_dir"] == Path("salida")
    assert captured["output_name"] == "corto"


def test_main_check_and_menu_dispatch(monkeypatch):
    monkeypatch.setattr(cli, "_check", lambda *_args: 7)
    monkeypatch.setattr(cli, "_menu", lambda: 3)

    assert cli.main(["check"]) == 7
    assert cli.main([]) == 3
    assert cli.main(["menu"]) == 3


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ToolError("falta ffmpeg"), 1), (FFmpegError("falló"), 1), (KeyboardInterrupt(), 130)],
)
def test_main_maps_errors_to_exit_codes(monkeypatch, error, expected):
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(downloader, "prompt_download", fail)

    assert cli.main(["probe", "https://example.com/video"]) == expected


def test_menu_dispatches_each_option(monkeypatch):
    answers = iter(["1", "2", "3", "4", "5", "9", "0"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    called: list[str] = []
    monkeypatch.setattr(downloader, "prompt_download", lambda: called.append("download"))
    monkeypatch.setattr(downloader, "quick_download", lambda: called.append("quick"))
    monkeypatch.setattr(cli.converter, "convert", lambda: called.append("convert"))
    monkeypatch.setattr(cli, "_check", lambda: called.append("check"))
    monkeypatch.setattr(web, "run", lambda: called.append("web"))

    assert cli._menu() == 0
    assert called == ["download", "quick", "convert", "check", "web"]


def test_menu_returns_zero_on_eof(monkeypatch):
    def fail(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", fail)

    assert cli._menu() == 0


def test_check_reports_missing_tools(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(diagnostics, "package_version", lambda _name: "1.0")
    monkeypatch.setattr(diagnostics, "DOWNLOADS_DIR", tmp_path)
    monkeypatch.setattr(diagnostics, "COOKIES_DIR", tmp_path / "cookies")
    monkeypatch.setattr(diagnostics.shutil, "which", lambda _name: None)
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    assert cli._check() == 1

    out = capsys.readouterr().out
    assert "ffmpeg: NO ENCONTRADO" in out
    assert "ffprobe: NO ENCONTRADO" in out
    assert "curl_cffi: 1.0" in out
    assert "chromium: NO DISPONIBLE (falta playwright)" in out
    assert "Espacio libre:" in out


def _patch_youtube_check(
    monkeypatch,
    tmp_path: Path,
    versions: dict[str, str],
    *,
    node: bool = True,
    node_version: str = "v22.1.0",
    cookies: bool = True,
):
    monkeypatch.setattr(diagnostics, "package_version", lambda name: versions.get(name, "1.0"))
    monkeypatch.setattr(diagnostics, "DOWNLOADS_DIR", tmp_path)
    cookie_dir = tmp_path / "cookies"
    cookie_dir.mkdir()
    if cookies:
        (cookie_dir / "youtube_cookies.txt").write_text(
            "# Netscape HTTP Cookie File\n", encoding="utf-8"
        )
    monkeypatch.setattr(diagnostics, "COOKIES_DIR", cookie_dir)

    if node:
        node_path = tmp_path / "node.exe"
        node_path.write_bytes(b"x")
        monkeypatch.setattr(
            diagnostics.shutil,
            "which",
            lambda name: str(node_path) if name == "node" else "C:/bin/tool",
        )

        class Result:
            returncode = 0
            stdout = node_version + "\n"

        monkeypatch.setattr(diagnostics.subprocess, "run", lambda *_a, **_k: Result())
    else:
        monkeypatch.setattr(
            diagnostics.shutil, "which", lambda name: None if name == "node" else "C:/bin/tool"
        )

    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)


def test_check_reports_youtube_ready(monkeypatch, tmp_path: Path, capsys):
    _patch_youtube_check(
        monkeypatch,
        tmp_path,
        {"yt-dlp": "2026.11.23", "yt-dlp-ejs": "0.8.0"},
    )

    assert cli._check() == 0
    out = capsys.readouterr().out
    assert "yt-dlp-ejs: 0.8.0" in out
    assert "versión: v22.1.0" in out
    assert "YouTube: listo (yt-dlp, yt-dlp-ejs, Node.js y cookies)" in out


def test_check_reports_youtube_missing_dependencies(monkeypatch, tmp_path: Path, capsys):
    _patch_youtube_check(
        monkeypatch,
        tmp_path,
        {"yt-dlp": "2026.7.4", "yt-dlp-ejs": "NO INSTALADO"},
        node=False,
    )

    assert cli._check() == 0
    out = capsys.readouterr().out
    assert "AVISO: se recomienda yt-dlp >= 2026.11.23" in out
    assert "yt-dlp-ejs: NO INSTALADO" in out
    assert "YouTube: faltan yt-dlp >= 2026.11.23, yt-dlp-ejs, Node.js 20+" in out


def test_check_warns_about_old_node(monkeypatch, tmp_path: Path, capsys):
    _patch_youtube_check(
        monkeypatch,
        tmp_path,
        {"yt-dlp": "2026.11.23", "yt-dlp-ejs": "0.8.0"},
        node_version="v18.20.0",
    )

    assert cli._check() == 0
    out = capsys.readouterr().out
    assert "versión: v18.20.0" in out
    assert "AVISO: se recomienda Node.js 20+" in out
    assert "YouTube: faltan Node.js 20+" in out


def test_check_reports_missing_ytdlp(monkeypatch, tmp_path: Path, capsys):
    _patch_youtube_check(
        monkeypatch,
        tmp_path,
        {"yt-dlp": "NO INSTALADO", "yt-dlp-ejs": "0.8.0"},
        node_version="",
    )

    assert cli._check() == 0
    out = capsys.readouterr().out
    assert "yt-dlp: NO INSTALADO" in out
    assert "versión:" not in out
    assert "YouTube: faltan yt-dlp" in out


def test_check_reports_missing_youtube_cookies(monkeypatch, tmp_path: Path, capsys):
    _patch_youtube_check(
        monkeypatch,
        tmp_path,
        {"yt-dlp": "2026.11.23", "yt-dlp-ejs": "0.8.0"},
        cookies=False,
    )

    assert cli._check() == 0
    out = capsys.readouterr().out
    assert "youtube_cookies.txt: no encontrado" in out
    assert "YouTube: dependencias listas; faltan cookies" in out


def test_package_version_handles_installed_and_missing(monkeypatch):
    monkeypatch.setattr(diagnostics, "version", lambda name: f"{name} 1.2")
    assert diagnostics.package_version("yt-dlp") == "yt-dlp 1.2"

    def missing(_name):
        raise diagnostics.PackageNotFoundError

    monkeypatch.setattr(diagnostics, "version", missing)
    assert diagnostics.package_version("yt-dlp") == "NO INSTALADO"


def test_run_diagnostics_captures_output(monkeypatch):
    def fake(_settings=None):
        print("ffmpeg: ok")
        return 1

    monkeypatch.setattr(diagnostics, "check_diagnostics", fake)

    assert diagnostics.run_diagnostics() == {"ok": False, "text": "ffmpeg: ok\n"}


def _patch_playwright(monkeypatch, factory):
    api = types.ModuleType("playwright.sync_api")
    api.sync_playwright = factory
    package = types.ModuleType("playwright")
    package.sync_api = api
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)


def _patch_check_environment(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(diagnostics, "package_version", lambda _name: "1.0")
    monkeypatch.setattr(diagnostics, "DOWNLOADS_DIR", tmp_path)
    monkeypatch.setattr(diagnostics, "COOKIES_DIR", tmp_path / "cookies")
    monkeypatch.setattr(diagnostics.shutil, "which", lambda _name: "C:/bin/tool")


def test_check_reports_installed_chromium(monkeypatch, tmp_path: Path, capsys):
    chromium = tmp_path / "chrome.exe"
    chromium.write_bytes(b"x")

    class Browser:
        executable_path = str(chromium)

    class Playwright:
        chromium = Browser()

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    _patch_playwright(monkeypatch, lambda: Playwright())
    _patch_check_environment(monkeypatch, tmp_path)

    assert cli._check() == 0
    assert f"chromium: {chromium}" in capsys.readouterr().out


def test_check_reports_missing_chromium(monkeypatch, tmp_path: Path, capsys):
    class Browser:
        executable_path = str(tmp_path / "no-instalado.exe")

    class Playwright:
        chromium = Browser()

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    _patch_playwright(monkeypatch, lambda: Playwright())
    _patch_check_environment(monkeypatch, tmp_path)

    assert cli._check() == 0
    assert "NO INSTALADO (playwright install chromium)" in capsys.readouterr().out


def test_check_reports_chromium_error(monkeypatch, tmp_path: Path, capsys):
    def boom():
        raise RuntimeError("driver roto")

    _patch_playwright(monkeypatch, boom)
    _patch_check_environment(monkeypatch, tmp_path)

    assert cli._check() == 0
    assert "chromium: error al comprobar (driver roto)" in capsys.readouterr().out


def test_check_reports_download_dir_error(monkeypatch, tmp_path: Path, capsys):
    _patch_check_environment(monkeypatch, tmp_path)
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    def fail(_path):
        raise OSError("sin acceso")

    monkeypatch.setattr(diagnostics.shutil, "disk_usage", fail)

    assert cli._check() == 0
    assert "No se pudo acceder a la carpeta de descargas" in capsys.readouterr().out


def test_configure_stdio_skips_windows_block(monkeypatch):
    calls: list[dict] = []

    class Stream:
        def reconfigure(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setattr(cli.sys, "stdout", Stream())
    monkeypatch.setattr(cli.sys, "stderr", Stream())

    cli._configure_stdio()

    assert calls == [
        {"encoding": "utf-8", "errors": "replace"},
        {"encoding": "utf-8", "errors": "replace"},
    ]


def test_configure_stdio_ignores_streams_without_reconfigure(monkeypatch):
    class Stream:
        pass

    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setattr(cli.sys, "stdout", Stream())
    monkeypatch.setattr(cli.sys, "stderr", Stream())

    cli._configure_stdio()


def test_main_prints_help_for_unknown_command(monkeypatch, capsys):
    class Parser:
        def parse_args(self, _argv):
            return SimpleNamespace(command="desconocido")

        def print_help(self):
            print("AYUDA")

    monkeypatch.setattr(cli, "build_parser", lambda *_args: Parser())

    assert cli.main([]) == 2
    assert "AYUDA" in capsys.readouterr().out


def test_main_module_runs_cli(monkeypatch):
    import runpy

    monkeypatch.setattr(cli, "main", lambda: 7)

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("vd", run_name="__main__")

    assert exc.value.code == 7


def test_parser_clean_defaults_and_options():
    parser = cli.build_parser()

    args = parser.parse_args(["clean"])
    assert args.command == "clean"
    assert args.paths == []
    assert args.older_than == "7d"
    assert args.dry_run is False
    assert args.cache is False

    args = parser.parse_args(["clean", "otra", "--older-than", "30d", "--dry-run", "--cache"])
    assert args.paths == [Path("otra")]
    assert args.older_than == "30d"
    assert args.dry_run is True
    assert args.cache is True


def test_main_clean_dispatches(monkeypatch, capsys):
    from vd import cleaner

    captured = {}

    def fake_clean(roots, **kwargs):
        captured["roots"] = roots
        captured.update(kwargs)
        return cleaner.CleanResult(roots=list(roots), older_than=0, dry_run=kwargs["dry_run"])

    monkeypatch.setattr(cleaner, "clean", fake_clean)
    monkeypatch.setattr(cleaner, "format_report", lambda result: "RESUMEN")

    assert cli.main(["clean", "salida", "--older-than", "12h", "--dry-run"]) == 0
    assert captured["roots"] == [Path("salida")]
    assert captured["older_than"] == "12h"
    assert captured["dry_run"] is True
    assert captured["include_rests"] is True
    assert "RESUMEN" in capsys.readouterr().out


def test_main_clean_uses_downloads_by_default(monkeypatch):
    from vd import cleaner

    captured = {}

    def fake_clean(roots, **kwargs):
        captured["roots"] = roots
        return cleaner.CleanResult(roots=list(roots), older_than=0, dry_run=False)

    monkeypatch.setattr(cleaner, "clean", fake_clean)
    monkeypatch.setattr(cleaner, "format_report", lambda result: "RESUMEN")

    assert cli.main(["clean"]) == 0
    assert captured["roots"] == [cli.DOWNLOADS_DIR]


def test_main_clean_cache_only_and_errors(monkeypatch, capsys):
    from vd import cleaner

    result = cleaner.CleanResult(roots=[Path("x")], older_than=0, dry_run=False)
    result.errors.append({"path": "x", "error": "fallo"})
    monkeypatch.setattr(cleaner, "clean", lambda roots, **kwargs: result)
    monkeypatch.setattr(cleaner, "format_report", lambda value: "RESUMEN")

    assert cli.main(["clean", "--cache"]) == 1
    assert "RESUMEN" in capsys.readouterr().out


def test_main_clean_rejects_bad_age(monkeypatch, capsys):
    from vd import cleaner

    def fail(*_args, **_kwargs):
        raise ValueError("usa 7d")

    monkeypatch.setattr(cleaner, "clean", fail)

    assert cli.main(["clean", "--older-than", "mal"]) == 2
    assert "Antigüedad no válida" in capsys.readouterr().err
