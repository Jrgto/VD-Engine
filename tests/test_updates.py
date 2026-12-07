"""Tests de la comprobación de actualizaciones de yt-dlp."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError

from vd import updates


def test_detects_newer_version(monkeypatch) -> None:
    monkeypatch.setattr(updates, "installed_version", lambda: "2026.01.01")
    monkeypatch.setattr(updates, "fetch_latest_version", lambda timeout=3.0: "2026.02.02")

    data = updates.check_update(force=True)

    assert data["installed"] == "2026.01.01"
    assert data["latest"] == "2026.02.02"
    assert data["update_available"] is True
    assert data["error"] is None


def test_up_to_date_and_missing_install(monkeypatch) -> None:
    monkeypatch.setattr(updates, "installed_version", lambda: "2026.02.02")
    monkeypatch.setattr(updates, "fetch_latest_version", lambda timeout=3.0: "2026.02.02")
    assert updates.check_update(force=True)["update_available"] is False

    monkeypatch.setattr(updates, "installed_version", lambda: None)
    data = updates.check_update(force=True)
    assert data["update_available"] is True


def test_failure_is_reported_and_cached(monkeypatch) -> None:
    calls: list[float] = []

    def failing(timeout: float = 3.0) -> str:
        calls.append(timeout)
        raise OSError("sin red")

    monkeypatch.setattr(updates, "installed_version", lambda: "2026.01.01")
    monkeypatch.setattr(updates, "fetch_latest_version", failing)

    first = updates.check_update(force=True)
    assert first["error"] == "sin red"
    assert first["latest"] is None
    assert first["update_available"] is False

    monkeypatch.setattr(updates, "fetch_latest_version", lambda timeout=3.0: "2026.03.03")
    cached = updates.check_update()
    assert cached["latest"] is None
    assert len(calls) == 1

    refreshed = updates.check_update(force=True)
    assert refreshed["latest"] == "2026.03.03"
    assert refreshed["update_available"] is True


def test_installed_version_handles_package_not_found(monkeypatch) -> None:
    def missing(_name: str) -> str:
        raise PackageNotFoundError("yt-dlp")

    monkeypatch.setattr(updates, "version", missing)
    assert updates.installed_version() is None


class FakeResponse:
    """Respuesta HTTP mínima para probar la consulta a PyPI sin red."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_exc) -> bool:
        return False


def test_fetch_latest_version_parses_pypi(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout=3.0):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        return FakeResponse(b'{"info": {"version": "2026.05.05"}}')

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)

    assert updates.fetch_latest_version(1.5) == "2026.05.05"
    assert captured["url"] == updates.PYPI_URL
    assert captured["timeout"] == 1.5
