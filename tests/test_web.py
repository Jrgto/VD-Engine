"""Tests de la interfaz web local."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from vd import (
    __version__,
    converter,
    diagnostics,
    downloader,
    history,
    jobs,
    metadata,
    routes_convert,
    util,
    web,
    web_mappers,
    web_models,
)
from vd.config import Settings
from vd.infrastructure.sqlite import schedule_repository
from vd.infrastructure.sqlite.preset_repository import SQLitePresetRepository
from vd.ports.repositories import HistoryRepository, PresetRepository, ScheduleRepository

TOKEN = "token-de-prueba"


class FakeManager:
    """Gestor mínimo para probar los endpoints sin lanzar procesos."""

    def __init__(self) -> None:
        self.submitted: list[SimpleNamespace] = []
        self.jobs: dict[str, dict] = {}
        self.duplicate: SimpleNamespace | None = None

    def find_duplicate(self, _kind: str, _command: list[str]) -> SimpleNamespace | None:
        return self.duplicate

    def submit(
        self, kind: str, command: list[str], *, scheduled_at: float | None = None
    ) -> SimpleNamespace:
        job = SimpleNamespace(
            id=f"job-{len(self.submitted) + 1}",
            kind=kind,
            command=command,
            scheduled_at=scheduled_at,
        )
        self.submitted.append(job)
        self.jobs[job.id] = {
            "id": job.id,
            "kind": kind,
            "command": command,
            "status": "scheduled" if scheduled_at else "queued",
            "progress": None,
            "message": "",
            "log": [],
            "created_at": 0.0,
            "started_at": None,
            "finished_at": None,
            "returncode": None,
            "scheduled_at": scheduled_at,
        }
        return job

    def get(self, job_id: str) -> dict | None:
        return self.jobs.get(job_id)

    def list_jobs(self) -> list[dict]:
        return list(reversed(self.jobs.values()))

    def cancel(self, job_id: str) -> bool:
        return job_id in self.jobs

    def retry(self, job_id: str) -> SimpleNamespace | None:
        job = self.jobs.get(job_id)
        if job is None or job.get("status") not in {"error", "cancelled"}:
            return None
        return self.submit(job.get("kind", "download"), job.get("command", []))

    def resume_interrupted(self) -> dict:
        resumed = []
        skipped = []
        for job_id, job in list(self.jobs.items()):
            if job.get("status") != "interrupted":
                continue
            if not job.get("command"):
                skipped.append({"id": job_id, "reason": "sin comando"})
                continue
            job["status"] = "queued"
            job["message"] = "En cola."
            resumed.append(job_id)
        return {"resumed": len(resumed), "job_ids": resumed, "skipped": skipped}

    def delete(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.get("status") not in {
            "done",
            "error",
            "cancelled",
            "interrupted",
        }:
            return False
        del self.jobs[job_id]
        return True

    def clear_finished(self) -> int:
        finished = [
            job_id
            for job_id, job in self.jobs.items()
            if job.get("status") in {"done", "error", "cancelled", "interrupted"}
        ]
        for job_id in finished:
            del self.jobs[job_id]
        return len(finished)

    def shutdown(self) -> None:
        return None


class NoopExecutor:
    """Executor de prueba que no llega a lanzar procesos."""

    def submit(self, *_args, **_kwargs) -> None:
        return None

    def shutdown(self, **_kwargs) -> None:
        return None


class DuplicateManager(FakeManager):
    """Gestor que simula que ya hay un trabajo idéntico activo."""

    def submit(
        self, kind: str, command: list[str], *, scheduled_at: float | None = None
    ) -> SimpleNamespace:
        raise jobs.DuplicateJobError(SimpleNamespace(id="dup", command=command))


def make_client(
    manager: FakeManager | None = None,
    preset_repository: PresetRepository | None = None,
    *,
    schedule_repository: ScheduleRepository | None = None,
    history_repository: HistoryRepository | None = None,
) -> tuple[TestClient, FakeManager]:
    manager = manager or FakeManager()
    app = web.create_app(
        token=TOKEN,
        manager=manager,  # type: ignore[arg-type]
        preset_repository=preset_repository,
        schedule_repository=schedule_repository,
        history_repository=history_repository,
    )
    return TestClient(app), manager


def headers() -> dict[str, str]:
    return {"X-VD-Token": TOKEN}


UI_MODULES = (
    "api",
    "state",
    "utils",
    "core/dom",
    "core/events",
    "core/modals",
    "core/notifications",
    "core/theme",
    "core/toasts",
    "ui",
    "app/tabs",
    "job_messages",
    "jobs",
    "features/download_form",
    "features/download_presets",
    "features/download_probe",
    "features/download_tags",
    "features/history_download_items",
    "features/history_downloads",
    "features/history_conversions",
    "downloads",
    "converter",
    "history",
    "schedules",
    "main",
)


def ui_script(client: TestClient) -> str:
    """Concatena los módulos ES para inspeccionar el código como antes."""
    return "\n".join(client.get(f"/static/js/{name}.js").text for name in UI_MODULES)


UI_STYLES = ("base", "layout", "components", "features")


def ui_styles(client: TestClient) -> str:
    """Concatena las hojas de estilo para inspeccionarlas como antes."""
    return "\n".join(client.get(f"/static/css/{name}.css").text for name in UI_STYLES)


def wait_for_status(manager: jobs.JobManager, job_id: str, expected: set[str], timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        if job is not None and job["status"] in expected:
            return job
        time.sleep(0.02)
    raise AssertionError(f"El trabajo {job_id} no llegó a {expected}: {manager.get(job_id)}")


def wait_for_process(manager: jobs.JobManager, job_id: str, timeout=15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with manager._lock:
            job = manager._jobs.get(job_id)
            if job is not None and job.process is not None:
                return
        time.sleep(0.02)
    raise AssertionError("El proceso no llegó a iniciarse.")


def test_index_requires_token_and_sets_cookie() -> None:
    client, _ = make_client()

    assert client.get("/").status_code == 403
    assert client.get("/?token=otro").status_code == 403

    response = client.get(f"/?token={TOKEN}")
    assert response.status_code == 200
    assert "descargador" in response.text
    assert "Historial de descargas" in response.text
    assert "server-field" not in response.text
    assert "server-free" not in response.text
    assert response.cookies.get("vd_token") == TOKEN
    assert client.get("/api/config").status_code == 200


@pytest.fixture
def history_db(tmp_path: Path, monkeypatch) -> Path:
    """Aísla el historial de la web en una base temporal."""
    from vd.infrastructure.sqlite import history_repository

    db = tmp_path / "historial.db"
    monkeypatch.setattr(history_repository, "HISTORY_DB", db)
    return db


def test_history_endpoints_list_delete_and_clear() -> None:
    from vd import history

    client, _ = make_client()

    assert client.get("/api/history").status_code == 403

    first = history.record_download(
        url="https://youtu.be/abc",
        title="Demo",
        site="YouTube",
        kind="video",
        height=1080,
    )
    history.record_download(url="https://video.example.com/en/x", title="Otra", site="jpeg-hls")
    assert first is not None

    response = client.get("/api/history", headers=headers())
    assert response.status_code == 200
    downloads = response.json()["downloads"]
    assert [item["title"] for item in downloads] == ["Otra", "Demo"]
    assert downloads[1]["site"] == "YouTube"
    assert downloads[1]["height"] == 1080
    assert downloads[1]["size_bytes"] is None

    assert client.delete(f"/api/history/{first}", headers=headers()).json() == {"deleted": True}
    assert client.delete(f"/api/history/{first}", headers=headers()).status_code == 404
    assert client.delete("/api/history", headers=headers()).json() == {"deleted": 1}


def test_history_filters_facets_and_bulk(history_db: Path) -> None:
    from vd import history

    client, _ = make_client()
    first = history.record_download(
        url="https://a.example/v",
        title="Meme uno",
        genre="Comedia",
        tags=["meme"],
        rating=80,
        db_path=history_db,
    )
    second = history.record_download(
        url="https://b.example/v",
        title="Tutorial",
        genre="Educación",
        tags=["tutorial", "meme"],
        rating=40,
        db_path=history_db,
    )
    history.record_download(url="https://c.example/v", title="Otro", db_path=history_db)
    assert first is not None and second is not None

    response = client.get("/api/history", headers=headers())
    assert response.status_code == 200
    assert response.json()["total"] == 3

    any_tag = client.get("/api/history", params={"tags": ["meme"]}, headers=headers()).json()
    assert {row["title"] for row in any_tag["downloads"]} == {"Meme uno", "Tutorial"}

    all_tags = client.get(
        "/api/history",
        params=[("tags", "meme"), ("tags", "tutorial"), ("tag_mode", "all")],
        headers=headers(),
    ).json()
    assert [row["title"] for row in all_tags["downloads"]] == ["Tutorial"]

    by_genre = client.get("/api/history", params={"genre": "comedia"}, headers=headers()).json()
    assert [row["title"] for row in by_genre["downloads"]] == ["Meme uno"]

    by_title = client.get("/api/history", params={"sort": "title"}, headers=headers()).json()
    assert [row["title"] for row in by_title["downloads"]] == ["Meme uno", "Otro", "Tutorial"]

    by_rating = client.get("/api/history", params={"sort": "rating"}, headers=headers()).json()
    assert [row["title"] for row in by_rating["downloads"]] == [
        "Meme uno",
        "Tutorial",
        "Otro",
    ]
    rated = client.get("/api/history", params={"min_rating": 60}, headers=headers()).json()
    assert [row["title"] for row in rated["downloads"]] == ["Meme uno"]
    assert rated["total"] == 1

    facets = client.get("/api/history/facets", headers=headers()).json()
    assert {tag["name"] for tag in facets["tags"]} == {"meme", "tutorial"}
    assert {genre["name"] for genre in facets["genres"]} == {"Comedia", "Educación"}

    bulk = client.post(
        "/api/history/bulk",
        json={"ids": [first, second], "tags": ["favorito"], "mode": "add"},
        headers=headers(),
    )
    assert bulk.status_code == 200
    assert bulk.json() == {"updated": 2}
    assert history.get_download(first, db_path=history_db)["tags"] == ["favorito", "meme"]  # type: ignore[index]


def test_history_patch_updates_tags_and_genre(history_db: Path) -> None:
    from vd import history

    client, _ = make_client()
    entry_id = history.record_download(url="https://a.example/v", title="Demo", db_path=history_db)
    assert entry_id is not None

    response = client.patch(
        f"/api/history/{entry_id}",
        json={"tags": ["meme", "tutorial"], "genre": "Drama"},
        headers=headers(),
    )
    assert response.status_code == 200
    download = response.json()["download"]
    assert download["tags"] == ["meme", "tutorial"]
    assert download["genre"] == "Drama"

    cleared = client.patch(
        f"/api/history/{entry_id}", json={"tags": [], "genre": ""}, headers=headers()
    )
    assert cleared.status_code == 200
    assert cleared.json()["download"]["tags"] == []
    assert cleared.json()["download"]["genre"] is None

    rated = client.patch(f"/api/history/{entry_id}", json={"rating": 60}, headers=headers())
    assert rated.status_code == 200
    assert rated.json()["download"]["rating"] == 60
    # Omitir rating no lo borra.
    kept = client.patch(f"/api/history/{entry_id}", json={"genre": "Comedia"}, headers=headers())
    assert kept.json()["download"]["rating"] == 60
    cleared_rating = client.patch(
        f"/api/history/{entry_id}", json={"rating": None}, headers=headers()
    )
    assert cleared_rating.json()["download"]["rating"] is None

    assert (
        client.patch("/api/history/999", json={"tags": ["x"]}, headers=headers()).status_code == 404
    )


def test_history_embed_endpoint(history_db: Path, tmp_path: Path, monkeypatch) -> None:
    from vd import history

    client, _ = make_client()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"datos")
    entry_id = history.record_download(
        url="https://a.example/v",
        title="Demo",
        path=media,
        genre="Drama",
        tags=["meme"],
        db_path=history_db,
    )
    assert entry_id is not None

    calls: dict = {}

    def fake_embed(path, **kwargs):
        calls.update(path=Path(path), **kwargs)
        return Path(path)

    monkeypatch.setattr(metadata, "embed_metadata", fake_embed)
    response = client.post(f"/api/history/{entry_id}/embed", json={"rating": 80}, headers=headers())
    assert response.status_code == 200
    assert response.json()["embedded"] is True
    assert calls == {
        "path": media,
        "title": "Demo",
        "genre": "Drama",
        "tags": ["meme"],
        "rating": 80,
    }
    assert history.get_download(entry_id, db_path=history_db)["rating"] == 80  # type: ignore[index]

    assert client.post("/api/history/999/embed", headers=headers()).status_code == 404

    unsupported = tmp_path / "clip.mkv"
    unsupported.write_bytes(b"datos")
    mkv_id = history.record_download(
        url="https://b.example/v", title="MKV", path=unsupported, db_path=history_db
    )
    assert mkv_id is not None
    assert client.post(f"/api/history/{mkv_id}/embed", headers=headers()).status_code == 400


def test_history_lookup_and_export(history_db: Path, tmp_path: Path) -> None:
    from vd import history

    client, _ = make_client()
    media = tmp_path / "grande.mp4"
    media.write_bytes(b"x" * 2048)
    history.record_download(
        url="https://a.example/v",
        title="Grande",
        path=media,
        tags=["meme"],
        db_path=history_db,
    )
    history.record_download(url="https://b.example/v", title="Pequeña", db_path=history_db)

    lookup = client.get("/api/history/lookup", params={"url": "a.example/v"}, headers=headers())
    assert lookup.status_code == 200
    assert lookup.json()["download"]["title"] == "Grande"
    assert lookup.json()["reason"] == "url"
    assert client.get(
        "/api/history/lookup", params={"url": "https://no.example/v"}, headers=headers()
    ).json() == {"download": None, "reason": None}
    matched = client.get(
        "/api/history/lookup",
        params={"url": "https://no.example/v", "title": "Grande", "size_bytes": 2100},
        headers=headers(),
    )
    assert matched.status_code == 200
    assert matched.json()["reason"] == "title_size"
    assert matched.json()["download"]["title"] == "Grande"

    exported = client.get("/api/history/export", params={"format": "csv"}, headers=headers())
    assert exported.status_code == 200
    assert "text/csv" in exported.headers["content-type"]
    assert "attachment" in exported.headers["content-disposition"]
    assert "Título" in exported.text
    assert "Grande" in exported.text and "meme" in exported.text

    as_json = client.get(
        "/api/history/export",
        params={"format": "json", "min_size": 1000},
        headers=headers(),
    )
    assert as_json.status_code == 200
    rows = as_json.json()
    assert [row["title"] for row in rows] == ["Grande"]

    assert (
        client.get("/api/history/export", params={"format": "xml"}, headers=headers()).status_code
        == 400
    )


def test_history_open_endpoint(history_db: Path, tmp_path: Path, monkeypatch) -> None:
    from vd import history

    client, _ = make_client()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"datos")
    entry_id = history.record_download(
        url="https://a.example/v", title="Demo", path=media, db_path=history_db
    )
    assert entry_id is not None
    calls: list[tuple[str, str]] = []

    def fake_open(path: str, kind: str = "file") -> Path:
        calls.append((path, kind))
        return Path(path)

    monkeypatch.setattr(web, "open_local_path", fake_open)
    response = client.post(
        f"/api/history/{entry_id}/open", json={"kind": "folder"}, headers=headers()
    )
    assert response.status_code == 200
    assert response.json()["opened"] is True
    assert calls == [(str(media), "folder")]

    missing = history.record_download(
        url="https://b.example/v",
        title="Sin archivo",
        path=tmp_path / "no-existe.mp4",
        db_path=history_db,
    )
    monkeypatch.setattr(
        web,
        "open_local_path",
        lambda path, kind="file": (_ for _ in ()).throw(FileNotFoundError(path)),
    )
    assert client.post(f"/api/history/{missing}/open", headers=headers()).status_code == 404
    no_path = history.record_download(
        url="https://c.example/v", title="Sin ruta", db_path=history_db
    )
    assert client.post(f"/api/history/{no_path}/open", headers=headers()).status_code == 400
    assert client.post("/api/history/999/open", headers=headers()).status_code == 404


def test_conversions_endpoints(history_db: Path, tmp_path: Path, monkeypatch) -> None:
    from vd import history

    client, _ = make_client()
    output = tmp_path / "video_720.mp4"
    output.write_bytes(b"x" * 64)
    first = history.record_conversion(
        source=tmp_path / "video.mp4",
        output=output,
        action="resolution",
        value="720",
        title="Demo",
        db_path=history_db,
    )
    history.record_conversion(
        source=tmp_path / "otro.mp4",
        output=None,
        action="audio",
        value="mp3",
        title="Audio",
        db_path=history_db,
    )

    listing = client.get("/api/conversions", headers=headers())
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    found = client.get("/api/conversions", params={"q": "Demo"}, headers=headers()).json()
    assert [row["title"] for row in found["conversions"]] == ["Demo"]

    monkeypatch.setattr(web, "open_local_path", lambda path, kind="file": Path(path))
    opened = client.post(f"/api/conversions/{first}/open", json={"kind": "file"}, headers=headers())
    assert opened.status_code == 200
    assert opened.json()["opened"] is True
    assert client.post("/api/conversions/999/open", headers=headers()).status_code == 404

    assert client.delete(f"/api/conversions/{first}", headers=headers()).json() == {"deleted": True}
    assert client.delete("/api/conversions/999", headers=headers()).status_code == 404
    assert client.delete("/api/conversions", headers=headers()).json() == {"deleted": 1}


def test_job_retry_endpoint() -> None:
    manager = FakeManager()
    manager.jobs["failed"] = {
        "id": "failed",
        "kind": "download",
        "command": ["python", "-m", "vd", "download", "url"],
        "status": "error",
        "message": "Fallo",
    }
    manager.jobs["active"] = {
        "id": "active",
        "kind": "download",
        "command": ["python", "-m", "vd", "download", "otra"],
        "status": "queued",
        "message": "",
    }
    client, _ = make_client(manager)

    response = client.post("/api/jobs/failed/retry", headers=headers())
    assert response.status_code == 200
    assert response.json()["id"].startswith("job-")
    assert client.post("/api/jobs/active/retry", headers=headers()).status_code == 409
    assert client.post("/api/jobs/nope/retry", headers=headers()).status_code == 409


def test_job_manager_retries_failed_and_cancelled() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    job = manager.submit(
        "download", [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    )
    with manager._lock:
        manager._jobs[job.id].status = "error"

    retried = manager.retry(job.id)

    assert retried is not None and retried.id != job.id
    with manager._lock:
        manager._jobs[retried.id].status = "cancelled"
    assert manager.retry(retried.id) is not None
    with manager._lock:
        manager._jobs[job.id].status = "done"
    assert manager.retry(job.id) is None
    assert manager.retry("nope") is None


def test_ui_v26_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="history-date-from"',
        'id="history-date-to"',
        'id="history-min-size"',
        'id="history-max-size"',
        'id="history-export-csv"',
        'id="history-export-json"',
        'id="conversions-list"',
        'id="conversions-search"',
        'aria-live="polite"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "repeatDownload",
        "openHistoryEntry",
        "retryJob",
        "confirmDownloadExists",
        "exportDownloadHistory",
        "loadConversions",
        "beforeunload",
        "showDuplicate",
        "jobId",
    ):
        assert token in script

    styles = ui_styles(client)
    for selector in (".history-filters", ".history-export", ".toast-action", ".conversion-path"):
        assert selector in styles


def test_schedule_endpoints(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    repo = schedule_repository.SQLiteScheduleRepository(db)
    client, manager = make_client(schedule_repository=repo)

    payload = {
        "name": "Diaria",
        "kind": "download",
        "settings": {"url": "https://example.com/v", "output": str(tmp_path)},
        "recurrence": "daily",
        "time_of_day": "03:00",
        "missed_policy": "catch_up_once",
    }
    assert client.get("/api/schedules").status_code == 403
    created = client.post("/api/schedules", json=payload, headers=headers())
    assert created.status_code == 200
    # La ruta debe escribir en el repositorio inyectado, no en la base global.
    assert db.exists()
    schedule = created.json()["schedule"]
    assert schedule["name"] == "Diaria"
    assert schedule["kind"] == "download"
    assert schedule["settings"]["url"] == "https://example.com/v"
    assert schedule["next_run_at"] > 0
    schedule_id = schedule["id"]

    listed = client.get("/api/schedules", headers=headers())
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["schedules"]] == [schedule_id]

    paused = client.patch(
        f"/api/schedules/{schedule_id}", json={"enabled": False}, headers=headers()
    )
    assert paused.status_code == 200
    assert paused.json()["schedule"]["enabled"] is False

    resumed = client.patch(
        f"/api/schedules/{schedule_id}",
        json={"name": "Otra", "enabled": True},
        headers=headers(),
    )
    assert resumed.status_code == 200
    assert resumed.json()["schedule"]["name"] == "Otra"
    assert resumed.json()["schedule"]["enabled"] is True

    detail = client.get(f"/api/schedules/{schedule_id}", headers=headers())
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["schedule"]["id"] == schedule_id
    assert len(detail_body["upcoming"]) == 5
    assert detail_body["runs"] == []

    updated = client.patch(
        f"/api/schedules/{schedule_id}",
        json={
            "settings": {
                "url": "https://example.com/otra",
                "output": str(tmp_path),
                "only_new": True,
            },
            "recurrence": "weekly",
            "time_of_day": "20:00",
            "weekdays": [0, 2],
            "missed_policy": "skip",
        },
        headers=headers(),
    )
    assert updated.status_code == 200
    updated_schedule = updated.json()["schedule"]
    assert updated_schedule["recurrence"] == "weekly"
    assert updated_schedule["time_of_day"] == "20:00"
    assert updated_schedule["weekdays"] == [0, 2]
    assert updated_schedule["missed_policy"] == "skip"
    assert updated_schedule["settings"]["only_new"] is True

    bad_update = client.patch(
        f"/api/schedules/{schedule_id}",
        json={"settings": {}},
        headers=headers(),
    )
    assert bad_update.status_code == 400

    runs = client.get(f"/api/schedules/{schedule_id}/runs", headers=headers())
    assert runs.status_code == 200
    assert runs.json()["runs"] == []

    duplicated = client.post(f"/api/schedules/{schedule_id}/duplicate", json={}, headers=headers())
    assert duplicated.status_code == 200
    duplicate_id = duplicated.json()["schedule"]["id"]
    assert duplicate_id != schedule_id
    assert duplicated.json()["schedule"]["name"].endswith("(copia)")
    assert client.get(f"/api/schedules/{duplicate_id}/runs", headers=headers()).status_code == 200
    assert client.get("/api/schedules/999", headers=headers()).status_code == 404
    assert client.get("/api/schedules/999/runs", headers=headers()).status_code == 404
    assert (
        client.post("/api/schedules/999/duplicate", json={}, headers=headers()).status_code == 404
    )
    bad_duplicate = client.post(
        f"/api/schedules/{schedule_id}/duplicate",
        json={"name": "  "},
        headers=headers(),
    )
    assert bad_duplicate.status_code == 400

    started = client.post(f"/api/schedules/{schedule_id}/run", headers=headers())
    assert started.status_code == 200
    assert started.json()["id"] == "job-1"
    assert len(manager.submitted) == 1
    history = client.get(f"/api/schedules/{schedule_id}/runs", headers=headers()).json()
    assert history["runs"][0]["status"] == "queued"
    assert history["runs"][0]["job_id"] == "job-1"

    manager.duplicate = SimpleNamespace(id="dup")
    duplicate = client.post(f"/api/schedules/{schedule_id}/run", headers=headers())
    assert duplicate.status_code == 409
    assert duplicate.json()["job_id"] == "dup"
    manager.duplicate = None

    missing = client.patch("/api/schedules/999", json={"enabled": True}, headers=headers())
    assert missing.status_code == 404
    assert client.post("/api/schedules/999/run", headers=headers()).status_code == 404

    deleted = client.delete(f"/api/schedules/{schedule_id}", headers=headers())
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert client.delete(f"/api/schedules/{schedule_id}", headers=headers()).status_code == 404
    assert client.delete(f"/api/schedules/{duplicate_id}", headers=headers()).status_code == 200


def test_schedule_endpoint_validation(tmp_path: Path) -> None:
    repo = schedule_repository.SQLiteScheduleRepository(tmp_path / "programaciones.db")
    client, _ = make_client(schedule_repository=repo)

    bad_rule = client.post(
        "/api/schedules",
        json={
            "name": "Mala",
            "kind": "download",
            "settings": {"url": "https://example.com/v"},
            "recurrence": "monthly",
        },
        headers=headers(),
    )
    assert bad_rule.status_code == 422
    assert "recurrence" in bad_rule.text

    bad_settings = client.post(
        "/api/schedules",
        json={
            "name": "Sin URL",
            "kind": "download",
            "settings": {},
            "recurrence": "daily",
            "time_of_day": "03:00",
        },
        headers=headers(),
    )
    assert bad_settings.status_code == 400
    assert "programación" in bad_settings.json()["detail"].lower()


def test_schedules_ui_is_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        "Programaciones",
        'id="schedules-list"',
        'id="schedule-dialog"',
        'id="schedule-dialog-title"',
        'id="schedule-download-button"',
        'id="schedule-convert-button"',
        'id="schedule-form"',
        'id="schedule-recurrence"',
        'id="schedule-weekdays"',
        'id="schedule-missed"',
        'id="schedule-enabled"',
        'id="schedule-runs-dialog"',
        'id="only-new"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "openScheduleDialog",
        "saveSchedule",
        "loadSchedules",
        "renderSchedules",
        "toggleSchedule",
        "deleteSchedule",
        "runScheduleNow",
        "scheduleRecurrenceFields",
        "scheduleRecurrenceLabel",
        "startEditSchedule",
        "duplicateSchedule",
        "showScheduleRuns",
        "applyDownloadSettingsToForm",
        "applyConvertSettingsToForm",
        "only_new",
    ):
        assert token in script

    styles = ui_styles(client)
    for selector in (".schedule-item", ".schedule-summary"):
        assert selector in styles


def test_api_requires_token_header_or_cookie() -> None:
    client, _ = make_client()

    assert client.get("/api/config").status_code == 403
    response = client.get("/api/config", headers=headers())
    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == __version__
    assert payload["downloads"]
    assert {choice["value"] for choice in payload["cookies"]} == {"x", "youtube"}


def test_create_app_uses_injected_settings(tmp_path: Path) -> None:
    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        downloads_dir=tmp_path / "descargas",
        cookies_dir=tmp_path / "cookies",
        history_db=tmp_path / "historial.db",
        queue_db=tmp_path / "cola.db",
        presets_db=tmp_path / "presets.db",
        schedules_db=tmp_path / "programaciones.db",
    )
    app = web.create_app(token=TOKEN, settings=settings, manager=FakeManager())
    client = TestClient(app)

    payload = client.get("/api/config", headers=headers()).json()

    assert payload["downloads"] == str(settings.downloads_dir)
    assert all(not choice["exists"] for choice in payload["cookies"])


def test_static_assets_are_served() -> None:
    client, _ = make_client()

    state_module = client.get("/static/js/state.js")
    assert state_module.status_code == 200
    assert "CONVERT_OPTIONS" in state_module.text
    assert '["mp4", "MP4"]' in state_module.text

    utils = client.get("/static/js/utils.js")
    assert utils.status_code == 200
    for token in ("formatBytes", "normalizeTag", "extractUrl", "export function"):
        assert token in utils.text

    main = client.get("/static/js/main.js")
    assert main.status_code == 200
    assert "init" in main.text

    script = ui_script(client)
    assert "server-free" not in script

    page = client.get(f"/?token={TOKEN}").text
    assert f'<script type="module" src="/static/js/main.js?v={__version__}"></script>' in page
    assert "/static/app.js" not in page
    assert "/static/utils.js" not in page

    styles = client.get("/static/css/base.css")
    assert styles.status_code == 200
    assert "--accent" in styles.text

    assert client.get("/static/styles.css").status_code == 404


def test_ui_uses_split_stylesheets_with_version_query() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    expected = [
        f"/static/css/base.css?v={__version__}",
        f"/static/css/layout.css?v={__version__}",
        f"/static/css/components.css?v={__version__}",
        f"/static/css/features.css?v={__version__}",
    ]

    positions = [page.index(href) for href in expected]
    assert positions == sorted(positions)
    assert "/static/styles.css" not in page
    assert "{{ version }}" not in page


def test_static_assets_use_revalidation_cache_headers() -> None:
    client, _ = make_client()

    for path in ("/static/css/base.css", "/static/css/features.css", "/static/js/main.js"):
        response = client.get(path)
        assert response.status_code == 200
        cache_control = response.headers["cache-control"]
        assert "no-cache" in cache_control
        assert "must-revalidate" in cache_control

    missing = client.get("/static/css/does-not-exist.css")
    assert missing.status_code == 404


def test_tabpanels_reference_their_tab_buttons() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for name in ("download", "convert", "check", "history", "schedules"):
        assert f'id="tab-{name}"' in page
        assert f'id="panel-{name}"' in page
        assert f'aria-labelledby="tab-{name}"' in page
        assert f'aria-controls="panel-{name}"' in page


def test_focus_visible_and_responsive_history_styles_are_available() -> None:
    client, _ = make_client()

    for name in UI_STYLES:
        assert client.get(f"/static/css/{name}.css").status_code == 200

    styles = ui_styles(client)
    assert ":focus-visible" in styles
    assert "outline: 3px solid var(--accent)" in styles
    assert ".download-head" in styles
    assert "flex-direction: column" in styles


def test_frontend_modules_stay_small_and_decoupled() -> None:
    client, _ = make_client()

    modules = (
        "history",
        "downloads",
        "ui",
        "features/history_downloads",
        "features/history_download_items",
        "features/history_conversions",
        "features/download_form",
        "features/download_probe",
        "features/download_presets",
        "features/download_tags",
        "core/dom",
        "core/events",
        "core/modals",
        "core/notifications",
        "core/theme",
        "core/toasts",
    )
    for name in modules:
        response = client.get(f"/static/js/{name}.js")
        assert response.status_code == 200, name
        assert len(response.text.splitlines()) < 500, name

    history_downloads = client.get("/static/js/features/history_downloads.js").text
    history_items = client.get("/static/js/features/history_download_items.js").text
    assert 'from "../downloads.js"' not in history_downloads
    assert 'from "../downloads.js"' not in history_items
    assert "requestRepeatDownload" in history_downloads

    form = client.get("/static/js/features/download_form.js").text
    assert 'from "../history.js"' not in form
    assert "repeatDownload" in form


def test_ui_module_does_not_import_features() -> None:
    client, _ = make_client()

    ui = client.get("/static/js/ui.js")
    assert ui.status_code == 200
    assert 'from "./history.js"' not in ui.text
    assert 'from "./schedules.js"' not in ui.text
    assert "loadDownloadHistory" not in ui.text
    assert "loadSchedules" not in ui.text

    tabs = client.get("/static/js/app/tabs.js")
    assert tabs.status_code == 200
    assert "loadDownloadHistory" in tabs.text
    assert "loadSchedules" in tabs.text


def test_url_paste_and_stale_server_hint_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    assert 'id="paste-url"' in page
    assert ">Pegar<" in page

    script = ui_script(client)
    assert "readText" in script
    assert "pasteUrlFromClipboard" in script
    assert "desactualizado" in script


def test_download_form_advanced_options_and_top_button_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    assert 'id="download-button-top"' in page
    assert '<details id="download-advanced"' in page
    assert 'id="download-advanced-summary"' in page
    assert 'id="probe-status"' in page
    assert 'id="probe-again"' in page
    assert 'id="probe-button"' not in page
    assert "Opciones avanzadas" in page

    script = ui_script(client)
    for token in (
        "clearProbeResults",
        "handleDownloadAdvancedToggle",
        "handleUrlChange",
        "hasNonDefaultDownloadOptions",
        "openDownloadAdvanced",
        "probeAdvancedOnOpen",
        "setDownloadUrl",
        "setProbeStatus",
        "updateDownloadAdvancedSummary",
    ):
        assert token in script

    styles = ui_styles(client)
    assert ".advanced-options" in styles
    assert ".advanced-toggle" in styles
    assert ".probe-status" in styles


def test_job_cards_hide_live_log_and_show_friendly_final_message() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="download-final"',
        'id="download-final-message"',
        'id="download-log-details"',
        'id="download-log-message"',
        'id="convert-final"',
        'id="convert-final-message"',
        'id="convert-log-details"',
        'id="convert-log-message"',
        "Ver detalles técnicos",
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "friendlyJobMessage",
        "Descarga exitosa",
        "Conversión exitosa",
        "Faltan cookies o la sesión ha caducado",
        "Error de conexión",
        "Formato no disponible",
        "URL no soportada o no reconocida por el descargador",
        "No se encontró el contenido (404)",
        "El servidor del sitio falló. Inténtalo más tarde",
    ):
        assert token in script

    styles = ui_styles(client)
    assert ".job-final-message" in styles
    assert ".job-log-details" in styles
    assert ".job-log-message" in styles


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js no está instalado")
def test_friendly_job_message_priorities(tmp_path: Path) -> None:
    module = Path(__file__).resolve().parents[1] / "vd" / "web_static" / "js" / "job_messages.js"
    cases = {
        "unsupported_login_redirect": {
            "status": "error",
            "kind": "download",
            "message": (
                "ERROR: Unsupported URL: https://www.facebook.com/login.php"
                "?next=https%3A%2F%2Ffb.watch%2Fabc"
            ),
            "log": [],
        },
        "cookies_sign_in": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: Sign in to confirm your age",
            "log": [],
        },
        "cookies_403": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: HTTP Error 403: Forbidden",
            "log": [],
        },
        "not_found": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: 404 Not Found",
            "log": [],
        },
        "server_error": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: HTTP Error 503: Service Unavailable",
            "log": [],
        },
        "connection": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: Unable to download webpage: timed out",
            "log": [],
        },
        "format": {
            "status": "error",
            "kind": "download",
            "message": "ERROR: Requested format is not available",
            "log": [],
        },
        "fallback": {
            "status": "error",
            "kind": "convert",
            "message": "algo raro",
            "log": [],
        },
        "done_download": {"status": "done", "kind": "download"},
        "done_convert": {"status": "done", "kind": "convert"},
        "cancelled": {"status": "cancelled", "kind": "download"},
        "interrupted": {"status": "interrupted", "kind": "download"},
    }
    script = (
        "import { friendlyJobMessage } from "
        + json.dumps(module.as_uri())
        + ";\n"
        + "const cases = "
        + json.dumps(cases)
        + ";\n"
        + "const out = {};\n"
        + "for (const [key, job] of Object.entries(cases)) "
        + "out[key] = friendlyJobMessage(job);\n"
        + "console.log(JSON.stringify(out));\n"
    )
    script_path = tmp_path / "friendly_job_message.test.mjs"
    script_path.write_text(script, encoding="utf-8")

    result = subprocess.run(
        [str(NODE), str(script_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "unsupported_login_redirect": "URL no soportada o no reconocida por el descargador",
        "cookies_sign_in": "Faltan cookies o la sesión ha caducado",
        "cookies_403": "Faltan cookies o la sesión ha caducado",
        "not_found": "No se encontró el contenido (404)",
        "server_error": "El servidor del sitio falló. Inténtalo más tarde",
        "connection": "Error de conexión",
        "format": "Formato no disponible",
        "fallback": "No se pudo convertir el archivo",
        "done_download": "Descarga exitosa",
        "done_convert": "Conversión exitosa",
        "cancelled": "Cancelado",
        "interrupted": "Interrumpido",
    }


def test_repeat_restores_saved_embed_tags() -> None:
    client, _ = make_client()

    form = client.get("/static/js/features/download_form.js").text
    assert '$("embed-tags").checked = Boolean(entry.embed_tags);' in form
    items = client.get("/static/js/features/history_download_items.js").text
    assert "actions.repeatDownload(entry)" in items


def test_history_api_exposes_embed_tags() -> None:
    from vd import history

    client, _ = make_client()
    entry_id = history.record_download(
        url="https://example.com/con-etiquetas",
        title="Con etiquetas",
        embed_tags=True,
    )
    assert entry_id is not None

    listed = client.get("/api/history", headers=headers()).json()["downloads"]
    assert listed[0]["embed_tags"] is True

    lookup = client.get(
        "/api/history/lookup",
        params={"url": "https://example.com/con-etiquetas"},
        headers=headers(),
    ).json()
    assert lookup["download"]["embed_tags"] is True


def test_theme_toggle_is_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    assert 'id="theme-toggle"' in page
    assert "vd-theme" in page

    script = ui_script(client)
    assert "applyTheme" in script
    assert "toggleTheme" in script

    styles = ui_styles(client)
    assert ':root[data-theme="dark"]' in styles


def test_tags_and_history_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="tags-toggle"',
        'id="tags-section"',
        'id="tags-input"',
        'id="genre-input"',
        'id="embed-tags"',
        'id="history-search"',
        'id="history-sort"',
        'id="history-genre-filter"',
        'id="history-tag-mode"',
        'id="history-bulk"',
        'id="history-select-all"',
        'id="history-min-rating"',
        'id="playlist-box"',
        'id="playlist-entries"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "renderDownloadTagChips",
        "toggleTagsSection",
        "loadDownloadHistory",
        "bulkTagHistory",
        "embedHistoryEntry",
        'params.set("tag_mode"',
        'params.set("min_rating"',
        "edit-rating",
        "renderPlaylist",
        "playlistSelection",
    ):
        assert token in script

    styles = ui_styles(client)
    for selector in (
        ".tags-section",
        ".chip",
        ".filter-chip.active",
        ".download-item.selected",
        ".bulk-bar",
    ):
        assert selector in styles


def test_probe_endpoint_normalizes_url(monkeypatch) -> None:
    calls: dict = {}

    def fake_probe(url, *, cookiefile=None, server=None, auto_cookies=None, registry=None):
        calls.update(url=url, cookiefile=cookiefile, server=server, auto_cookies=auto_cookies)
        return {"title": "Demo", "formats": [{"height": 720}]}

    monkeypatch.setattr(downloader, "probe_formats", fake_probe)
    client, _ = make_client()

    response = client.post(
        "/api/probe",
        json={"url": "example.com/video", "server": "segment-server"},
        headers=headers(),
    )

    assert response.status_code == 200
    assert response.json()["title"] == "Demo"
    assert calls == {
        "url": "https://example.com/video",
        "cookiefile": None,
        "server": "segment-server",
        "auto_cookies": True,
    }


def test_probe_endpoint_explicit_no_cookies_disables_auto(monkeypatch) -> None:
    calls: dict = {}

    def fake_probe(url, *, cookiefile=None, server=None, auto_cookies=None, registry=None):
        calls.update(cookiefile=cookiefile, auto_cookies=auto_cookies)
        return {"title": "Demo", "formats": []}

    monkeypatch.setattr(downloader, "probe_formats", fake_probe)
    client, _ = make_client()

    response = client.post(
        "/api/probe",
        json={"url": "https://youtu.be/abc", "cookies": "none"},
        headers=headers(),
    )

    assert response.status_code == 200
    assert calls == {"cookiefile": None, "auto_cookies": False}


def test_probe_endpoint_reports_error_with_hint(monkeypatch) -> None:
    def fake_probe(*_args, **_kwargs):
        raise RuntimeError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(downloader, "probe_formats", fake_probe)
    client, _ = make_client()

    response = client.post(
        "/api/probe",
        json={"url": "https://example.com/video"},
        headers=headers(),
    )

    assert response.status_code == 502
    payload = response.json()
    assert "bot" in payload["error"]
    assert "verificación de cuenta" in payload["hint"]


def test_probe_endpoint_rejects_empty_url() -> None:
    client, _ = make_client()

    response = client.post("/api/probe", json={"url": "   "}, headers=headers())

    assert response.status_code == 400
    assert response.json()["error"] == "La URL está vacía."


def test_download_endpoint_submits_full_command(tmp_path: Path) -> None:
    cookie = tmp_path / "cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    output = tmp_path / "salida"
    client, manager = make_client()

    response = client.post(
        "/api/download",
        json={
            "url": "example.com/video",
            "audio": True,
            "quality": 720,
            "subtitle": "es",
            "automatic_subtitle": True,
            "cookies": str(cookie),
            "output": str(output),
            "server": "segment-server",
            "tags": ["meme", "tutorial"],
            "genre": "Comedia",
            "embed_tags": True,
        },
        headers=headers(),
    )

    assert response.status_code == 200
    assert response.json() == {"id": "job-1"}
    job = manager.submitted[0]
    assert job.kind == "download"
    command = job.command
    assert command[:3] == ["-m", "vd", "download"]
    assert "https://example.com/video" in command
    assert "--yes" in command
    assert command[command.index("--quality") + 1] == "720"
    assert "--audio" in command
    assert "--write-auto-subs" in command
    assert "--write-subs" not in command
    assert command[command.index("--sub-langs") + 1] == "es"
    assert command[command.index("--cookies") + 1] == str(cookie)
    assert command[command.index("--output") + 1] == str(output)
    assert command[command.index("--server") + 1] == "segment-server"
    assert command[command.index("--tag") + 1] == "meme"
    assert command[command.index("--genre") + 1] == "Comedia"
    assert "--embed-tags" in command
    assert "--no-playlist" in command
    assert output.is_dir()


def test_download_command_playlist_modes(tmp_path: Path) -> None:
    from vd.web_mappers import build_download_command
    from vd.web_models import DownloadRequest

    all_command = build_download_command(
        DownloadRequest(url="example.com/list", playlist="all", output=str(tmp_path))
    )
    assert "--playlist" in all_command
    assert "--no-playlist" not in all_command

    items_command = build_download_command(
        DownloadRequest(
            url="example.com/list",
            playlist="items",
            playlist_items=[3, 1, 3],
            output=str(tmp_path),
        )
    )
    assert items_command[items_command.index("--playlist-items") + 1] == "1,3"

    with pytest.raises(ValueError, match="al menos una entrada"):
        build_download_command(
            DownloadRequest(
                url="example.com/list",
                playlist="items",
                playlist_items=[],
                output=str(tmp_path),
            )
        )


def test_download_endpoint_rejects_missing_cookie_file(tmp_path: Path) -> None:
    client, _ = make_client()

    response = client.post(
        "/api/download",
        json={"url": "https://example.com/video", "cookies": str(tmp_path / "no.txt")},
        headers=headers(),
    )

    assert response.status_code == 400
    assert "No existe el archivo de cookies" in response.json()["detail"]


def test_convert_endpoint_submits_command(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    client, manager = make_client()

    response = client.post(
        "/api/convert",
        json={"path": str(media), "action": "format", "value": "mkv"},
        headers=headers(),
    )

    assert response.status_code == 200
    assert response.json() == {"id": "job-1"}
    job = manager.submitted[0]
    assert job.kind == "convert"
    assert job.command[:3] == ["-m", "vd", "convert"]
    assert job.command[3] == str(media)
    assert job.command[-2:] == ["--format", "mkv"]


def test_convert_endpoint_rejects_invalid_value(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    client, _ = make_client()

    response = client.post(
        "/api/convert",
        json={"path": str(media), "action": "format", "value": "exe"},
        headers=headers(),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Formato no válido."


def test_download_endpoint_rejects_duplicate() -> None:
    client, _ = make_client(DuplicateManager())

    response = client.post(
        "/api/download",
        json={"url": "https://example.com/video"},
        headers=headers(),
    )

    assert response.status_code == 409
    assert "descarga idéntica" in response.json()["detail"]
    assert response.json()["job_id"] == "dup"


def test_convert_endpoint_rejects_duplicate(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    client, _ = make_client(DuplicateManager())

    response = client.post(
        "/api/convert",
        json={"path": str(media), "action": "info"},
        headers=headers(),
    )

    assert response.status_code == 409
    assert "conversión idéntica" in response.json()["detail"]
    assert response.json()["job_id"] == "dup"


def test_job_key_ignores_python_executable() -> None:
    assert util.job_key([r"C:\Python\python.exe", "-m", "vd", "download", "url"]) == (
        "vd",
        "download",
        "url",
    )
    assert util.job_key(["python", "-c", "print(1)"]) == ("python", "-c", "print(1)")


def test_job_key_normalizes_tag_order_and_case(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    first = [
        sys.executable,
        "-m",
        "vd",
        "convert",
        str(media),
        "--tag",
        "tutorial",
        "--tag",
        "Meme",
    ]
    second = [
        r"C:\otro\python.exe",
        "-m",
        "vd",
        "convert",
        str(media / "."),
        "--tag",
        "meme",
        "--tag",
        "Tutorial",
        "--tag",
        "MEME",
    ]

    assert util.job_key(first) == util.job_key(second)


def test_job_key_normalizes_download_output_path(tmp_path: Path) -> None:
    direct = [
        sys.executable,
        "-m",
        "vd",
        "download",
        "https://example.com/video",
        "--output",
        str(tmp_path),
    ]
    roundabout = [
        sys.executable,
        "-m",
        "vd",
        "download",
        "https://example.com/video",
        "--output",
        str(tmp_path / ".." / tmp_path.name),
    ]

    assert util.job_key(direct) == util.job_key(roundabout)


def test_build_commands_sort_tags(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    download = web.build_download_command(
        web_models.DownloadRequest(url="https://example.com/video", tags=["zeta", "alfa"]),
    )
    convert = web.build_convert_command(
        web_models.ConvertRequest(
            path=str(media),
            action="format",
            value="mkv",
            tags=["zeta", "alfa"],
        ),
    )

    download_tags = [
        download[index + 1] for index, value in enumerate(download) if value == "--tag"
    ]
    convert_tags = [convert[index + 1] for index, value in enumerate(convert) if value == "--tag"]
    assert download_tags == ["alfa", "zeta"]
    assert convert_tags == ["alfa", "zeta"]


def test_build_schedule_command_maps_convert_and_rejects_unknown_kind(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")

    command = web.build_schedule_command(
        "convert",
        {"path": str(media), "action": "format", "value": "mkv"},
    )

    assert command[command.index("--format") + 1] == "mkv"
    with pytest.raises(ValueError, match="tipo de programación"):
        web.build_schedule_command("otro", {})


def test_job_manager_rejects_duplicate_with_reordered_tags(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    manager.submit(
        "convert",
        [sys.executable, "-m", "vd", "convert", str(media), "--tag", "uno", "--tag", "dos"],
    )

    with pytest.raises(jobs.DuplicateJobError):
        manager.submit(
            "convert",
            [
                sys.executable,
                "-m",
                "vd",
                "convert",
                str(media / "."),
                "--tag",
                "DOS",
                "--tag",
                "uno",
            ],
        )


def test_job_manager_rejects_identical_active_job() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    command = [sys.executable, "-m", "vd", "convert", "video.mp4", "--title", "Demo"]
    first = manager.submit("convert", command)

    with pytest.raises(jobs.DuplicateJobError) as error:
        manager.submit("convert", [r"C:\otro\python.exe", *command[1:]])

    assert error.value.job_id == first.id
    duplicate = manager.find_duplicate("convert", command)
    assert duplicate is not None and duplicate.id == first.id


def test_job_manager_allows_same_source_with_different_options() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]

    submitted = [
        manager.submit(
            "download",
            [sys.executable, "-m", "vd", "download", "url", "--quality", quality],
        )
        for quality in ("720", "1080")
    ]
    submitted.append(
        manager.submit(
            "convert", [sys.executable, "-m", "vd", "convert", "video.mp4", "--tag", "uno"]
        )
    )
    submitted.append(
        manager.submit(
            "convert", [sys.executable, "-m", "vd", "convert", "video.mp4", "--tag", "dos"]
        )
    )

    assert len({job.id for job in submitted}) == 4


def test_job_manager_reports_queue_position_and_wait() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    manager._durations.setdefault("download", deque([10.0]))
    first = manager.submit(
        "download",
        [sys.executable, "-m", "vd", "download", "https://example.com/uno"],
    )
    second = manager.submit(
        "download",
        [sys.executable, "-m", "vd", "download", "https://example.com/dos"],
    )

    snapshots = {job["id"]: job for job in manager.list_jobs()}

    assert snapshots[first.id]["queue_position"] == 1
    assert snapshots[first.id]["estimated_wait"] == 0.0
    assert snapshots[second.id]["queue_position"] == 2
    assert snapshots[second.id]["estimated_wait"] == 10.0


def test_job_manager_uses_default_wait_without_history() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]

    job = manager.submit(
        "convert",
        [sys.executable, "-m", "vd", "convert", "video.mp4"],
    )

    snapshot = manager.get(job.id)

    assert snapshot is not None
    assert snapshot["queue_position"] == 1
    assert snapshot["estimated_wait"] == 0.0


def test_job_manager_estimates_remaining_time_of_running_job() -> None:
    manager = jobs.JobManager()
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    manager._durations.setdefault("download", deque([10.0]))
    running = manager.submit(
        "download",
        [sys.executable, "-m", "vd", "download", "https://example.com/uno"],
    )
    with manager._lock:
        job = manager._jobs[running.id]
        job.status = "running"
        job.started_at = time.time() - 4.0
    queued = manager.submit(
        "download",
        [sys.executable, "-m", "vd", "download", "https://example.com/dos"],
    )

    snapshots = {job["id"]: job for job in manager.list_jobs()}

    assert snapshots[running.id]["queue_position"] is None
    assert 5.0 <= snapshots[running.id]["estimated_wait"] <= 7.0
    assert snapshots[queued.id]["queue_position"] == 1
    assert 5.0 <= snapshots[queued.id]["estimated_wait"] <= 7.0


def _preview_probe(path: Path) -> dict:
    return {
        "path": str(path),
        "duration": 60.0,
        "size": 12_000_000,
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
        "video_codec": "h264",
        "audio_codec": "aac",
        "has_video": True,
        "has_audio": True,
        "format_name": "mov,mp4",
    }


def test_convert_preview_returns_source_estimate_and_metadata(monkeypatch, tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    monkeypatch.setattr(converter, "probe", _preview_probe)
    repo = SimpleNamespace(
        find_by_path=lambda _path: SimpleNamespace(
            title="Demo",
            genre="Drama",
            tags=("uno", "dos"),
            rating=None,
        )
    )
    client, _ = make_client(history_repository=repo)  # type: ignore[arg-type]

    response = client.post(
        "/api/convert/preview",
        json={"path": str(media), "action": "resolution", "value": "720"},
        headers=headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["source"]["resolution"] == "1920x1080"
    assert data["source"]["name"] == "video.mp4"
    assert data["estimate"]["resolution"] == "1280x720"
    assert data["estimate"]["size"] > 0
    assert data["metadata"] == {
        "title": "Demo",
        "genre": "Drama",
        "tags": ["uno", "dos"],
        "rating": None,
        "known": True,
    }


def test_convert_preview_uses_filename_without_history(monkeypatch, tmp_path: Path) -> None:
    media = tmp_path / "mi-video.mp4"
    media.write_bytes(b"datos")
    monkeypatch.setattr(converter, "probe", _preview_probe)
    monkeypatch.setattr(history, "find_download_by_path", lambda _path: None)
    client, _ = make_client()

    response = client.post(
        "/api/convert/preview",
        json={"path": str(media), "action": "info"},
        headers=headers(),
    )

    assert response.status_code == 200
    assert response.json()["metadata"]["title"] == "mi-video"
    assert response.json()["metadata"]["known"] is False


def test_convert_preview_rejects_invalid_value(monkeypatch, tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    monkeypatch.setattr(converter, "probe", _preview_probe)
    client, _ = make_client()

    response = client.post(
        "/api/convert/preview",
        json={"path": str(media), "action": "format", "value": "exe"},
        headers=headers(),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Formato no valido."


def test_convert_preview_missing_file(tmp_path: Path) -> None:
    client, _ = make_client()

    response = client.post(
        "/api/convert/preview",
        json={"path": str(tmp_path / "nope.mp4"), "action": "info"},
        headers=headers(),
    )

    assert response.status_code == 404


def test_build_convert_command_includes_metadata(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    request = web_models.ConvertRequest(
        path=str(media),
        action="format",
        value="mkv",
        title="  Demo  ",
        genre=" Drama ",
        tags=[" meme ", "MEME", "", "tutorial"],
        rating=20,
    )

    command = web.build_convert_command(request)

    assert command[command.index("--title") + 1] == "Demo"
    assert command[command.index("--genre") + 1] == "Drama"
    assert command.count("--tag") == 3
    assert command[command.index("--tag") + 1] == "meme"
    assert command[command.index("--tag", command.index("--tag") + 1) + 1] == "MEME"
    assert command[command.index("--rating") + 1] == "20"


def test_build_convert_command_includes_output_dir_and_name(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    folder = tmp_path / "salida"

    request = web_models.ConvertRequest(
        path=str(media),
        action="format",
        value="mkv",
        output_dir=f"  {folder}  ",
        name="  corto  ",
    )

    command = web.build_convert_command(request)

    assert folder.is_dir()
    assert command[command.index("--output") + 1] == str(folder)
    assert command[command.index("--name") + 1] == "corto"


def test_build_convert_command_rejects_output_dir_file(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    blocker = tmp_path / "bloque"
    blocker.write_bytes(b"datos")

    request = web_models.ConvertRequest(
        path=str(media), action="format", value="mkv", output_dir=str(blocker)
    )

    with pytest.raises(ValueError, match="no es una carpeta"):
        web.build_convert_command(request)


@pytest.mark.parametrize("name", ["a/b", "a\\b", ".", ".."])
def test_build_convert_command_rejects_name_with_path(tmp_path: Path, name: str) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")

    request = web_models.ConvertRequest(path=str(media), action="format", value="mkv", name=name)

    with pytest.raises(ValueError, match="rutas"):
        web.build_convert_command(request)


def test_build_convert_command_rejects_long_name(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")

    request = web_models.ConvertRequest(
        path=str(media), action="format", value="mkv", name="x" * 101
    )

    with pytest.raises(ValueError, match="100 caracteres"):
        web.build_convert_command(request)


def test_convert_metadata_ui_is_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="convert-preview"',
        'id="convert-source"',
        'id="convert-estimate"',
        'id="convert-title"',
        'id="convert-genre"',
        'id="convert-tags-input"',
        'id="convert-rating"',
        'id="convert-preview-refresh"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "renderConvertPreview",
        "loadConvertPreview",
        "scheduleConvertPreview",
        "commitConvertTags",
    ):
        assert token in script

    styles = ui_styles(client)
    assert ".preview-grid" in styles


def test_convert_output_and_notification_ui_is_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="convert-output"',
        'id="convert-name"',
        'id="browse-convert-output"',
        'id="notify-jobs"',
        'id="notify-sound"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "trackFinishedJobs",
        "updateTitleBadge",
        "playNotificationSound",
        "vd-notify",
        "browse-convert-output",
    ):
        assert token in script


def test_jobs_endpoints() -> None:
    manager = FakeManager()
    manager.jobs["abc"] = {
        "id": "abc",
        "kind": "download",
        "status": "running",
        "progress": 10.0,
        "message": "Descargando",
        "log": ["linea"],
        "created_at": 0.0,
        "started_at": 0.0,
        "finished_at": None,
        "returncode": None,
    }
    client, _ = make_client(manager)

    listing = client.get("/api/jobs", headers=headers())
    assert listing.status_code == 200
    assert [job["id"] for job in listing.json()["jobs"]] == ["abc"]

    detail = client.get("/api/jobs/abc", headers=headers())
    assert detail.status_code == 200
    assert detail.json()["message"] == "Descargando"

    assert client.get("/api/jobs/nope", headers=headers()).status_code == 404
    assert client.post("/api/jobs/abc/cancel", headers=headers()).status_code == 200
    assert client.post("/api/jobs/nope/cancel", headers=headers()).status_code == 409


def test_jobs_delete_and_clear_finished_endpoints() -> None:
    client, manager = make_client()
    manager.jobs["done"] = {"id": "done", "kind": "download", "status": "done"}
    manager.jobs["failed"] = {"id": "failed", "kind": "convert", "status": "error"}
    manager.jobs["running"] = {"id": "running", "kind": "download", "status": "running"}

    assert client.delete("/api/jobs/done", headers=headers()).json() == {"deleted": True}
    assert client.delete("/api/jobs/running", headers=headers()).status_code == 409
    assert client.delete("/api/jobs/nope", headers=headers()).status_code == 409
    assert "done" not in manager.jobs

    assert client.delete("/api/jobs", headers=headers()).json() == {"deleted": 1}
    assert "failed" not in manager.jobs
    assert "running" in manager.jobs


def test_jobs_open_endpoint_uses_result_path(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / "video.mp4"
    target.write_bytes(b"x")
    opened: list[tuple[str, str]] = []

    def fake_open(path: str, kind: str = "file") -> Path:
        opened.append((path, kind))
        return Path(path).parent if kind == "folder" else Path(path)

    monkeypatch.setattr(web, "open_local_path", fake_open)
    client, manager = make_client()
    manager.jobs["done"] = {
        "id": "done",
        "kind": "download",
        "status": "done",
        "result_path": str(target),
        "output_dir": str(target.parent),
    }

    response = client.post("/api/jobs/done/open", json={"kind": "file"}, headers=headers())
    assert response.status_code == 200
    assert response.json()["opened"] is True
    assert opened[-1] == (str(target), "file")

    folder = client.post("/api/jobs/done/open", json={"kind": "folder"}, headers=headers())
    assert folder.status_code == 200
    assert opened[-1] == (str(target), "folder")


def test_jobs_open_endpoint_rejects_missing_result_path() -> None:
    client, manager = make_client()
    manager.jobs["done"] = {"id": "done", "kind": "download", "status": "done"}

    response = client.post("/api/jobs/done/open", json={}, headers=headers())
    assert response.status_code == 400
    assert client.post("/api/jobs/nope/open", json={}, headers=headers()).status_code == 404


def test_jobs_cleanup_and_server_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in ('id="server"', 'id="jobs-clear-finished"', "Servidor de segmentos"):
        assert element in page

    script = ui_script(client)
    for token in (
        "clearFinishedJobs",
        "deleteJob",
        "ensureServerOption",
        "pendingSubtitle",
        "entry.server",
        'server: $("server").value || null',
    ):
        assert token in script


def test_check_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(
        diagnostics,
        "run_diagnostics",
        lambda _settings=None: {"ok": True, "text": "ffmpeg: ok\n"},
    )
    client, _ = make_client()

    response = client.get("/api/check", headers=headers())

    assert response.status_code == 200
    assert response.json() == {"ok": True, "text": "ffmpeg: ok\n"}


def test_browse_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(web, "choose_path", lambda kind: f"C:/{kind}")
    client, _ = make_client()

    response = client.post("/api/browse", json={"kind": "folder"}, headers=headers())

    assert response.status_code == 200
    assert response.json() == {"path": "C:/folder", "cancelled": False}


def test_browse_endpoint_reports_dialog_error(monkeypatch) -> None:
    def fail(_kind: str) -> str:
        raise RuntimeError("sin tkinter")

    monkeypatch.setattr(web, "choose_path", fail)
    client, _ = make_client()

    response = client.post("/api/browse", json={"kind": "file"}, headers=headers())

    assert response.status_code == 501
    assert response.json()["detail"] == "sin tkinter"


def test_normalize_url() -> None:
    assert web.normalize_url("example.com/video") == "https://example.com/video"
    assert web.normalize_url(" http://example.com ") == "http://example.com"
    with pytest.raises(ValueError, match="vacía"):
        web.normalize_url("   ")


def test_build_download_command_minimal() -> None:
    request = web_models.DownloadRequest(url="https://example.com/video")

    command = web.build_download_command(request)

    assert command == [
        "-m",
        "vd",
        "download",
        "https://example.com/video",
        "--yes",
        "--output",
        str(web.DOWNLOADS_DIR),
        "--no-playlist",
    ]


def test_build_download_command_only_new() -> None:
    request = web_models.DownloadRequest(url="https://example.com/video", only_new=True)

    command = web.build_download_command(request)

    assert "--only-new" in command
    assert "--only-new" not in web.build_download_command(
        web_models.DownloadRequest(url="https://example.com/video")
    )


def test_build_download_command_explicit_no_cookies() -> None:
    request = web_models.DownloadRequest(url="https://youtu.be/abc", cookies="none")

    command = web.build_download_command(request)

    assert command[command.index("--cookies") + 1] == "none"


def test_build_download_command_normalizes_tags_and_genre() -> None:
    request = web_models.DownloadRequest(
        url="https://example.com/video",
        tags=[" meme ", "MEME", "", "tutorial"],
        genre="  Comedia  ",
        embed_tags=True,
    )

    command = web.build_download_command(request)

    assert command.count("--tag") == 2
    assert command[command.index("--tag") + 1] == "meme"
    assert command[command.index("--tag", command.index("--tag") + 1) + 1] == "tutorial"
    assert command[command.index("--genre") + 1] == "Comedia"
    assert "--embed-tags" in command


def test_build_convert_command_actions(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")

    cases = [
        (
            web_models.ConvertRequest(path=str(media), action="resolution", value="720"),
            ["--resolution", "720"],
        ),
        (
            web_models.ConvertRequest(path=str(media), action="format", value="mkv"),
            ["--format", "mkv"],
        ),
        (
            web_models.ConvertRequest(path=str(media), action="format", value="mp4"),
            ["--format", "mp4"],
        ),
        (
            web_models.ConvertRequest(path=str(media), action="audio", value="mp3"),
            ["--audio", "mp3"],
        ),
        (
            web_models.ConvertRequest(path=str(media), action="compress", value="28"),
            ["--compress", "28"],
        ),
        (
            web_models.ConvertRequest(path=str(media), action="trim", start=1.0, end=2.5),
            ["--trim", "1.0", "2.5"],
        ),
        (web_models.ConvertRequest(path=str(media), action="info"), ["--info"]),
    ]

    for request, expected in cases:
        command = web.build_convert_command(request)
        assert command[:4] == ["-m", "vd", "convert", str(media)]
        assert command[4:] == expected


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (web_models.ConvertRequest(path="no-existe.mp4", action="info"), "No existe el archivo"),
        (
            web_models.ConvertRequest(path="video.mp4", action="resolution", value="9000"),
            "Resolución no válida.",
        ),
        (
            web_models.ConvertRequest(path="video.mp4", action="format", value="exe"),
            "Formato no válido.",
        ),
        (
            web_models.ConvertRequest(path="video.mp4", action="audio", value="flac"),
            "Formato de audio no válido.",
        ),
        (
            web_models.ConvertRequest(path="video.mp4", action="compress", value="50"),
            "Nivel de compresión no válido.",
        ),
        (
            web_models.ConvertRequest(path="video.mp4", action="trim", start=5, end=2),
            "Los tiempos deben cumplir",
        ),
    ],
)
def test_build_convert_command_rejects_invalid(
    tmp_path: Path, payload: web_models.ConvertRequest, message: str
) -> None:
    if payload.path == "video.mp4":
        (tmp_path / "video.mp4").write_bytes(b"datos")
        payload.path = str(tmp_path / "video.mp4")
    else:
        payload.path = str(tmp_path / payload.path)

    with pytest.raises(ValueError, match=message):
        web.build_convert_command(payload)


def test_job_manager_runs_subprocess_and_parses_progress() -> None:
    manager = jobs.JobManager()
    try:
        job = manager.submit(
            "download",
            [
                sys.executable,
                "-c",
                "print('Descargando 42.5%'); print('Archivo guardado: demo.mp4')",
            ],
        )
        result = wait_for_status(manager, job.id, {"done"})

        assert result["returncode"] == 0
        assert result["progress"] == 100.0
        assert result["message"] == "demo.mp4"
        assert any("42.5%" in line for line in result["log"])
    finally:
        manager.shutdown()


def test_job_manager_reports_failure() -> None:
    manager = jobs.JobManager()
    try:
        job = manager.submit(
            "convert",
            [sys.executable, "-c", "import sys; print('fallo controlado'); sys.exit(3)"],
        )
        result = wait_for_status(manager, job.id, {"error"})

        assert result["returncode"] == 3
        assert result["message"] == "fallo controlado"
    finally:
        manager.shutdown()


def test_job_manager_cancel() -> None:
    manager = jobs.JobManager()
    try:
        job = manager.submit(
            "download",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        wait_for_process(manager, job.id)

        assert manager.cancel(job.id) is True
        result = wait_for_status(manager, job.id, {"cancelled"})
        assert result["message"] == "Cancelado."
        assert manager.cancel(job.id) is False
    finally:
        manager.shutdown()


def test_job_manager_cancel_before_start() -> None:
    manager = jobs.JobManager()
    try:
        job = manager.submit(
            "download",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        assert manager.cancel(job.id) is True

        result = wait_for_status(manager, job.id, {"cancelled"})
        assert result["message"] == "Cancelado."
    finally:
        manager.shutdown()


def test_job_manager_forces_utf8_logs() -> None:
    manager = jobs.JobManager()
    try:
        job = manager.submit(
            "convert",
            [sys.executable, "-c", "print('canci\\u00f3n')"],
        )
        result = wait_for_status(manager, job.id, {"done"})

        assert "canción" in result["log"]
    finally:
        manager.shutdown()


def test_subprocess_env_forces_utf8(monkeypatch) -> None:
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    monkeypatch.setenv("PYTHONUNBUFFERED", "0")

    env = util.subprocess_env()

    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONUNBUFFERED"] == "1"


class _FakeProcess:
    def __init__(self, *, running: bool = True) -> None:
        self.pid = 4321
        self.running = running
        self.terminated = False

    def poll(self):
        return None if self.running else 0

    def terminate(self) -> None:
        self.terminated = True


def test_terminate_tree_uses_taskkill_on_windows(monkeypatch) -> None:
    calls: list[list[str]] = []
    process = _FakeProcess()
    monkeypatch.setattr(util.sys, "platform", "win32")
    monkeypatch.setattr(
        util.subprocess,
        "run",
        lambda cmd, **_kwargs: calls.append(list(cmd)),
    )

    util.terminate_tree(process)  # type: ignore[arg-type]

    assert calls == [["taskkill", "/PID", "4321", "/T", "/F"]]
    assert process.terminated is False


def test_terminate_tree_falls_back_when_taskkill_fails(monkeypatch) -> None:
    process = _FakeProcess()

    def fail(*_args, **_kwargs):
        raise OSError("sin taskkill")

    monkeypatch.setattr(util.sys, "platform", "win32")
    monkeypatch.setattr(util.subprocess, "run", fail)

    util.terminate_tree(process)  # type: ignore[arg-type]

    assert process.terminated is True


def test_terminate_tree_uses_process_group_on_posix(monkeypatch) -> None:
    killed: list[tuple[int, int]] = []
    process = _FakeProcess()
    monkeypatch.setattr(util.sys, "platform", "linux")
    monkeypatch.setattr(util.os, "getpgid", lambda _pid: 99, raising=False)
    monkeypatch.setattr(
        util.os, "killpg", lambda pgid, sig: killed.append((pgid, sig)), raising=False
    )

    util.terminate_tree(process)  # type: ignore[arg-type]

    assert killed == [(99, util.signal.SIGTERM)]


def test_terminate_tree_falls_back_when_killpg_fails(monkeypatch) -> None:
    process = _FakeProcess()

    def fail(*_args, **_kwargs):
        raise OSError("sin grupo")

    monkeypatch.setattr(util.sys, "platform", "linux")
    monkeypatch.setattr(util.os, "getpgid", lambda _pid: 99, raising=False)
    monkeypatch.setattr(util.os, "killpg", fail, raising=False)

    util.terminate_tree(process)  # type: ignore[arg-type]

    assert process.terminated is True


def test_terminate_tree_ignores_finished_process(monkeypatch) -> None:
    process = _FakeProcess(running=False)
    monkeypatch.setattr(util.sys, "platform", "win32")
    monkeypatch.setattr(
        util.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("no debe llamar")
    )

    util.terminate_tree(process)  # type: ignore[arg-type]

    assert process.terminated is False


def test_job_manager_prunes_old_jobs() -> None:
    manager = jobs.JobManager(max_jobs=2)
    try:
        for index in range(3):
            job = manager.submit(
                "download",
                [sys.executable, "-c", f"print('trabajo {index}')"],
            )
            wait_for_status(manager, job.id, {"done"})

        assert len(manager.list_jobs()) == 2
    finally:
        manager.shutdown()


def test_free_port_returns_a_port() -> None:
    port = web.free_port()

    assert isinstance(port, int)
    assert 0 < port < 65536


def test_choose_path_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="Tipo de diálogo"):
        web.choose_path("otro")


def test_dialog_script_is_valid_python() -> None:
    # El script se ejecuta con `python -c`: debe compilar tal cual.
    compile(web._DIALOG_SCRIPT, "<string>", "exec")
    assert "chr(10).join" in web._DIALOG_SCRIPT


def test_choose_path_returns_selection(monkeypatch) -> None:
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout=" C:/videos \n", stderr="")

    monkeypatch.setattr(web.subprocess, "run", fake_run)

    assert web.choose_path("folder") == "C:/videos"


def test_choose_path_wraps_subprocess_error(monkeypatch) -> None:
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="tkinter no disponible")

    monkeypatch.setattr(web.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="tkinter no disponible"):
        web.choose_path("file")


def test_run_starts_uvicorn(monkeypatch, capsys) -> None:
    captured: dict = {}

    def fake_run(app, **kwargs):
        captured["app"] = app
        captured.update(kwargs)

    monkeypatch.setattr("uvicorn.run", fake_run)

    assert web.run(port=8765, open_browser=False) == 0
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8765
    assert captured["log_level"] == "warning"
    assert "http://127.0.0.1:8765/?token=" in capsys.readouterr().out


def test_parse_scheduled_at_accepts_local_and_rejects_invalid() -> None:
    from datetime import datetime, timedelta

    moment = datetime.now() + timedelta(days=1)
    parsed = web.parse_scheduled_at(moment.strftime("%Y-%m-%dT%H:%M"))
    assert parsed is not None and parsed > time.time()
    assert web.parse_scheduled_at(None) is None
    assert web.parse_scheduled_at("   ") is None
    with pytest.raises(ValueError, match="no es válida"):
        web.parse_scheduled_at("mañana")
    with pytest.raises(ValueError, match="un año"):
        web.parse_scheduled_at("2099-01-01T10:00")


def test_download_endpoint_schedules_download() -> None:
    from datetime import datetime, timedelta

    client, manager = make_client()
    when = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")

    response = client.post(
        "/api/download",
        json={"url": "https://example.com/v", "scheduled_at": when},
        headers=headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "job-1"
    assert data["scheduled_at"] > time.time()
    assert manager.jobs["job-1"]["status"] == "scheduled"

    invalid = client.post(
        "/api/download",
        json={"url": "https://example.com/v", "scheduled_at": "cuando sea"},
        headers=headers(),
    )
    assert invalid.status_code == 400


def test_presets_endpoints_crud(tmp_path: Path) -> None:
    repository = SQLitePresetRepository(tmp_path / "presets.db")
    client, _ = make_client(preset_repository=repository)

    created = client.post(
        "/api/presets",
        json={
            "name": "1080p con etiquetas",
            "kind": "download",
            "settings": {"quality": 1080, "tags": ["demo"]},
        },
        headers=headers(),
    )
    assert created.status_code == 200
    preset_id = created.json()["preset"]["id"]

    listing = client.get("/api/presets", params={"kind": "download"}, headers=headers())
    assert listing.status_code == 200
    assert [item["name"] for item in listing.json()["presets"]] == ["1080p con etiquetas"]
    assert (
        client.get("/api/presets", params={"kind": "convert"}, headers=headers()).json()["presets"]
        == []
    )

    updated = client.post(
        "/api/presets",
        json={"name": "1080p con etiquetas", "kind": "download", "settings": {"quality": 720}},
        headers=headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["preset"]["id"] == preset_id
    assert updated.json()["preset"]["settings"] == {"quality": 720}

    assert (
        client.post(
            "/api/presets",
            json={"name": "   ", "kind": "download", "settings": {}},
            headers=headers(),
        ).status_code
        == 400
    )
    assert client.delete(f"/api/presets/{preset_id}", headers=headers()).json() == {"deleted": True}
    assert client.delete("/api/presets/999", headers=headers()).status_code == 404


def test_convert_batch_endpoint_submits_each_file(tmp_path: Path, monkeypatch) -> None:
    client, manager = make_client()
    monkeypatch.setattr(routes_convert, "conversion_space_error", lambda path, request: None)
    first = tmp_path / "uno.mp4"
    second = tmp_path / "dos.mkv"
    first.write_bytes(b"x")
    second.write_bytes(b"x")

    response = client.post(
        "/api/convert/batch",
        json={
            "paths": [str(first), str(second), "   "],
            "action": "format",
            "value": "mkv",
        },
        headers=headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert [item["path"] for item in data["jobs"]] == [str(first), str(second)]
    assert data["errors"] == []
    assert len(manager.submitted) == 2
    assert all("--format" in job.command and "mkv" in job.command for job in manager.submitted)

    empty = client.post("/api/convert/batch", json={"paths": []}, headers=headers())
    assert empty.status_code == 400


def test_convert_batch_rejects_name(tmp_path: Path) -> None:
    client, manager = make_client()
    media = tmp_path / "uno.mp4"
    media.write_bytes(b"x")

    response = client.post(
        "/api/convert/batch",
        json={
            "paths": [str(media)],
            "action": "format",
            "value": "mkv",
            "name": "corto",
        },
        headers=headers(),
    )

    assert response.status_code == 400
    assert "individual" in response.json()["detail"]
    assert manager.submitted == []


def test_convert_batch_forwards_output_dir(tmp_path: Path, monkeypatch) -> None:
    client, manager = make_client()
    monkeypatch.setattr(routes_convert, "conversion_space_error", lambda path, request: None)
    media = tmp_path / "uno.mp4"
    media.write_bytes(b"x")
    folder = tmp_path / "salida"

    response = client.post(
        "/api/convert/batch",
        json={
            "paths": [str(media)],
            "action": "format",
            "value": "mkv",
            "output_dir": str(folder),
        },
        headers=headers(),
    )

    assert response.status_code == 200
    command = manager.submitted[0].command
    assert command[command.index("--output") + 1] == str(folder)
    assert folder.is_dir()


def test_convert_space_check_returns_507(tmp_path: Path, monkeypatch) -> None:
    client, manager = make_client()
    source = tmp_path / "video.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "probe", lambda path: {})
    monkeypatch.setattr(converter, "estimate_output", lambda *args, **kwargs: {"size": 10_000_000})
    monkeypatch.setattr(routes_convert, "disk_free", lambda path: 1_000)

    response = client.post(
        "/api/convert",
        json={"path": str(source), "action": "format", "value": "mkv"},
        headers=headers(),
    )

    assert response.status_code == 507
    assert response.json()["required"] == 10_500_000
    assert response.json()["free"] == 1_000
    assert manager.submitted == []


def test_convert_continues_when_estimate_fails(tmp_path: Path, monkeypatch) -> None:
    client, manager = make_client()
    source = tmp_path / "video.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(converter, "probe", lambda path: {})

    def failing(*_args, **_kwargs):
        raise ValueError("no se puede estimar")

    monkeypatch.setattr(converter, "estimate_output", failing)

    response = client.post(
        "/api/convert",
        json={"path": str(source), "action": "format", "value": "mkv"},
        headers=headers(),
    )

    assert response.status_code == 200
    assert len(manager.submitted) == 1


def test_update_check_endpoint(monkeypatch) -> None:
    client, _ = make_client()
    monkeypatch.setattr(
        web.updates,
        "check_update",
        lambda force=False: {
            "installed": "2026.01.01",
            "latest": "2026.02.02",
            "update_available": True,
            "error": None,
        },
    )

    response = client.get("/api/update-check", params={"force": "true"}, headers=headers())

    assert response.status_code == 200
    assert response.json()["update_available"] is True


def test_browse_files_endpoint(monkeypatch) -> None:
    client, _ = make_client()
    monkeypatch.setattr(web, "choose_path", lambda kind: "C:/a.mp4\nC:/b.mkv\n")

    response = client.post("/api/browse", json={"kind": "files"}, headers=headers())

    assert response.status_code == 200
    assert response.json() == {"paths": ["C:/a.mp4", "C:/b.mkv"], "cancelled": False}


def test_ui_v27_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="download-preset"',
        'id="download-preset-apply"',
        'id="download-preset-save"',
        'id="schedule-at"',
        'id="convert-preset"',
        'id="convert-batch"',
        'id="convert-paths"',
        'id="browse-files"',
        'id="update-check-button"',
        'id="update-status"',
    ):
        assert element in page

    script = ui_script(client)
    for token in (
        "applyDownloadPreset",
        "collectDownloadForm",
        "collectDownloadSettings",
        "syncBatchMode",
        "convertConfiguration",
        "formatScheduled",
        "checkYtdlp",
        "PENDING_STATES",
        "savePreset",
    ):
        assert token in script

    styles = ui_styles(client)
    for selector in (".preset-row", 'input[type="datetime-local"]', "textarea"):
        assert selector in styles


def test_ui_subtitle_tracks_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="subtitle-tracks-container"',
        'id="subtitle-empty"',
        'id="subtitle-format"',
        'id="embed-subtitles"',
        'id="subtitles-select-all"',
        'id="subtitles-select-none"',
    ):
        assert element in page

    downloads = "\n".join(
        client.get(f"/static/js/features/{name}.js").text
        for name in ("download_form", "download_probe")
    )
    for token in (
        "subtitle_tracks",
        "subtitle_format",
        "embed_subtitles",
        "renderSubtitleTracks",
        "selectAllSubtitles",
        "updateSubtitleControls",
    ):
        assert token in downloads

    history = client.get("/static/js/features/history_download_items.js").text
    for token in ("historySubtitleTracks", "download-subtitles", "subtitle-badge"):
        assert token in history

    styles = ui_styles(client)
    for selector in (".subtitle-track", ".subtitle-badge", ".download-subtitles"):
        assert selector in styles


def test_index_accepts_cookie_without_token() -> None:
    client, _ = make_client()
    client.cookies.set("vd_token", TOKEN)

    response = client.get("/")

    assert response.status_code == 200
    assert "descargador" in response.text


def test_parse_scheduled_at_accepts_aware_datetime() -> None:
    from datetime import datetime, timedelta

    moment = (datetime.now(UTC) + timedelta(days=1)).isoformat()

    assert web.parse_scheduled_at(moment) > time.time()


def test_disk_free_walks_up_and_tolerates_errors(tmp_path: Path, monkeypatch) -> None:
    missing = tmp_path / "no" / "existe"
    assert isinstance(util.disk_free(missing), int)

    def failing(_path: str) -> None:
        raise OSError("sin disco")

    monkeypatch.setattr(util.shutil, "disk_usage", failing)
    assert util.disk_free(tmp_path) is None


def test_conversion_space_error_returns_none_when_unknown(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "video.mp4"
    source.write_bytes(b"x")
    request = web_models.ConvertRequest(path=str(source), action="format", value="mkv")
    info = web_models.ConvertRequest(path=str(source), action="info")

    assert routes_convert.conversion_space_error(source, info) is None

    monkeypatch.setattr(converter, "probe", lambda path: {})
    monkeypatch.setattr(converter, "estimate_output", lambda *args, **kwargs: {})
    assert routes_convert.conversion_space_error(source, request) is None

    monkeypatch.setattr(converter, "estimate_output", lambda *args, **kwargs: {"size": 100})
    monkeypatch.setattr(routes_convert, "disk_free", lambda path: None)
    assert routes_convert.conversion_space_error(source, request) is None

    monkeypatch.setattr(routes_convert, "disk_free", lambda path: 10_000)
    assert routes_convert.conversion_space_error(source, request) is None


def test_conversion_space_error_checks_output_dir(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "video.mp4"
    source.write_bytes(b"x")
    folder = tmp_path / "salida"
    request = web_models.ConvertRequest(
        path=str(source), action="format", value="mkv", output_dir=str(folder)
    )
    seen: list[Path] = []

    monkeypatch.setattr(converter, "probe", lambda path: {})
    monkeypatch.setattr(converter, "estimate_output", lambda *args, **kwargs: {"size": 100})
    monkeypatch.setattr(routes_convert, "disk_free", lambda path: seen.append(path) or 10_000)

    assert routes_convert.conversion_space_error(source, request) is None
    assert seen == [folder]


def test_convert_batch_reports_invalid_space_and_duplicate(tmp_path: Path, monkeypatch) -> None:
    client, _ = make_client(DuplicateManager())
    missing = tmp_path / "no-existe.mp4"
    space = tmp_path / "sin-espacio.mp4"
    space.write_bytes(b"x")
    duplicate = tmp_path / "duplicado.mp4"
    duplicate.write_bytes(b"x")

    def fake_space(path: Path, request: object) -> dict | None:
        if path.name == "sin-espacio.mp4":
            return {"detail": "sin espacio", "required": 10, "free": 1}
        return None

    monkeypatch.setattr(routes_convert, "conversion_space_error", fake_space)

    response = client.post(
        "/api/convert/batch",
        json={
            "paths": [str(missing), str(space), str(duplicate)],
            "action": "format",
            "value": "mkv",
        },
        headers=headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["jobs"] == []
    assert [error["status"] for error in data["errors"]] == [400, 507, 409]
    assert data["errors"][2]["job_id"] == "dup"


def test_convert_batch_rejects_too_many_files() -> None:
    client, _ = make_client()

    response = client.post(
        "/api/convert/batch",
        json={"paths": [f"C:/{index}.mp4" for index in range(51)]},
        headers=headers(),
    )

    assert response.status_code == 400


def test_retry_endpoint_reports_duplicate() -> None:
    manager = DuplicateManager()
    manager.jobs["job-1"] = {
        "id": "job-1",
        "kind": "download",
        "command": ["x"],
        "status": "error",
    }
    client, _ = make_client(manager)

    response = client.post("/api/jobs/job-1/retry", headers=headers())

    assert response.status_code == 409
    assert response.json()["job_id"] == "dup"


def test_history_lookup_rejects_empty_url() -> None:
    client, _ = make_client()

    response = client.get("/api/history/lookup", params={"url": "   "}, headers=headers())

    assert response.status_code == 400


def test_build_download_command_adds_subtitles_and_cookie_path(monkeypatch, tmp_path: Path) -> None:
    cookie = tmp_path / "cookies.txt"
    cookie.write_text("# cookies", encoding="utf-8")
    monkeypatch.setattr(web_mappers, "resolve_cookie_path", lambda _value, **_kwargs: cookie)
    request = web_models.DownloadRequest(
        url="https://example.com/v",
        subtitle="es",
        automatic_subtitle=True,
        cookies="archivo",
        output=str(tmp_path / "salida"),
    )

    command = web.build_download_command(request)

    assert command[command.index("--sub-langs") + 1] == "es"
    assert "--write-auto-subs" in command
    assert command[command.index("--cookies") + 1] == str(cookie)


def test_build_download_command_supports_multiple_subtitle_tracks(tmp_path: Path) -> None:
    request = web_models.DownloadRequest(
        url="https://example.com/v",
        subtitles=[
            web_models.SubtitleTrackRequest(language="en"),
            web_models.SubtitleTrackRequest(language="es"),
            web_models.SubtitleTrackRequest(language="ja", automatic=True),
        ],
        subtitle_format="srt",
        embed_subtitles=True,
        output=str(tmp_path / "salida"),
    )

    command = web.build_download_command(request)

    assert command.count("--sub-langs") == 2
    assert "--write-subs" not in command
    assert command[command.index("--sub-langs") + 1] == "en,es"
    assert command[command.index("--write-auto-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs", command.index("--sub-langs") + 1) + 1] == "ja"
    assert command[command.index("--sub-format") + 1] == "srt"
    assert "--embed-subs" in command


def test_build_download_command_skips_auto_subs_and_unresolved_cookies(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(web_mappers, "resolve_cookie_path", lambda _value, **_kwargs: None)
    request = web_models.DownloadRequest(
        url="https://example.com/v",
        subtitle="es",
        cookies="desconocido",
        output=str(tmp_path / "salida"),
    )

    command = web.build_download_command(request)

    assert command[command.index("--sub-langs") + 1] == "es"
    assert "--write-subs" in command
    assert "--write-auto-subs" not in command
    assert "--cookies" not in command


def test_job_manager_prune_stops_at_active_job() -> None:
    manager = jobs.JobManager(max_jobs=0, persist=False)
    try:
        job = jobs.Job(id="job", kind="download", command=["x"], status="queued")
        manager._jobs[job.id] = job
        manager._order.append(job.id)

        manager._prune_locked()

        assert list(manager._order) == [job.id]
    finally:
        manager.shutdown()


def test_build_convert_command_trim_requires_bounds(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    request = web_models.ConvertRequest(path=str(media), action="trim")

    with pytest.raises(ValueError, match="Indica el inicio"):
        web.build_convert_command(request)


def test_canonical_path_falls_back_when_resolve_fails(monkeypatch) -> None:
    def fail(_path, strict=False):
        raise OSError("sin acceso")

    monkeypatch.setattr(util.Path, "resolve", fail)

    result = util.canonical_path("relativo.mp4")

    assert result == util.os.path.normcase(str(util.Path("relativo.mp4").absolute()))


def test_job_manager_ignores_unknown_jobs_in_estimates() -> None:
    manager = jobs.JobManager(persist=False)
    try:
        manager._order.append("fantasma")
        assert manager._queue_estimates_locked() == {}
        assert manager.get("fantasma") is None
    finally:
        manager.shutdown()


def test_job_manager_shutdown_terminates_processes(monkeypatch) -> None:
    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="job", kind="download", command=["x"])
    job.status = "running"
    process = SimpleNamespace()
    job.process = process
    manager._jobs[job.id] = job
    manager._order.append(job.id)
    terminated: list[object] = []
    monkeypatch.setattr(jobs, "terminate_tree", lambda current: terminated.append(current))

    manager.shutdown()

    assert terminated == [process]


def test_job_manager_run_finishes_cancelled_before_start() -> None:
    manager = jobs.JobManager(persist=False)
    try:
        job = jobs.Job(id="job", kind="download", command=["x"])
        job.cancel_requested = True

        manager._run(job)

        assert job.status == "cancelled"
        assert job.message == "Cancelado."
    finally:
        manager.shutdown()


class _ProcessWithoutStdout:
    pid = 1234
    stdout = None

    def poll(self):
        return None

    def wait(self) -> int:
        return 0


def test_job_manager_run_handles_process_without_stdout(monkeypatch) -> None:
    manager = jobs.JobManager(persist=False)
    try:
        job = jobs.Job(id="job", kind="download", command=["x"])
        monkeypatch.setattr(
            web.subprocess, "Popen", lambda *_args, **_kwargs: _ProcessWithoutStdout()
        )

        manager._run(job)

        assert job.status == "done"
        assert job.progress == 100.0
    finally:
        manager.shutdown()


def test_choose_path_wraps_os_error(monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise OSError("sin dialogo")

    monkeypatch.setattr(web.subprocess, "run", fail)

    with pytest.raises(RuntimeError, match="No se pudo abrir el diálogo"):
        web.choose_path("file")


def test_open_local_path_rejects_unknown_kind_and_missing_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Tipo de apertura"):
        web.open_local_path(tmp_path, "otro")
    with pytest.raises(FileNotFoundError, match="No existe el archivo"):
        web.open_local_path(tmp_path / "no-existe.mp4")
    with pytest.raises(FileNotFoundError, match="No existe la ruta"):
        web.open_local_path(tmp_path / "no" / "existe", "folder")


def test_open_local_path_uses_startfile_on_windows(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / "archivo.mp4"
    target.write_bytes(b"x")
    opened: list[str] = []
    monkeypatch.setattr(web.sys, "platform", "win32")
    monkeypatch.setattr(web.os, "startfile", lambda path: opened.append(path), raising=False)

    assert web.open_local_path(target) == target
    assert opened == [str(target)]


def test_open_local_path_wraps_windows_errors(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / "archivo.mp4"
    target.write_bytes(b"x")
    monkeypatch.setattr(web.sys, "platform", "win32")
    monkeypatch.setattr(web.os, "startfile", None, raising=False)

    with pytest.raises(RuntimeError, match="No se pudo abrir la ruta"):
        web.open_local_path(target)


@pytest.mark.parametrize(("platform", "opener"), [("darwin", "open"), ("linux", "xdg-open")])
def test_open_local_path_uses_system_opener(
    monkeypatch, tmp_path: Path, platform: str, opener: str
) -> None:
    target = tmp_path / "archivo.mp4"
    target.write_bytes(b"x")
    calls: list[list[str]] = []
    monkeypatch.setattr(web.sys, "platform", platform)
    monkeypatch.setattr(web.subprocess, "Popen", lambda cmd, **_kwargs: calls.append(cmd))

    assert web.open_local_path(target) == target
    assert calls == [[opener, str(target)]]


def test_open_local_path_wraps_popen_errors(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / "archivo.mp4"
    target.write_bytes(b"x")
    monkeypatch.setattr(web.sys, "platform", "linux")

    def fail(*_args, **_kwargs):
        raise OSError("sin xdg-open")

    monkeypatch.setattr(web.subprocess, "Popen", fail)

    with pytest.raises(RuntimeError, match="No se pudo abrir la ruta"):
        web.open_local_path(target)


def test_convert_preview_reports_probe_error(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"datos")
    client, _ = make_client()

    def fail(_path):
        raise util.FFmpegError("roto")

    monkeypatch.setattr(converter, "probe", fail)

    response = client.post(
        "/api/convert/preview",
        json={"path": str(media), "action": "info"},
        headers=headers(),
    )

    assert response.status_code == 422
    assert "No se pudo leer el archivo" in response.json()["detail"]


def test_history_endpoints_report_open_and_embed_errors(
    history_db: Path, tmp_path: Path, monkeypatch
) -> None:
    from vd import history

    client, _ = make_client()
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"datos")
    entry_id = history.record_download(
        url="https://a.example/v", title="Demo", path=media, db_path=history_db
    )
    assert entry_id is not None

    monkeypatch.setattr(
        web,
        "open_local_path",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("sin aplicación")),
    )
    assert client.post(f"/api/history/{entry_id}/open", headers=headers()).status_code == 502

    monkeypatch.setattr(
        metadata,
        "embed_metadata",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(metadata.MetadataError("roto")),
    )
    assert client.post(f"/api/history/{entry_id}/embed", headers=headers()).status_code == 502

    no_path = history.record_download(
        url="https://b.example/v", title="Sin ruta", db_path=history_db
    )
    assert no_path is not None
    assert client.post(f"/api/history/{no_path}/embed", headers=headers()).status_code == 400

    gone = history.record_download(
        url="https://c.example/v",
        title="Borrado",
        path=tmp_path / "ya-no.mp4",
        db_path=history_db,
    )
    assert gone is not None
    assert client.post(f"/api/history/{gone}/embed", headers=headers()).status_code == 404


def test_conversion_open_endpoint_reports_errors(
    history_db: Path, tmp_path: Path, monkeypatch
) -> None:
    from vd import history

    client, _ = make_client()
    no_output = history.record_conversion(
        source=tmp_path / "video.mp4",
        output=None,
        action="audio",
        value="mp3",
        title="Sin salida",
        db_path=history_db,
    )
    assert no_output is not None
    assert client.post(f"/api/conversions/{no_output}/open", headers=headers()).status_code == 400

    output = tmp_path / "video_720.mp4"
    output.write_bytes(b"x")
    entry_id = history.record_conversion(
        source=tmp_path / "video.mp4",
        output=output,
        action="resolution",
        value="720",
        db_path=history_db,
    )
    assert entry_id is not None

    monkeypatch.setattr(
        web,
        "open_local_path",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("no está")),
    )
    assert client.post(f"/api/conversions/{entry_id}/open", headers=headers()).status_code == 404

    monkeypatch.setattr(
        web,
        "open_local_path",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("sin aplicación")),
    )
    assert client.post(f"/api/conversions/{entry_id}/open", headers=headers()).status_code == 502


def test_run_uses_free_port_and_opens_browser(monkeypatch) -> None:
    started: dict[str, object] = {}

    class FakeTimer:
        def __init__(self, interval, function, args=()) -> None:
            started["interval"] = interval
            started["args"] = args

        def start(self) -> None:
            started["started"] = True

    def stop_immediately(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(web, "free_port", lambda: 4321)
    monkeypatch.setattr(web.threading, "Timer", FakeTimer)
    monkeypatch.setattr("uvicorn.run", stop_immediately)

    assert web.run(port=0, open_browser=True) == 0
    assert started["interval"] == 1.0
    assert started["started"] is True


def test_job_resume_endpoint() -> None:
    manager = FakeManager()
    manager.jobs["interrupted"] = {
        "id": "interrupted",
        "kind": "download",
        "command": ["python", "-m", "vd", "download", "url"],
        "status": "interrupted",
        "message": "Interrumpido",
    }
    manager.jobs["active"] = {
        "id": "active",
        "kind": "download",
        "command": ["python", "-m", "vd", "download", "otra"],
        "status": "running",
        "message": "",
    }
    client, _ = make_client(manager)

    response = client.post("/api/jobs/resume", headers=headers())

    assert response.status_code == 200
    payload = response.json()
    assert payload["resumed"] == 1
    assert payload["job_ids"] == ["interrupted"]
    assert manager.jobs["interrupted"]["status"] == "queued"
    assert manager.jobs["active"]["status"] == "running"


def test_job_manager_resumes_interrupted_jobs() -> None:
    manager = jobs.JobManager(persist=False)
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    command = [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    first = manager.submit("download", command)
    duplicate = manager.submit("download", ["otra", "url"])
    empty = manager.submit("convert", ["convertir"])
    with manager._lock:
        manager._jobs[first.id].status = "interrupted"
        manager._jobs[duplicate.id].status = "interrupted"
        manager._jobs[duplicate.id].command = list(command)
        manager._jobs[empty.id].status = "interrupted"
        manager._jobs[empty.id].command = []

    summary = manager.resume_interrupted()

    assert summary["resumed"] == 1
    assert summary["job_ids"] == [first.id]
    assert len(summary["skipped"]) == 2
    with manager._lock:
        assert manager._jobs[first.id].status == "queued"
        assert manager._jobs[first.id].message == "En cola."
        assert manager._jobs[duplicate.id].status == "interrupted"
        assert manager._jobs[empty.id].status == "interrupted"


def test_job_manager_resume_skips_duplicate_of_active_job() -> None:
    manager = jobs.JobManager(persist=False)
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    command = [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    active = manager.submit("download", command)
    interrupted = manager.submit("download", ["otro", "comando"])
    with manager._lock:
        manager._jobs[interrupted.id].status = "interrupted"
        manager._jobs[interrupted.id].command = list(command)
        manager._jobs[active.id].status = "queued"

    summary = manager.resume_interrupted()

    assert summary["resumed"] == 0
    assert summary["skipped"][0]["duplicate_id"] == active.id


def test_clean_endpoint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(web, "DOWNLOADS_DIR", tmp_path)
    cache = tmp_path / ".vd-cache" / "hash"
    cache.mkdir(parents=True)
    old = time.time() - 10 * 24 * 60 * 60
    segment = cache / "000000.ts"
    segment.write_bytes(b"x" * 24)
    os.utime(segment, (old, old))
    final = tmp_path / "video.mp4"
    final.write_bytes(b"final")
    os.utime(final, (old, old))
    rest = tmp_path / "video.mp4.part"
    rest.write_bytes(b"parcial")
    os.utime(rest, (old, old))

    client, _ = make_client()

    preview = client.post(
        "/api/clean", json={"older_than": "7d", "dry_run": True}, headers=headers()
    )
    assert preview.status_code == 200
    assert preview.json()["dry_run"] is True
    assert preview.json()["deleted"] == 0
    assert len(preview.json()["candidates"]) == 2
    assert cache.exists() and rest.exists() and final.exists()

    real = client.post("/api/clean", json={"older_than": "7d"}, headers=headers())
    assert real.status_code == 200
    assert real.json()["deleted"] == 2
    assert not cache.exists()
    assert not rest.exists()
    assert final.read_bytes() == b"final"


def test_clean_endpoint_cache_only(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(web, "DOWNLOADS_DIR", tmp_path)
    cache = tmp_path / ".vd-cache" / "hash"
    cache.mkdir(parents=True)
    old = time.time() - 10 * 24 * 60 * 60
    os.utime(cache, (old, old))
    rest = tmp_path / "video.mp4.part"
    rest.write_bytes(b"parcial")
    os.utime(rest, (old, old))

    client, _ = make_client()
    response = client.post(
        "/api/clean",
        json={"older_than": "7d", "cache_only": True},
        headers=headers(),
    )

    assert response.status_code == 200
    assert response.json()["deleted"] == 1
    assert not cache.exists()
    assert rest.exists()


def test_clean_endpoint_rejects_active_jobs() -> None:
    manager = FakeManager()
    manager.jobs["running"] = {"id": "running", "kind": "download", "status": "running"}
    client, _ = make_client(manager)

    response = client.post("/api/clean", json={"older_than": "7d"}, headers=headers())

    assert response.status_code == 409
    assert "trabajos activos" in response.json()["detail"]


def test_clean_endpoint_rejects_bad_age() -> None:
    client, _ = make_client()

    response = client.post("/api/clean", json={"older_than": "semana"}, headers=headers())

    assert response.status_code == 400
    assert "número" in response.json()["detail"]


def test_resume_and_clean_ui_controls_are_available() -> None:
    client, _ = make_client()

    page = client.get(f"/?token={TOKEN}").text
    for element in (
        'id="jobs-resume"',
        'id="clean-age"',
        'id="clean-preview"',
        'id="clean-run"',
        'id="clean-status"',
    ):
        assert element in page

    script = ui_script(client)
    for token in ("resumeInterruptedJobs", "/api/jobs/resume", "cleanCache", "/api/clean"):
        assert token in script
