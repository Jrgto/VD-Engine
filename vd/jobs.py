"""Cola de trabajos en segundo plano para la interfaz web.

Cada descarga o conversión se ejecuta como un subproceso de ``python -m vd``.
Este módulo gestiona el estado de esos procesos, la cola persistente, la
programación de trabajos y la cancelación. No depende de FastAPI: la web solo
lo usa como capa de servicio.
"""

from __future__ import annotations

import contextlib
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from .config import Settings
from .infrastructure.progress_parser import ProgressParser
from .models import (
    PENDING_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    JobRecord,
    JobState,
)
from .ports.repositories import JobRepository
from .util import (
    CREATE_NO_WINDOW,
    job_key,
    strip_python_executable,
    subprocess_env,
    terminate_tree,
)

__all__ = [
    "DuplicateJobError",
    "InvalidJobTransition",
    "Job",
    "JobManager",
    "JobState",
]


@dataclass
class Job:
    """Estado compartido de un trabajo en segundo plano."""

    id: str
    kind: str
    command: list[str]
    status: JobState = JobState.QUEUED
    progress: float | None = None
    message: str = ""
    log: deque[str] = field(default_factory=lambda: deque(maxlen=400))
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    returncode: int | None = None
    scheduled_at: float | None = None
    cancel_requested: bool = False
    result_path: str | None = None
    process: subprocess.Popen[bytes] | None = None

    def transition(self, target: JobState | str) -> JobState:
        """Cambia de estado validando la máquina de estados del trabajo."""
        current = JobState(self.status)
        destination = JobState(target)
        if destination is current:
            return current
        allowed = JOB_STATE_TRANSITIONS.get(current, frozenset())
        if destination not in allowed:
            raise InvalidJobTransition(current, destination)
        self.status = destination
        return destination

    def snapshot(
        self,
        *,
        queue_position: int | None = None,
        estimated_wait: float | None = None,
    ) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": _coerce_state(self.status).value,
            "progress": self.progress,
            "message": self.message,
            "log": list(self.log),
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "returncode": self.returncode,
            "scheduled_at": self.scheduled_at,
            "result_path": self.result_path,
            "output_dir": (str(Path(self.result_path).parent) if self.result_path else None),
            "queue_position": queue_position,
            "estimated_wait": estimated_wait,
            "retryable": self.status
            in {
                JobState.ERROR,
                JobState.CANCELLED,
                JobState.INTERRUPTED,
            },
        }


class InvalidJobTransition(RuntimeError):
    """El trabajo intentó pasar a un estado que la máquina no permite."""

    def __init__(self, current: JobState, target: JobState) -> None:
        super().__init__(f"Transición de estado no permitida: {current.value} -> {target.value}")
        self.current = current
        self.target = target


JOB_STATE_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset(
        {
            JobState.SCHEDULED,
            JobState.RUNNING,
            JobState.ERROR,
            JobState.CANCELLED,
        }
    ),
    JobState.SCHEDULED: frozenset({JobState.QUEUED, JobState.CANCELLED}),
    JobState.RUNNING: frozenset(
        {
            JobState.DONE,
            JobState.ERROR,
            JobState.CANCELLED,
            JobState.INTERRUPTED,
        }
    ),
    JobState.INTERRUPTED: frozenset({JobState.QUEUED}),
    JobState.ERROR: frozenset({JobState.QUEUED}),
    JobState.CANCELLED: frozenset({JobState.QUEUED}),
    JobState.DONE: frozenset(),
}


def _coerce_state(value: str | JobState) -> JobState:
    """Convierte estados persistidos, tolerando filas antiguas o corruptas."""
    try:
        return JobState(value)
    except ValueError:
        return JobState.QUEUED


class DuplicateJobError(RuntimeError):
    """Ya hay un trabajo equivalente en cola o en ejecución."""

    def __init__(self, job: Job) -> None:
        super().__init__("Ese mismo proceso ya está en cola o en curso.")
        self.job_id = job.id


# Espera orientativa cuando aún no hay trabajos terminados del mismo tipo.
_DEFAULT_DURATIONS = {"download": 120.0, "convert": 30.0}
_ESTIMATE_SAMPLES = 10


class JobManager:
    """Ejecuta un trabajo cada vez y mantiene la cola persistente."""

    def __init__(
        self,
        *,
        max_jobs: int = 20,
        persist: bool = True,
        db_path: Path | str | None = None,
        repository: JobRepository | None = None,
        settings: Settings | None = None,
        progress_parser: ProgressParser | None = None,
    ) -> None:
        if repository is None and (persist or db_path is not None):
            from .infrastructure.sqlite.job_repository import SQLiteJobRepository

            repository = SQLiteJobRepository(db_path, settings=settings)
        self.repository = repository
        self.progress_parser = progress_parser or ProgressParser()
        self._jobs: dict[str, Job] = {}
        self._order: deque[str] = deque()
        self._durations: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._max_jobs = max_jobs
        self._persist = persist
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vd-job")
        self._stop = threading.Event()
        self._scheduler: threading.Thread | None = None
        if persist:
            self._restore()
            self._scheduler = threading.Thread(
                target=self._scheduler_loop, name="vd-scheduler", daemon=True
            )
            self._scheduler.start()

    def _find_duplicate_locked(self, kind: str, command: list[str]) -> Job | None:
        key = job_key(command)
        for job_id in reversed(self._order):
            job = self._jobs.get(job_id)
            if (
                job is not None
                and job.kind == kind
                and job.status in PENDING_JOB_STATUSES
                and job_key(job.command) == key
            ):
                return job
        return None

    def find_duplicate(self, kind: str, command: list[str]) -> Job | None:
        """Devuelve el trabajo activo equivalente, si existe."""
        with self._lock:
            return self._find_duplicate_locked(kind, command)

    def _average_duration_locked(self, kind: str) -> float:
        samples = self._durations.get(kind)
        if samples:
            return sum(samples) / len(samples)
        return _DEFAULT_DURATIONS.get(kind, 60.0)

    def _queue_estimates_locked(self) -> dict[str, tuple[int | None, float | None]]:
        """Posición y espera estimada de cada trabajo activo, en segundos."""
        now = time.time()
        running: list[Job] = []
        queued: list[Job] = []
        for job_id in self._order:
            job = self._jobs.get(job_id)
            if job is None:
                continue
            if job.status == "running":
                running.append(job)
            elif job.status == "queued":
                queued.append(job)

        estimates: dict[str, tuple[int | None, float | None]] = {}
        running_left = 0.0
        for job in running:
            elapsed = now - (job.started_at or now)
            remaining = max(0.0, self._average_duration_locked(job.kind) - elapsed)
            running_left += remaining
            estimates[job.id] = (None, round(remaining, 1))

        cursor = running_left
        for position, job in enumerate(queued, start=1):
            estimates[job.id] = (position, round(cursor, 1))
            cursor += self._average_duration_locked(job.kind)
        return estimates

    def submit(
        self,
        kind: str,
        command: list[str],
        *,
        scheduled_at: float | None = None,
    ) -> Job:
        moment = float(scheduled_at) if scheduled_at is not None else None
        future = moment is not None and moment > time.time()
        # Los comandos históricos incluían el intérprete; solo se guardan los
        # argumentos y el ejecutable actual se antepone al lanzar el proceso.
        arguments = strip_python_executable(command)
        with self._lock:
            duplicate = self._find_duplicate_locked(kind, arguments)
            if duplicate is not None:
                raise DuplicateJobError(duplicate)
            job = Job(
                id=secrets.token_hex(6),
                kind=kind,
                command=arguments,
                scheduled_at=moment if future else None,
            )
            if future:
                job.transition(JobState.SCHEDULED)
                job.message = "Programado."
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._prune_locked()
            run_now = job.status == JobState.QUEUED
        self._save(job)
        if run_now:
            self._executor.submit(self._run, job)
        return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            position, wait = self._queue_estimates_locked().get(job.id, (None, None))
            return job.snapshot(queue_position=position, estimated_wait=wait)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            estimates = self._queue_estimates_locked()
            return [
                self._jobs[job_id].snapshot(
                    queue_position=estimates.get(job_id, (None, None))[0],
                    estimated_wait=estimates.get(job_id, (None, None))[1],
                )
                for job_id in reversed(self._order)
                if job_id in self._jobs
            ]

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in {
                JobState.DONE,
                JobState.ERROR,
                JobState.CANCELLED,
                JobState.INTERRUPTED,
            }:
                return False
            job.cancel_requested = True
            process = job.process
            if job.status in {JobState.QUEUED, JobState.SCHEDULED}:
                job.transition(JobState.CANCELLED)
                job.finished_at = time.time()
                job.message = "Cancelado."
                job.scheduled_at = None
        self._save(job)
        if process is not None:
            terminate_tree(process)
        return True

    def retry(self, job_id: str) -> Job | None:
        """Vuelve a lanzar un trabajo fallido, cancelado o interrumpido."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in {
                JobState.ERROR,
                JobState.CANCELLED,
                JobState.INTERRUPTED,
            }:
                return None
            kind = job.kind
            command = list(job.command)
        return self.submit(kind, command)

    def resume_interrupted(self) -> dict[str, Any]:
        """Reanuda en bloque los trabajos interrumpidos, conservando su id.

        Los trabajos ya interrumpidos se vuelven a poner en cola y se envían al
        ejecutor. Si otro trabajo activo ya hace lo mismo, se omite para no
        duplicarlo. La caché HLS permite continuar sin empezar de cero.
        """
        pending: list[Job] = []
        skipped: list[dict[str, str]] = []
        with self._lock:
            for job_id in self._order:
                job = self._jobs.get(job_id)
                if job is None or job.status != JobState.INTERRUPTED:
                    continue
                if not job.command:
                    skipped.append(
                        {"id": job_id, "reason": "El trabajo no tiene un comando guardado."}
                    )
                    continue
                duplicate = self._find_duplicate_locked(job.kind, job.command)
                if duplicate is not None:
                    skipped.append(
                        {
                            "id": job_id,
                            "reason": "Ya hay un trabajo idéntico en cola o en curso.",
                            "duplicate_id": duplicate.id,
                        }
                    )
                    continue
                job.transition(JobState.QUEUED)
                job.progress = None
                job.message = "En cola."
                job.started_at = None
                job.finished_at = None
                job.returncode = None
                job.scheduled_at = None
                job.cancel_requested = False
                job.log.append("Reanudando trabajo interrumpido.")
                pending.append(job)

        for job in pending:
            self._save(job)
        for job in pending:
            self._executor.submit(self._run, job)

        return {
            "resumed": len(pending),
            "job_ids": [job.id for job in pending],
            "skipped": skipped,
        }

    def delete(self, job_id: str) -> bool:
        """Borra un trabajo terminado de la memoria y de la cola persistente."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in TERMINAL_JOB_STATUSES:
                return False
            self._jobs.pop(job_id, None)
            with contextlib.suppress(ValueError):
                self._order.remove(job_id)
        repository = self.repository
        if self._persist and repository is not None:
            repository.delete(job_id)
        return True

    def clear_finished(self) -> int:
        """Borra de la cola los trabajos terminados y devuelve cuántos había."""
        with self._lock:
            finished: list[str] = []
            for job_id in self._order:
                job = self._jobs.get(job_id)
                if job is not None and job.status in TERMINAL_JOB_STATUSES:
                    finished.append(job_id)
            for job_id in finished:
                self._jobs.pop(job_id, None)
                with contextlib.suppress(ValueError):
                    self._order.remove(job_id)
        repository = self.repository
        if self._persist and repository is not None:
            repository.clear_terminal()
        return len(finished)

    def shutdown(self) -> None:
        self._stop.set()
        if self._scheduler is not None:
            self._scheduler.join(timeout=2)
        with self._lock:
            jobs = list(self._jobs.values())
            processes = [job.process for job in jobs if job.process is not None]
        for job in jobs:
            if job.status in PENDING_JOB_STATUSES:
                self._save(job)
        for process in processes:
            terminate_tree(process)
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _prune_locked(self) -> None:
        while len(self._order) > self._max_jobs:
            oldest = self._order[0]
            job = self._jobs.get(oldest)
            if job is not None and job.status in PENDING_JOB_STATUSES:
                break
            self._order.popleft()
            self._jobs.pop(oldest, None)

    def _save(self, job: Job) -> None:
        if not self._persist:
            return
        repository = self.repository
        if repository is None:
            return
        with self._lock:
            record = JobRecord(
                id=job.id,
                kind=job.kind,
                command=tuple(job.command),
                status=_coerce_state(job.status).value,
                progress=job.progress,
                message=job.message,
                log=tuple(job.log),
                created_at=job.created_at,
                started_at=job.started_at,
                finished_at=job.finished_at,
                returncode=job.returncode,
                scheduled_at=job.scheduled_at,
                result_path=job.result_path,
            )
        repository.save(record)

    def _restore(self) -> None:
        repository = self.repository
        if repository is None:
            return
        rows = repository.load(limit=self._max_jobs)
        if not rows:
            return
        now = time.time()
        with self._lock:
            for row in rows:
                status = _coerce_state(row.status or JobState.QUEUED)
                job = Job(
                    id=row.id or secrets.token_hex(6),
                    kind=row.kind or "download",
                    command=list(row.command),
                    status=status,
                    progress=row.progress,
                    message=row.message,
                    created_at=row.created_at or now,
                    started_at=row.started_at,
                    finished_at=row.finished_at,
                    returncode=row.returncode,
                    scheduled_at=row.scheduled_at,
                    result_path=row.result_path,
                )
                job.log.extend(row.log)
                if status == JobState.RUNNING:
                    job.transition(JobState.INTERRUPTED)
                    job.finished_at = job.finished_at or now
                    job.message = "Interrumpido al reiniciar la web."
                elif status == JobState.SCHEDULED and (
                    job.scheduled_at is None or float(job.scheduled_at) <= now
                ):
                    job.transition(JobState.QUEUED)
                    job.scheduled_at = None
                    job.message = "En cola."
                elif status == JobState.SCHEDULED:
                    job.message = "Programado."
                self._jobs[job.id] = job
                self._order.append(job.id)
            self._prune_locked()
            restored = list(self._jobs.values())
            queued = [job for job in restored if job.status == JobState.QUEUED]
        for job in restored:
            self._save(job)
        repository.prune_terminal(keep=max(1, self._max_jobs))
        for job in queued:
            self._executor.submit(self._run, job)

    def _promote_scheduled(self) -> list[Job]:
        now = time.time()
        due: list[Job] = []
        with self._lock:
            for job_id in self._order:
                job = self._jobs.get(job_id)
                if (
                    job is not None
                    and job.status == JobState.SCHEDULED
                    and job.scheduled_at is not None
                    and job.scheduled_at <= now
                ):
                    job.transition(JobState.QUEUED)
                    job.scheduled_at = None
                    job.message = "En cola."
                    due.append(job)
        for job in due:
            self._save(job)
            self._executor.submit(self._run, job)
        return due

    def _scheduler_loop(self) -> None:
        while not self._stop.wait(1.0):
            self._promote_scheduled()

    def _run(self, job: Job) -> None:
        with self._lock:
            cancelled = job.cancel_requested
        if cancelled:
            self._finish(job, 0, None)
            return
        if not job.command:
            self._finish(job, 1, "El trabajo no tiene argumentos para ejecutarse.")
            return
        with self._lock:
            job.transition(JobState.RUNNING)
            job.started_at = time.time()
            job.message = "Iniciando..."
            job.scheduled_at = None
        self._save(job)
        creationflags = CREATE_NO_WINDOW
        # El ejecutable no se persiste: se reconstruye con el Python en uso.
        process_command = [sys.executable, *strip_python_executable(job.command)]
        try:
            process = subprocess.Popen(  # nosec B603 - argumentos de confianza, sin shell
                process_command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                creationflags=creationflags,
                start_new_session=sys.platform != "win32",
                env=subprocess_env(),
            )
        except OSError as exc:
            self._finish(job, 1, f"No se pudo iniciar el proceso: {exc}")
            return

        with self._lock:
            job.process = process
            cancel_requested = job.cancel_requested
        if cancel_requested and process.poll() is None:
            process.terminate()
        if process.stdout is not None:
            self._stream(process.stdout, job)
        code = process.wait()
        self._finish(job, code, None)

    def _stream(self, stream: IO[bytes], job: Job) -> None:
        buffer = b""
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            buffer += chunk
            while True:
                positions = [
                    position
                    for position in (buffer.find(b"\n"), buffer.find(b"\r"))
                    if position >= 0
                ]
                if not positions:
                    break
                index = min(positions)
                raw = buffer[:index]
                buffer = buffer[index + 1 :]
                self._handle_line(job, raw.decode("utf-8", "replace").strip())
        if buffer:
            self._handle_line(job, buffer.decode("utf-8", "replace").strip())

    def _handle_line(self, job: Job, line: str) -> None:
        if not line:
            return
        with self._lock:
            job.log.append(line)
        progress = self.progress_parser.parse_line(line)
        if progress is not None:
            self._update(job, progress=progress)
        if line.startswith(("[download] Destination:", "Archivo guardado:")):
            path = line.split(":", 1)[1].strip()
            if path:
                changes: dict[str, Any] = {"message": path}
                if line.startswith("Archivo guardado:"):
                    changes["result_path"] = str(Path(path).expanduser())
                self._update(job, **changes)

    def _update(self, job: Job, **changes: Any) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(job, key, value)

    def _finish(self, job: Job, code: int, error: str | None) -> None:
        with self._lock:
            job.returncode = code
            job.finished_at = time.time()
            job.process = None
            job.scheduled_at = None
            if job.started_at is not None and not job.cancel_requested:
                self._durations.setdefault(job.kind, deque(maxlen=_ESTIMATE_SAMPLES)).append(
                    max(0.0, job.finished_at - job.started_at)
                )
            if job.cancel_requested:
                job.transition(JobState.CANCELLED)
                job.message = "Cancelado."
            elif code == 0:
                job.transition(JobState.DONE)
                job.progress = 100.0
                if not job.message:
                    job.message = "Completado."
            else:
                job.transition(JobState.ERROR)
                if error:
                    job.message = error
                elif job.log:
                    job.message = job.log[-1]
                else:
                    job.message = f"El proceso terminó con código {code}."
        self._save(job)
        repository = self.repository
        if self._persist and repository is not None:
            repository.prune_terminal(keep=max(1, self._max_jobs))
