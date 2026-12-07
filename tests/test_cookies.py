"""Tests de selección y conversión de cookies."""

from pathlib import Path

import pytest

from vd import cookies
from vd.config import COOKIE_PRESETS


def test_resolve_cookie_arg_none_values():
    for value in (None, "", "none", "NO", " ninguno ", "-"):
        assert cookies.resolve_cookie_arg(value) is None


@pytest.mark.parametrize("value", ["x", "X", "twitter", "x/twitter", "  x  "])
def test_resolve_cookie_arg_x_aliases(value):
    assert cookies.resolve_cookie_arg(value) == COOKIE_PRESETS["1"][1]


@pytest.mark.parametrize("value", ["youtube", "yt", "YouTube"])
def test_resolve_cookie_arg_youtube_aliases(value):
    assert cookies.resolve_cookie_arg(value) == COOKIE_PRESETS["2"][1]


def test_resolve_cookie_arg_returns_custom_path():
    assert cookies.resolve_cookie_arg("cookies/mias.txt") == Path("cookies/mias.txt")


def test_resolve_cookie_arg_expands_home():
    result = cookies.resolve_cookie_arg("~/cookies.txt")
    assert result == Path.home() / "cookies.txt"


def test_resolve_cookie_arg_uses_injected_presets(tmp_path: Path):
    target = tmp_path / "youtube.txt"
    presets = {"2": ("YouTube", target)}

    assert cookies.resolve_cookie_arg("youtube", presets=presets) == target


def test_cookie_choices_uses_injected_presets(tmp_path: Path):
    x_cookie = tmp_path / "x_cookies.txt"
    x_cookie.write_text("# vacío\n", encoding="utf-8")
    presets = {
        "1": ("X/Twitter", x_cookie),
        "2": ("YouTube", tmp_path / "youtube_cookies.txt"),
    }

    choices = cookies.cookie_choices(presets=presets)

    assert choices[0] == {"value": "x", "label": "X/Twitter", "exists": True}
    assert choices[1] == {"value": "youtube", "label": "YouTube", "exists": False}


@pytest.mark.parametrize(
    "url",
    [
        "https://youtu.be/abc",
        "https://www.youtube.com/watch?v=abc",
        "https://m.youtube.com/watch?v=abc",
        "https://music.youtube.com/watch?v=abc",
        "https://www.youtube-nocookie.com/embed/abc",
        "youtube.com/watch?v=abc",
    ],
)
def test_cookie_preset_for_url_youtube(url):
    label, alias, path = cookies.cookie_preset_for_url(url)
    assert label == COOKIE_PRESETS["2"][0]
    assert alias == "youtube"
    assert path == COOKIE_PRESETS["2"][1]


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/usuario/status/1",
        "https://www.x.com/usuario/status/1",
        "https://mobile.x.com/usuario/status/1",
        "https://twitter.com/usuario/status/1",
        "https://mobile.twitter.com/usuario/status/1",
        "https://t.co/abc",
        "x.com/usuario/status/1",
    ],
)
def test_cookie_preset_for_url_x(url):
    label, alias, path = cookies.cookie_preset_for_url(url)
    assert label == COOKIE_PRESETS["1"][0]
    assert alias == "x"
    assert path == COOKIE_PRESETS["1"][1]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/youtube.com/watch?v=1",
        "https://notyoutube.com/watch?v=1",
        "https://video.example.com/video/1/",
        "https://video.example.com/en/video",
    ],
)
def test_cookie_preset_for_url_other_sites(url):
    assert cookies.cookie_preset_for_url(url) is None


def _inputs(monkeypatch, answers):
    values = iter(answers)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(values))


def test_prompt_cookie_file_declines(monkeypatch):
    _inputs(monkeypatch, ["n"])

    assert cookies.prompt_cookie_file() is None


@pytest.mark.parametrize("answer", ["s", "S", "y", "si", "sí"])
def test_prompt_cookie_file_accepts_affirmative(monkeypatch, tmp_path: Path, answer):
    target = tmp_path / "x_cookies.txt"
    target.write_text("# vacío\n", encoding="utf-8")
    monkeypatch.setattr(cookies, "COOKIE_PRESETS", {"1": ("X/Twitter", target)})
    _inputs(monkeypatch, [answer, "1"])

    assert cookies.prompt_cookie_file(tmp_path) == target


def test_prompt_cookie_file_custom_path(monkeypatch, tmp_path: Path):
    target = tmp_path / "manual.txt"
    target.write_text("# vacío\n", encoding="utf-8")
    _inputs(monkeypatch, ["s", "3", f'"{target}"'])

    assert cookies.prompt_cookie_file(tmp_path) == target


def test_prompt_cookie_file_custom_path_empty(monkeypatch, tmp_path: Path):
    _inputs(monkeypatch, ["s", "3", ""])

    assert cookies.prompt_cookie_file(tmp_path) is None


def test_prompt_cookie_file_invalid_option(monkeypatch, tmp_path: Path, capsys):
    _inputs(monkeypatch, ["s", "9"])

    assert cookies.prompt_cookie_file(tmp_path) is None
    assert "Opción inválida" in capsys.readouterr().out


def test_prompt_cookie_file_missing_file_warns(monkeypatch, tmp_path: Path, capsys):
    target = tmp_path / "no-existe.txt"
    monkeypatch.setattr(cookies, "COOKIE_PRESETS", {"1": ("X/Twitter", target)})
    _inputs(monkeypatch, ["s", "1"])

    assert cookies.prompt_cookie_file(tmp_path / "cookies") is None
    assert "No se encontró el archivo de cookies" in capsys.readouterr().out


def test_load_netscape_cookies_missing_file(tmp_path: Path):
    assert cookies.load_netscape_cookies(tmp_path / "nope.txt") == []


def test_load_netscape_cookies_parses_and_skips_invalid(tmp_path: Path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        "\n".join(
            [
                "# Netscape HTTP Cookie File",
                "",
                ".example.com\tTRUE\t/\tTRUE\t1700000000\tsid\tabc",
                ".example.org\tFALSE\t\tFALSE\tnotanumber\tname\tvalue",
                "linea-invalida",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = cookies.load_netscape_cookies(path)

    assert len(result) == 2
    assert result[0] == {
        "name": "sid",
        "value": "abc",
        "domain": ".example.com",
        "path": "/",
        "secure": True,
        "httpOnly": False,
        "expires": 1700000000,
    }
    assert result[1]["path"] == "/"
    assert result[1]["secure"] is False
    assert "expires" not in result[1]


def test_load_netscape_cookies_accepts_float_expiry(tmp_path: Path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        ".example.com\tTRUE\t/\tFALSE\t1700000000.9\tsid\tabc\n",
        encoding="utf-8",
    )

    assert cookies.load_netscape_cookies(path)[0]["expires"] == 1700000000


def test_write_netscape_cookies_formats_fields(tmp_path: Path):
    path = tmp_path / "salida.txt"

    result = cookies.write_netscape_cookies(
        [
            {
                "name": "sid",
                "value": "abc",
                "domain": "example.com",
                "path": "/",
                "secure": True,
                "expires": 1700000000,
            },
            {
                "name": "sesion",
                "value": "xyz",
                "domain": ".example.org",
                "secure": False,
            },
        ],
        path,
    )

    assert result == path
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# Netscape HTTP Cookie File"
    assert lines[2] == ".example.com\tTRUE\t/\tTRUE\t1700000000\tsid\tabc"
    assert lines[3] == ".example.org\tTRUE\t/\tFALSE\t9999999999\tsesion\txyz"


def test_write_netscape_cookies_invalid_expiry_uses_session_value(tmp_path: Path):
    path = tmp_path / "salida.txt"

    cookies.write_netscape_cookies(
        [{"name": "a", "value": "b", "domain": "example.com", "expires": "raro"}],
        path,
    )

    assert "\t9999999999\t" in path.read_text(encoding="utf-8")


def test_write_and_load_roundtrip(tmp_path: Path):
    path = tmp_path / "roundtrip.txt"
    original = [
        {
            "name": "sid",
            "value": "abc",
            "domain": ".example.com",
            "path": "/",
            "secure": True,
            "httpOnly": False,
            "expires": 1700000000,
        }
    ]

    cookies.write_netscape_cookies(original, path)

    assert cookies.load_netscape_cookies(path) == original
