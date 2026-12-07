"""Pruebas de integración contra servicios reales (opt-in).

Están marcadas con ``network`` y se excluyen por defecto. Para ejecutarlas::

    pytest -m network

YouTube necesita cookies en ``YOUTUBE_COOKIES`` (contenido o ruta del archivo)
o en ``cookies/youtube_cookies.txt``; si no hay, se omite. jpeg-hls solo se
prueba cuando se define ``VD_NETWORK_JPEG_HLS=1`` y ``VD_NETWORK_JPEG_HLS_URL``.
El enlace directo se sondea y también se descarga en una carpeta temporal.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from vd import cli, downloader
from vd.config import ROOT

pytestmark = pytest.mark.network

DIRECT_MEDIA = "https://www.w3schools.com/html/mov_bbb.mp4"
YOUTUBE_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"


def _write_cookie_file(text: str, path: Path) -> Path:
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture(scope="session")
def youtube_cookies(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Devuelve un cookies.txt de YouTube desde el entorno o el repo."""
    raw = os.environ.get("YOUTUBE_COOKIES", "").strip()
    if raw:
        if "\n" not in raw:
            candidate = Path(raw).expanduser()
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                pass
        folder = tmp_path_factory.mktemp("cookies")
        return _write_cookie_file(raw, folder / "youtube_cookies.txt")

    local = ROOT / "cookies" / "youtube_cookies.txt"
    if local.is_file():
        return local

    pytest.skip(
        "faltan cookies de YouTube: define YOUTUBE_COOKIES o crea cookies/youtube_cookies.txt"
    )


def _has_js_runtime() -> bool:
    return any(shutil.which(name) for name in ("node", "deno", "bun", "quickjs"))


def _skip_if_bot_check(message: str) -> None:
    """YouTube bloquea muchas IPs de CI con un reto de bot; no es un fallo del código."""
    lowered = message.lower()
    if "not a bot" in lowered or "confirm you" in lowered:
        pytest.skip(
            "YouTube bloquea la IP del runner con un bot check; "
            f"ejecuta 'pytest -m network' en local. Detalle: {message}"
        )


def test_probe_direct_media() -> None:
    data = downloader.probe_formats(DIRECT_MEDIA)

    assert data["url"] == DIRECT_MEDIA
    assert data["formats"], "un MP4 directo debe describir al menos un formato"


def test_download_direct_media(tmp_path: Path) -> None:
    """Comprueba el flujo completo: descarga real y archivo resultante."""
    config = downloader.base_config()
    config.update(
        {
            "outtmpl": str(tmp_path / "%(title)s.%(ext)s"),
            "format": "worst",
            "noprogress": True,
        }
    )

    assert downloader.download_media(DIRECT_MEDIA, config) is True

    files = [path for path in tmp_path.iterdir() if path.is_file()]
    assert files, "la descarga debe crear al menos un archivo"
    assert all(path.stat().st_size > 0 for path in files)


def test_cli_probe_json_direct_media(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["probe", DIRECT_MEDIA, "--json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["url"] == DIRECT_MEDIA
    assert payload["formats"]


def test_probe_youtube_with_cookies(youtube_cookies: Path) -> None:
    if not _has_js_runtime():
        pytest.skip("YouTube necesita un runtime de JavaScript (Node, Deno, Bun o QuickJS)")

    try:
        data = downloader.probe_formats(YOUTUBE_URL, cookiefile=youtube_cookies)
    except downloader.InfoError as exc:
        _skip_if_bot_check(str(exc))
        raise

    assert data["url"] == YOUTUBE_URL
    assert data["title"]
    assert data["duration"]
    heights = [fmt["height"] for fmt in data["formats"] if fmt["height"]]
    assert heights, "YouTube debe ofrecer resoluciones reales, no solo storyboards"


def test_cli_probe_json_youtube(youtube_cookies: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not _has_js_runtime():
        pytest.skip("YouTube necesita un runtime de JavaScript (Node, Deno, Bun o QuickJS)")

    code = cli.main(["probe", YOUTUBE_URL, "--json", "-c", str(youtube_cookies)])

    captured = capsys.readouterr()
    if code != 0:
        payload = json.loads(captured.out) if captured.out.strip() else {}
        _skip_if_bot_check(str(payload.get("error", "")))
    assert code == 0, captured.out

    payload = json.loads(captured.out)
    assert payload["url"] == YOUTUBE_URL
    assert payload["formats"]


def test_probe_jpeg_hls_opt_in() -> None:
    if os.environ.get("VD_NETWORK_JPEG_HLS") != "1":
        pytest.skip("define VD_NETWORK_JPEG_HLS=1 para probar jpeg-hls")

    url = os.environ.get("VD_NETWORK_JPEG_HLS_URL", "").strip()
    if not url:
        pytest.skip("define VD_NETWORK_JPEG_HLS_URL con una URL de jpeg-hls.ws")

    data = downloader.probe_formats(url)

    assert data["url"] == url
    assert data["formats"]
