"""Tests de la configuración central por entorno."""

from __future__ import annotations

from pathlib import Path

from vd.config import Settings, ensure_cookie_dir, ensure_dirs


def test_settings_reads_environment_overrides(tmp_path: Path) -> None:
    env = {
        "LOCALAPPDATA": str(tmp_path / "local"),
        "VD_DATA_DIR": str(tmp_path / "datos"),
        "VD_DOWNLOADS": str(tmp_path / "descargas"),
        "VD_COOKIES": str(tmp_path / "cookies"),
        "VD_HISTORY_DB": str(tmp_path / "historial.db"),
        "VD_QUEUE_DB": str(tmp_path / "cola.db"),
        "VD_PRESETS_DB": str(tmp_path / "presets.db"),
        "VD_SCHEDULES_DB": str(tmp_path / "programaciones.db"),
    }

    settings = Settings.from_env(env)

    assert settings.data_dir == tmp_path / "datos"
    assert settings.downloads_dir == tmp_path / "descargas"
    assert settings.cookies_dir == tmp_path / "cookies"
    assert settings.history_db == tmp_path / "historial.db"
    assert settings.queue_db == tmp_path / "cola.db"
    assert settings.presets_db == tmp_path / "presets.db"
    assert settings.schedules_db == tmp_path / "programaciones.db"


def test_settings_defaults_live_under_one_base_dir(tmp_path: Path) -> None:
    settings = Settings.from_env({"LOCALAPPDATA": str(tmp_path)})

    base = settings.downloads_dir.parent
    assert settings.data_dir == base / "data"
    assert settings.cookies_dir == base / "cookies"
    assert settings.history_db == settings.data_dir / "historial.db"
    assert settings.queue_db == settings.data_dir / "cola.db"
    assert settings.presets_db == settings.data_dir / "presets.db"
    assert settings.schedules_db == settings.data_dir / "programaciones.db"
    assert settings.cookie_presets["2"][1] == settings.cookies_dir / "youtube_cookies.txt"


def test_ensure_dirs_accepts_explicit_targets(tmp_path: Path) -> None:
    downloads = tmp_path / "descargas"
    cookies = tmp_path / "cookies"

    assert ensure_dirs(downloads) == downloads
    assert downloads.is_dir()
    assert ensure_cookie_dir(cookies) == cookies
    assert cookies.is_dir()
