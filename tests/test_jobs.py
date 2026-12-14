"""Pruebas de integración de la máquina de estados y el ciclo de trabajos."""

from __future__ import annotations

import io
import sys
import threading
import time

import pytest

from vd import jobs
from vd.models import JobState


class NoopExecutor:
    """Ejecutor que no lanza procesos para controlar las transiciones."""

    def submit(self, *_args, **_kwargs) -> None:
        return None

    def shutdown(self, **_kwargs) -> None:
        return None


class FixedParser:
    """Parser de progreso controlado por la prueba."""

    def __init__(self, value: float | None) -> None:
        self.value = value

    def parse_line(self, _line: str) -> float | None:
        return self.value


def wait_for_status(
    manager: jobs.JobManager,
    job_id: str,
    expected: set[JobState],
    timeout: float = 15.0,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        if job is not None and job["status"] in {state.value for state in expected}:
            return job
        time.sleep(0.02)
    raise AssertionError(f"El trabajo {job_id} no llegó a {expected}: {manager.get(job_id)}")


def wait_for_process(manager: jobs.JobManager, job_id: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with manager._lock:
            job = manager._jobs.get(job_id)
            if job is not None and job.process is not None:
                return
        time.sleep(0.02)
    raise AssertionError("El proceso no llegó a iniciarse.")


def test_state_machine_rejects_done_to_running() -> None:
    job = jobs.Job(id="estado", kind="download", command=["-m", "vd"])

    assert job.status == JobState.QUEUED
    job.transition(JobState.RUNNING)
    job.transition(JobState.DONE)

    with pytest.raises(jobs.InvalidJobTransition, match="done -> running"):
        job.transition(JobState.RUNNING)


def test_state_machine_rejects_unknown_transition() -> None:
    job = jobs.Job(id="estado", kind="download", command=["-m", "vd"])

    with pytest.raises(jobs.InvalidJobTransition):
        job.transition(JobState.DONE)


def test_manager_cancel_running_job_reaches_cancelled() -> None:
    manager = jobs.JobManager(persist=False)
    try:
        job = manager.submit(
            "download",
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        wait_for_process(manager, job.id)

        assert manager.cancel(job.id) is True
        result = wait_for_status(manager, job.id, {JobState.CANCELLED})

        assert result["status"] == "cancelled"
        assert result["message"] == "Cancelado."
        assert manager.cancel(job.id) is False
    finally:
        manager.shutdown()


def test_manager_cancel_queued_job_transitions_to_cancelled() -> None:
    manager = jobs.JobManager(persist=False)
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    try:
        job = manager.submit(
            "download",
            [sys.executable, "-m", "vd", "download", "https://example.com/v"],
        )

        assert manager.cancel(job.id) is True
        assert job.status == JobState.CANCELLED
    finally:
        manager.shutdown()


class BlockingProcess:
    """Proceso falso que se queda en ejecución hasta que la prueba lo libera."""

    pid = 4321

    def __init__(self) -> None:
        self.stdout = io.BytesIO(b"")
        self.started = threading.Event()
        self.release = threading.Event()

    def poll(self) -> int | None:
        return None if not self.release.is_set() else 0

    def wait(self) -> int:
        self.started.set()
        self.release.wait(timeout=5)
        return 0

    def terminate(self) -> None:
        self.release.set()


def test_retry_error_job_passes_through_queued_and_running(monkeypatch) -> None:
    manager = jobs.JobManager(persist=False)
    manager._executor = NoopExecutor()  # type: ignore[assignment]
    process = BlockingProcess()
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda *_args, **_kwargs: process)
    thread: threading.Thread | None = None
    try:
        original = manager.submit(
            "convert",
            [sys.executable, "-m", "vd", "convert", "video.mp4"],
        )
        with manager._lock:
            original.transition(JobState.RUNNING)
            original.transition(JobState.ERROR)

        retried = manager.retry(original.id)

        assert retried is not None and retried.id != original.id
        assert retried.status == JobState.QUEUED

        thread = threading.Thread(target=manager._run, args=(retried,))
        thread.start()
        assert process.started.wait(timeout=5)
        assert retried.status == JobState.RUNNING

        process.release.set()
        thread.join(timeout=5)
        assert retried.status == JobState.DONE
    finally:
        process.release.set()
        if thread is not None:
            thread.join(timeout=5)
        manager.shutdown()


def test_manager_uses_injected_progress_parser() -> None:
    manager = jobs.JobManager(persist=False, progress_parser=FixedParser(33.0))
    job = jobs.Job(id="progreso", kind="download", command=["-m", "vd"])
    try:
        manager._handle_line(job, "cualquier línea")
        assert job.progress == 33.0
    finally:
        manager.shutdown()


def test_manager_ignores_progress_when_parser_returns_none() -> None:
    manager = jobs.JobManager(persist=False, progress_parser=FixedParser(None))
    job = jobs.Job(id="progreso", kind="download", command=["-m", "vd"])
    try:
        manager._handle_line(job, "sin progreso")
        assert job.progress is None
    finally:
        manager.shutdown()


def test_manager_captures_result_path_from_saved_file_line(tmp_path) -> None:
    manager = jobs.JobManager(persist=False)
    output = tmp_path / "video.mp4"
    job = jobs.Job(id="guardado", kind="download", command=["-m", "vd"])
    try:
        manager._handle_line(job, "[download] Destination: viejo.mp4")
        assert job.result_path is None

        manager._handle_line(job, f"Archivo guardado: {output}")
        snapshot = job.snapshot()
        assert snapshot["result_path"] == str(output)
        assert snapshot["output_dir"] == str(tmp_path)
    finally:
        manager.shutdown()
