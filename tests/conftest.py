"""Configuración común de las pruebas."""

from __future__ import annotations

from pathlib import Path

import pytest

from vd import updates
from vd.infrastructure.sqlite import (
    history_repository,
    job_repository,
    preset_repository,
    schedule_repository,
)
from vd.site_setup import build_site_registry


@pytest.fixture(autouse=True)
def configure_site_adapters() -> None:
    """Configura las dependencias de compatibilidad de los sitios."""
    build_site_registry()


@pytest.fixture(autouse=True)
def isolated_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Evita que las pruebas escriban en las bases reales del proyecto."""
    monkeypatch.setattr(history_repository, "HISTORY_DB", tmp_path / "historial.db")
    monkeypatch.setattr(job_repository, "QUEUE_DB", tmp_path / "cola.db")
    monkeypatch.setattr(preset_repository, "PRESETS_DB", tmp_path / "presets.db")
    monkeypatch.setattr(schedule_repository, "SCHEDULES_DB", tmp_path / "programaciones.db")
    updates.reset_cache()
