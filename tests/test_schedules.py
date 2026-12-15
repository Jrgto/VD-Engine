"""Tests de las programaciones recurrentes."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from vd import schedules
from vd.infrastructure.sqlite import schedule_repository
from vd.jobs import DuplicateJobError

TZ = timezone(timedelta(hours=2))


def ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


class FakeManager:
    """Gestor mínimo que registra los trabajos enviados."""

    def __init__(self) -> None:
        self.submitted: list[SimpleNamespace] = []
        self.jobs: dict[str, dict] = {}
        self.duplicate: SimpleNamespace | None = None
        self.failure: Exception | None = None

    def find_duplicate(self, _kind: str, _command: list[str]) -> SimpleNamespace | None:
        return self.duplicate

    def submit(self, kind: str, command: list[str]) -> SimpleNamespace:
        if self.failure is not None:
            raise self.failure
        job = SimpleNamespace(id=f"job-{len(self.submitted) + 1}", kind=kind, command=list(command))
        self.submitted.append(job)
        self.jobs[job.id] = {"id": job.id, "status": "queued"}
        return job

    def get(self, job_id: str) -> dict | None:
        return self.jobs.get(job_id)


def make_schedule(
    db: Path,
    *,
    now: float = ts(2026, 1, 1, 12, 0),
    recurrence: str = "daily",
    time_of_day: str | None = "03:00",
    interval_minutes: int | None = None,
    weekdays: list[int] | None = None,
    missed_policy: str = "catch_up_once",
    enabled: bool = True,
) -> dict:
    return schedules.create_schedule(
        name="Demo",
        kind="download",
        command=["python", "-m", "vd", "download", "https://example.com/v"],
        settings={"url": "https://example.com/v"},
        recurrence=recurrence,
        interval_minutes=interval_minutes,
        time_of_day=time_of_day,
        weekdays=weekdays,
        missed_policy=missed_policy,
        enabled=enabled,
        now=now,
        tz=TZ,
        db_path=db,
    )


def test_parse_time_of_day_and_weekdays() -> None:
    assert schedules.parse_time_of_day("03:05").strftime("%H:%M") == "03:05"
    assert schedules.normalize_weekdays([4, 0, 4, 6]) == [0, 4, 6]

    for value in ("", "3", "24:00", "12:60", "aa:bb"):
        with pytest.raises(ValueError):
            schedules.parse_time_of_day(value)
    with pytest.raises(ValueError):
        schedules.normalize_weekdays([7])
    with pytest.raises(ValueError):
        schedules.normalize_weekdays(["x"])  # type: ignore[list-item]


def test_normalize_rule_variants() -> None:
    interval = schedules.normalize_rule(recurrence="interval", interval_minutes=90)
    assert interval == {
        "recurrence": "interval",
        "interval_minutes": 90,
        "time_of_day": None,
        "weekdays": [],
    }
    daily = schedules.normalize_rule(recurrence="daily", time_of_day="7:30")
    assert daily["time_of_day"] == "07:30"
    weekly = schedules.normalize_rule(recurrence="weekly", time_of_day="20:00", weekdays=[2, 0, 2])
    assert weekly["weekdays"] == [0, 2]

    with pytest.raises(ValueError, match="frecuencia"):
        schedules.normalize_rule(recurrence="monthly")
    with pytest.raises(ValueError, match="minutos"):
        schedules.normalize_rule(recurrence="interval")
    with pytest.raises(ValueError, match="intervalo"):
        schedules.normalize_rule(recurrence="interval", interval_minutes=0)
    with pytest.raises(ValueError, match="día"):
        schedules.normalize_rule(recurrence="weekly", time_of_day="10:00")


def test_next_occurrence_daily_weekly_and_interval() -> None:
    daily = schedules.normalize_rule(recurrence="daily", time_of_day="03:00")
    assert schedules.next_occurrence(daily, ts(2026, 1, 1, 2, 0), tz=TZ) == ts(2026, 1, 1, 3, 0)
    assert schedules.next_occurrence(daily, ts(2026, 1, 1, 4, 0), tz=TZ) == ts(2026, 1, 2, 3, 0)
    assert schedules.next_occurrence(daily, ts(2026, 1, 1, 3, 0), tz=TZ) == ts(2026, 1, 2, 3, 0)

    weekly = schedules.normalize_rule(recurrence="weekly", time_of_day="20:00", weekdays=[2])
    # 2026-01-01 es jueves; el siguiente miércoles es el día 7.
    assert schedules.next_occurrence(weekly, ts(2026, 1, 1, 12, 0), tz=TZ) == ts(2026, 1, 7, 20, 0)

    interval = schedules.normalize_rule(recurrence="interval", interval_minutes=30)
    assert schedules.next_occurrence(interval, 1000.0, tz=TZ) == 2800.0

    with pytest.raises(ValueError, match="días"):
        schedules.next_occurrence(
            {"recurrence": "weekly", "time_of_day": "10:00", "weekdays": []},
            1000.0,
            tz=TZ,
        )
    with pytest.raises(ValueError, match="intervalo"):
        schedules.next_occurrence({"recurrence": "interval", "interval_minutes": 0}, 1000.0, tz=TZ)


def test_is_missed_and_advance_after_missed() -> None:
    schedule = {
        "next_run_at": ts(2026, 1, 1, 3, 0),
        "recurrence": "daily",
        "interval_minutes": None,
        "time_of_day": "03:00",
        "weekdays": [],
    }
    assert schedules.is_missed(schedule, ts(2026, 1, 1, 4, 0), tz=TZ) is False
    assert schedules.is_missed(schedule, ts(2026, 1, 2, 4, 0), tz=TZ) is True
    assert schedules.advance_after_missed(schedule, ts(2026, 1, 3, 4, 0), tz=TZ) == ts(
        2026, 1, 4, 3, 0
    )

    interval_schedule = {
        "next_run_at": ts(2026, 1, 1, 3, 0),
        "recurrence": "interval",
        "interval_minutes": 60,
        "time_of_day": None,
        "weekdays": [],
    }
    assert schedules.advance_after_missed(interval_schedule, ts(2026, 1, 1, 6, 30), tz=TZ) == ts(
        2026, 1, 1, 7, 0
    )

    zero = dict(interval_schedule, interval_minutes=0)
    with pytest.raises(ValueError, match="intervalo"):
        schedules.advance_after_missed(zero, ts(2026, 1, 1, 6, 30), tz=TZ)


def test_create_get_list_update_and_delete(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 12, 0))
    assert schedule["name"] == "Demo"
    assert schedule["next_run_at"] == ts(2026, 1, 2, 3, 0)
    assert schedule["settings"]["url"] == "https://example.com/v"
    assert "command" not in schedule

    assert schedules.get_schedule(schedule["id"], db_path=db) == schedule
    assert schedules.list_schedules(db_path=db) == [schedule]

    renamed = schedules.update_schedule(
        schedule["id"], name="Otro", db_path=db, now=ts(2026, 1, 2, 12, 0)
    )
    assert renamed is not None
    assert renamed["name"] == "Otro"

    paused = schedules.update_schedule(schedule["id"], enabled=False, db_path=db)
    assert paused is not None
    assert paused["enabled"] is False

    resumed = schedules.update_schedule(
        schedule["id"],
        enabled=True,
        db_path=db,
        now=ts(2026, 1, 5, 12, 0),
        tz=TZ,
    )
    assert resumed is not None
    assert resumed["enabled"] is True
    assert resumed["next_run_at"] == ts(2026, 1, 6, 3, 0)

    assert schedules.delete_schedule(schedule["id"], db_path=db) is True
    assert schedules.delete_schedule(schedule["id"], db_path=db) is False
    assert schedules.get_schedule(schedule["id"], db_path=db) is None
    assert schedules.update_schedule(schedule["id"], db_path=db) is None


def test_create_schedule_validation(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    base = {
        "name": "Demo",
        "kind": "download",
        "command": ["python"],
        "settings": {},
        "recurrence": "daily",
        "time_of_day": "03:00",
        "db_path": db,
    }
    for override in (
        {"name": "  "},
        {"name": "x" * 81},
        {"kind": "otro"},
        {"command": []},
        {"missed_policy": "otra"},
    ):
        with pytest.raises(ValueError):
            schedules.create_schedule(**{**base, **override})  # type: ignore[arg-type]


def test_due_and_active_schedules(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0))
    assert schedules.due_schedules(ts(2026, 1, 1, 2, 30), db_path=db) == []
    due = schedules.due_schedules(ts(2026, 1, 1, 3, 30), db_path=db)
    assert [item["id"] for item in due] == [schedule["id"]]
    assert due[0]["command"] == [
        "-m",
        "vd",
        "download",
        "https://example.com/v",
    ]

    schedules.mark_run(
        schedule["id"],
        job_id="job-1",
        status="queued",
        ran_at=ts(2026, 1, 1, 3, 0),
        next_run_at=ts(2026, 1, 2, 3, 0),
        db_path=db,
    )
    active = schedules.active_schedules(db_path=db)
    assert [item["id"] for item in active] == [schedule["id"]]
    schedules.update_status(schedule["id"], status="done", db_path=db)
    assert schedules.active_schedules(db_path=db) == []

    schedules.mark_skipped(
        schedule["id"],
        status="skipped",
        now=ts(2026, 1, 2, 3, 0),
        next_run_at=ts(2026, 1, 3, 3, 0),
        db_path=db,
    )
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_status"] == "skipped"
    assert updated["run_count"] == 1


def test_runner_starts_due_schedule(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0))
    manager = FakeManager()
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)

    results = runner.tick(ts(2026, 1, 1, 3, 1))

    assert results == [{"id": schedule["id"], "action": "started", "job_id": "job-1"}]
    assert len(manager.submitted) == 1
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_status"] == "queued"
    assert updated["last_job_id"] == "job-1"
    assert updated["run_count"] == 1
    assert updated["next_run_at"] == ts(2026, 1, 2, 3, 0)


def test_runner_skips_missed_when_configured(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0), missed_policy="skip")
    manager = FakeManager()
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)

    results = runner.tick(ts(2026, 1, 3, 4, 0))

    assert results == [{"id": schedule["id"], "action": "skipped"}]
    assert manager.submitted == []
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_status"] == "skipped"
    assert updated["next_run_at"] == ts(2026, 1, 4, 3, 0)


def test_runner_catches_up_once_when_missed(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0))
    manager = FakeManager()
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)

    results = runner.tick(ts(2026, 1, 3, 4, 0))

    assert results[0]["action"] == "started"
    assert len(manager.submitted) == 1
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["next_run_at"] == ts(2026, 1, 4, 3, 0)


def test_runner_skips_overlap_and_records_errors(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0))
    manager = FakeManager()
    manager.duplicate = SimpleNamespace(id="dup")
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)

    overlap = runner.tick(ts(2026, 1, 1, 3, 1))
    assert overlap == [{"id": schedule["id"], "action": "overlap", "job_id": "dup"}]
    assert manager.submitted == []

    manager.duplicate = None
    manager.failure = DuplicateJobError(SimpleNamespace(id="dup"))
    overlap = runner.tick(ts(2026, 1, 2, 3, 1))
    assert overlap[0]["action"] == "overlap"

    manager.failure = RuntimeError("boom")
    failure = runner.tick(ts(2026, 1, 3, 3, 1))
    assert failure[0] == {
        "id": schedule["id"],
        "action": "error",
        "detail": "boom",
    }


def test_runner_run_now_and_errors(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 12, 0))
    manager = FakeManager()
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)

    job = runner.run_now(schedule["id"], now=ts(2026, 1, 1, 13, 0))
    assert job.id == "job-1"
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_job_id"] == "job-1"
    assert updated["run_count"] == 1

    with pytest.raises(LookupError):
        runner.run_now(999)

    manager.duplicate = SimpleNamespace(id="dup")
    with pytest.raises(DuplicateJobError):
        runner.run_now(schedule["id"])


def test_runner_refreshes_statuses(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 12, 0))
    manager = FakeManager()
    runner = schedules.ScheduleRunner(manager, db_path=db, poll_interval=1, tz=TZ)
    schedules.mark_run(
        schedule["id"],
        job_id="job-1",
        status="queued",
        ran_at=ts(2026, 1, 1, 12, 0),
        next_run_at=ts(2026, 1, 2, 3, 0),
        db_path=db,
    )

    manager.jobs["job-1"] = {"id": "job-1", "status": "done"}
    runner.tick(ts(2026, 1, 1, 12, 30))
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_status"] == "done"

    schedules.mark_run(
        schedule["id"],
        job_id="job-2",
        status="queued",
        ran_at=ts(2026, 1, 1, 12, 30),
        next_run_at=ts(2026, 1, 2, 3, 0),
        db_path=db,
    )
    runner.tick(ts(2026, 1, 1, 12, 40))
    updated = schedules.get_schedule(schedule["id"], db_path=db)
    assert updated is not None
    assert updated["last_status"] == "missing"


def test_runner_start_and_stop(tmp_path: Path) -> None:
    runner = schedules.ScheduleRunner(FakeManager(), db_path=tmp_path / "s.db")
    runner.start()
    runner.start()
    runner.stop()
    runner.stop()
    assert runner._thread is not None
    assert not runner._thread.is_alive()


def test_local_timezone_and_database_path(monkeypatch, tmp_path: Path) -> None:
    assert schedules.local_timezone() is not None
    monkeypatch.setattr(schedule_repository, "SCHEDULES_DB", tmp_path / "env.db")
    assert schedules.database_path() == tmp_path / "env.db"
    assert schedules.database_path(tmp_path / "custom.db") == tmp_path / "custom.db"


def test_upcoming_occurrences_and_full_update(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 12, 0))

    upcoming = schedules.upcoming_occurrences(schedule, count=3, now=ts(2026, 1, 1, 12, 0), tz=TZ)
    assert upcoming == [
        ts(2026, 1, 2, 3, 0),
        ts(2026, 1, 3, 3, 0),
        ts(2026, 1, 4, 3, 0),
    ]

    # Si la próxima ejecución ya pasó, se muestra desde ahora.
    stale = dict(schedule, next_run_at=ts(2025, 12, 1, 3, 0))
    assert schedules.upcoming_occurrences(stale, count=1, now=ts(2026, 1, 1, 12, 0), tz=TZ) == [
        ts(2026, 1, 2, 3, 0)
    ]

    updated = schedules.update_schedule(
        schedule["id"],
        name="Editada",
        settings={"url": "https://example.com/otra", "only_new": True, "embed_tags": True},
        command=["python", "-m", "vd", "download", "https://example.com/otra", "--only-new"],
        recurrence="weekly",
        time_of_day="20:00",
        weekdays=[0, 2],
        missed_policy="skip",
        now=ts(2026, 1, 1, 12, 0),
        tz=TZ,
        db_path=db,
    )
    assert updated is not None
    assert updated["name"] == "Editada"
    assert updated["recurrence"] == "weekly"
    assert updated["time_of_day"] == "20:00"
    assert updated["weekdays"] == [0, 2]
    assert updated["missed_policy"] == "skip"
    assert updated["settings"] == {
        "url": "https://example.com/otra",
        "only_new": True,
        "embed_tags": True,
    }
    assert updated["next_run_at"] == ts(2026, 1, 5, 20, 0)

    with_command = schedules.get_schedule(schedule["id"], db_path=db, include_command=True)
    assert with_command is not None
    assert with_command["command"] == [
        "-m",
        "vd",
        "download",
        "https://example.com/otra",
        "--only-new",
    ]

    with pytest.raises(ValueError, match="política"):
        schedules.update_schedule(schedule["id"], missed_policy="otra", db_path=db)
    with pytest.raises(ValueError, match="comando"):
        schedules.update_schedule(schedule["id"], settings={}, db_path=db)
    with pytest.raises(ValueError, match="comando"):
        schedules.update_schedule(schedule["id"], command=[], db_path=db)
    with pytest.raises(ValueError, match="vacío"):
        schedules.update_schedule(schedule["id"], name="  ", db_path=db)
    with pytest.raises(ValueError, match="largo"):
        schedules.update_schedule(schedule["id"], name="x" * 81, db_path=db)
    with pytest.raises(ValueError, match="minutos"):
        schedules.update_schedule(schedule["id"], recurrence="interval", db_path=db)


def test_duplicate_schedule_and_run_history(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 12, 0))

    copy = schedules.duplicate_schedule(
        schedule["id"], now=ts(2026, 1, 1, 13, 0), tz=TZ, db_path=db
    )
    assert copy is not None
    assert copy["id"] != schedule["id"]
    assert copy["name"] == "Demo (copia)"
    assert copy["settings"] == schedule["settings"]
    assert copy["next_run_at"] == ts(2026, 1, 2, 3, 0)
    assert schedules.duplicate_schedule(999, db_path=db) is None

    long_copy = schedules.duplicate_schedule(
        schedule["id"], name="x" * 100, now=ts(2026, 1, 1, 13, 0), tz=TZ, db_path=db
    )
    assert long_copy is not None
    assert len(long_copy["name"]) == 80

    schedules.mark_run(
        schedule["id"],
        job_id="job-1",
        status="queued",
        ran_at=ts(2026, 1, 1, 12, 0),
        next_run_at=ts(2026, 1, 2, 3, 0),
        db_path=db,
    )
    schedules.update_status(schedule["id"], status="done", job_id="job-1", db_path=db)
    schedules.mark_skipped(
        schedule["id"],
        status="overlap",
        action="overlap",
        detail="Trabajo activo: dup",
        now=ts(2026, 1, 2, 3, 0),
        next_run_at=ts(2026, 1, 3, 3, 0),
        db_path=db,
    )

    runs = schedules.list_runs(schedule["id"], db_path=db)
    assert len(runs) == 2
    assert runs[0]["action"] == "overlap"
    assert runs[0]["detail"] == "Trabajo activo: dup"
    assert runs[0]["status"] == "overlap"
    assert runs[1]["job_id"] == "job-1"
    assert runs[1]["status"] == "done"
    assert schedules.list_runs(schedule["id"], limit=0, db_path=db)
    assert schedules.list_runs(999, db_path=db) == []


def test_legacy_commands_are_migrated(tmp_path: Path) -> None:
    db = tmp_path / "programaciones.db"
    schedule = make_schedule(db, now=ts(2026, 1, 1, 2, 0))
    legacy = [sys.executable, "-m", "vd", "download", "https://example.com/v"]
    repository = schedule_repository.SQLiteScheduleRepository(db)
    with repository.session() as connection:
        connection.execute(
            "UPDATE schedules SET command = ? WHERE id = ?",
            (json.dumps(legacy), schedule["id"]),
        )

    reloaded = schedules.get_schedule(schedule["id"], db_path=db, include_command=True)

    assert reloaded is not None
    assert reloaded["command"] == ["-m", "vd", "download", "https://example.com/v"]
    with repository.session() as connection:
        stored = connection.execute(
            "SELECT command FROM schedules WHERE id = ?", (schedule["id"],)
        ).fetchone()
    assert json.loads(stored["command"]) == ["-m", "vd", "download", "https://example.com/v"]
