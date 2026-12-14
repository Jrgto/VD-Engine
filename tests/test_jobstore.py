"""Tests de la cola persistente en SQLite."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from vd import jobs, jobstore


def make_job(**overrides):
    job = {
        "id": "job-1",
        "kind": "download",
        "command": [sys.executable, "-m", "vd", "download", "https://example.com/v"],
        "status": "queued",
        "progress": None,
        "message": "",
        "log": ["linea 1", "linea 2"],
        "created_at": 100.0,
        "started_at": None,
        "finished_at": None,
        "returncode": None,
        "scheduled_at": None,
        "result_path": None,
    }
    job.update(overrides)
    return job


class RecordingExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def submit(self, function, *args) -> None:
        self.calls.append((function, *args))

    def shutdown(self, **_kwargs) -> None:
        return None


def test_save_load_update_and_delete(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    assert jobstore.save_job(make_job(), db_path=db) is True

    jobs = jobstore.load_jobs(db_path=db)
    assert len(jobs) == 1
    assert jobs[0]["command"][:3] == ["-m", "vd", "download"]
    assert sys.executable not in jobs[0]["command"]
    assert jobs[0]["log"] == ["linea 1", "linea 2"]

    assert jobstore.save_job(make_job(status="done", progress=100.0, returncode=0), db_path=db)
    updated = jobstore.load_jobs(db_path=db)[0]
    assert updated["status"] == "done"
    assert updated["progress"] == 100.0
    assert jobstore.delete_job("job-1", db_path=db) is True
    assert jobstore.delete_job("job-1", db_path=db) is False
    assert jobstore.clear_jobs(db_path=db) == 0


def test_result_path_roundtrip_and_legacy_migration(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    output = tmp_path / "video.mp4"
    jobstore.save_job(make_job(status="done", result_path=str(output)), db_path=db)
    assert jobstore.load_jobs(db_path=db)[0]["result_path"] == str(output)

    legacy = tmp_path / "legacy.db"
    connection = sqlite3.connect(legacy)
    connection.execute(
        """
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            command TEXT NOT NULL,
            status TEXT NOT NULL,
            progress REAL,
            message TEXT NOT NULL DEFAULT '',
            log TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL,
            returncode INTEGER,
            scheduled_at REAL
        )
        """
    )
    connection.execute(
        "INSERT INTO jobs (id, kind, command, status, created_at) VALUES (?, ?, ?, ?, ?)",
        ("antiguo", "download", "[]", "done", 1.0),
    )
    connection.commit()
    connection.close()

    loaded = jobstore.load_jobs(db_path=legacy)
    assert loaded[0]["id"] == "antiguo"
    assert loaded[0]["result_path"] is None
    with sqlite3.connect(legacy) as check:
        columns = {row[1] for row in check.execute("PRAGMA table_info(jobs)")}
    assert "result_path" in columns


def test_clear_and_prune_terminal_jobs(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    for index in range(5):
        jobstore.save_job(
            make_job(id=f"done-{index}", status="done", created_at=float(index)),
            db_path=db,
        )
    jobstore.save_job(make_job(id="queued", status="queued", created_at=10.0), db_path=db)
    jobstore.save_job(
        make_job(id="scheduled", status="scheduled", created_at=11.0),
        db_path=db,
    )

    assert jobstore.prune_terminal_jobs(keep=2, db_path=db) == 3
    jobs = jobstore.load_jobs(db_path=db)
    assert len([job for job in jobs if job["id"].startswith("done-")]) == 2
    assert {"queued", "scheduled"} <= {job["id"] for job in jobs}

    assert jobstore.clear_terminal_jobs(db_path=db) == 2
    remaining = jobstore.load_jobs(db_path=db)
    assert {job["id"] for job in remaining} == {"queued", "scheduled"}


def test_manager_deletes_and_clears_finished(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    manager = jobs.JobManager(persist=True, db_path=db)
    manager._executor = RecordingExecutor()  # type: ignore[assignment]
    try:
        done = manager.submit(
            "download", [sys.executable, "-m", "vd", "download", "https://example.com/a"]
        )
        live = manager.submit(
            "download", [sys.executable, "-m", "vd", "download", "https://example.com/b"]
        )
        with manager._lock:
            manager._jobs[done.id].status = "done"
        manager._save(manager._jobs[done.id])

        assert manager.delete(done.id) is True
        assert manager.delete(done.id) is False
        assert manager.delete(live.id) is False
        assert manager.delete("nope") is False
        assert [job["id"] for job in jobstore.load_jobs(db_path=db)] == [live.id]

        with manager._lock:
            manager._jobs[live.id].status = "error"
        manager._save(manager._jobs[live.id])

        assert manager.clear_finished() == 1
        assert jobstore.load_jobs(db_path=db) == []
    finally:
        manager.shutdown()


def test_load_keeps_pending_and_recent_terminal(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    for index in range(25):
        jobstore.save_job(
            make_job(
                id=f"done-{index}",
                status="done",
                created_at=float(index),
            ),
            db_path=db,
        )
    jobstore.save_job(make_job(id="queued", status="queued", created_at=50.0), db_path=db)
    jobstore.save_job(make_job(id="running", status="running", created_at=51.0), db_path=db)
    jobstore.save_job(
        make_job(
            id="scheduled",
            status="scheduled",
            created_at=52.0,
            scheduled_at=time.time() + 3600,
        ),
        db_path=db,
    )

    jobs = jobstore.load_jobs(limit=5, db_path=db)

    ids = {job["id"] for job in jobs}
    assert {"queued", "running", "scheduled"} <= ids
    assert len([job for job in jobs if job["id"].startswith("done-")]) == 5


def test_helpers_never_raise_with_bad_database(tmp_path: Path) -> None:
    bad = tmp_path / "no-es-una-base.db"
    bad.write_text("no soy sqlite", encoding="utf-8")

    assert jobstore.save_job(make_job(), db_path=bad) is False
    assert jobstore.load_jobs(db_path=bad) == []
    assert jobstore.delete_job("job-1", db_path=bad) is False
    assert jobstore.clear_jobs(db_path=bad) == 0
    assert jobstore.clear_terminal_jobs(db_path=bad) == 0
    assert jobstore.prune_terminal_jobs(db_path=bad) == 0
    assert jobstore.save_job(make_job(id=""), db_path=bad) is False


def test_manager_marks_running_interrupted_and_keeps_scheduled(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    jobstore.save_job(
        make_job(id="running", status="running", started_at=time.time() - 10),
        db_path=db,
    )
    future = time.time() + 3600
    jobstore.save_job(
        make_job(id="scheduled", status="scheduled", scheduled_at=future),
        db_path=db,
    )

    manager = jobs.JobManager(persist=True, db_path=db)
    try:
        interrupted = manager.get("running")
        assert interrupted is not None
        assert interrupted["status"] == "interrupted"
        assert interrupted["retryable"] is True
        scheduled = manager.get("scheduled")
        assert scheduled is not None
        assert scheduled["status"] == "scheduled"
        assert scheduled["scheduled_at"] == future
    finally:
        manager.shutdown()


def test_manager_schedules_and_cancels_jobs(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    manager = jobs.JobManager(persist=True, db_path=db)
    command = [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    try:
        job = manager.submit("download", command, scheduled_at=time.time() + 3600)
        assert job.status == "scheduled"
        snapshot = manager.get(job.id)
        assert snapshot is not None and snapshot["status"] == "scheduled"

        stored = jobstore.load_jobs(db_path=db)
        assert [row["id"] for row in stored] == [job.id]
        assert stored[0]["status"] == "scheduled"

        with pytest.raises(jobs.DuplicateJobError):
            manager.submit("download", list(command), scheduled_at=time.time() + 7200)

        assert manager.cancel(job.id) is True
        cancelled = manager.get(job.id)
        assert cancelled is not None and cancelled["status"] == "cancelled"
        assert manager.cancel(job.id) is False
    finally:
        manager.shutdown()


def test_helpers_handle_bad_values() -> None:
    assert jobstore._command_json(123) == '["123"]'
    assert jobstore._log_json(123) == "[]"
    assert jobstore._log_json(None) == "[]"
    assert jobstore._log_json(["linea"]) == '["linea"]'


def test_load_ignores_corrupt_json(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    jobstore.save_job(make_job(), db_path=db)
    with jobstore._session(db) as connection:
        connection.execute("UPDATE jobs SET command = 'no-json', log = 'no-json'")

    rows = jobstore.load_jobs(db_path=db)

    assert rows[0]["command"] == []
    assert rows[0]["log"] == []


def test_load_migrates_legacy_python_command(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    jobstore.save_job(make_job(id="legacy"), db_path=db)
    legacy = [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    with jobstore._session(db) as connection:
        connection.execute(
            "UPDATE jobs SET command = ? WHERE id = ?",
            (json.dumps(legacy), "legacy"),
        )

    rows = jobstore.load_jobs(db_path=db)

    assert rows[0]["command"] == ["-m", "vd", "download", "https://example.com/v"]
    with jobstore._session(db) as connection:
        stored = connection.execute("SELECT command FROM jobs WHERE id = 'legacy'").fetchone()
    assert json.loads(stored["command"]) == ["-m", "vd", "download", "https://example.com/v"]


def test_run_reconstructs_python_executable(monkeypatch) -> None:
    calls: list[list[str]] = []

    class Process:
        stdout = None

        def wait(self) -> int:
            return 0

    def fake_popen(command, **_kwargs):
        calls.append(list(command))
        return Process()

    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="job", kind="download", command=["-m", "vd", "download", "url"])
    monkeypatch.setattr(jobs.subprocess, "Popen", fake_popen)
    try:
        manager._run(job)
    finally:
        manager.shutdown()

    assert calls == [[sys.executable, "-m", "vd", "download", "url"]]
    assert job.status == "done"


def test_promote_scheduled_moves_to_the_single_executor() -> None:
    manager = jobs.JobManager(persist=False)
    executor = RecordingExecutor()
    manager._executor = executor  # type: ignore[assignment]
    try:
        job = manager.submit(
            "download",
            [sys.executable, "-m", "vd", "download", "https://example.com/v"],
            scheduled_at=time.time() + 60,
        )
        with manager._lock:
            manager._jobs[job.id].scheduled_at = time.time() - 1

        due = manager._promote_scheduled()

        assert [item.id for item in due] == [job.id]
        assert manager.get(job.id)["status"] == "queued"  # type: ignore[index]
        assert len(executor.calls) == 1
        assert executor.calls[0][1] is job
    finally:
        manager.shutdown()


def test_restore_requeues_due_and_queued_jobs(tmp_path: Path) -> None:
    db = tmp_path / "cola.db"
    jobstore.save_job(make_job(id="queued", status="queued"), db_path=db)
    jobstore.save_job(
        make_job(id="due", status="scheduled", scheduled_at=time.time() - 1),
        db_path=db,
    )
    manager = jobs.JobManager(persist=False, db_path=db)
    executor = RecordingExecutor()
    manager._executor = executor  # type: ignore[assignment]
    try:
        manager._restore()

        assert manager.get("queued")["status"] == "queued"  # type: ignore[index]
        assert manager.get("due")["status"] == "queued"  # type: ignore[index]
        assert len(executor.calls) == 2
    finally:
        manager.shutdown()


def test_run_rejects_empty_arguments() -> None:
    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="vacio", kind="download", command=[])
    try:
        manager._run(job)
    finally:
        manager.shutdown()

    assert job.status == "error"
    assert "no tiene argumentos" in job.message


def test_run_reports_start_failure(monkeypatch) -> None:
    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="roto", kind="download", command=["no-existe"])

    def failing(*_args, **_kwargs):
        raise OSError("no se pudo lanzar")

    monkeypatch.setattr(jobs.subprocess, "Popen", failing)
    try:
        manager._run(job)
        assert job.status == "error"
        assert "No se pudo iniciar el proceso" in job.message
    finally:
        manager.shutdown()


def test_finish_sets_messages() -> None:
    manager = jobs.JobManager(persist=False)
    try:
        done = jobs.Job(id="done", kind="download", command=[])
        done.transition(jobs.JobState.RUNNING)
        manager._finish(done, 0, None)
        assert done.message == "Completado."

        error = jobs.Job(id="error", kind="download", command=[])
        error.transition(jobs.JobState.RUNNING)
        manager._finish(error, 1, "fallo externo")
        assert error.message == "fallo externo"

        code = jobs.Job(id="code", kind="download", command=[])
        code.transition(jobs.JobState.RUNNING)
        manager._finish(code, 2, None)
        assert "código 2" in code.message
    finally:
        manager.shutdown()


def test_stream_handles_trailing_buffer() -> None:
    manager = jobs.JobManager(persist=False)
    job = jobs.Job(id="stream", kind="download", command=[])
    try:
        manager._stream(io.BytesIO(b"sin salto"), job)
        assert list(job.log) == ["sin salto"]
    finally:
        manager.shutdown()
