"""Tests for how long the logs database keeps log lines.

Deleting a job deletes its lines. The clean-up removes info and debug lines
past ``[Logs] retention_days``, warning and error lines past
``[Logs] warning_retention_days`` (0 keeps them forever) and lines of jobs
that no longer exist, in batches. It never changes the job list or the
provenance tables in the same file. The first store a process opens on a
database, and each new job a store records, runs the clean-up at most once a
day.
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from astrometricslib.foundation.jobs import store as store_module
from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.store import JobStore

NOW = datetime(2026, 12, 5, 12, 0, 0)


def _add_line(database: Path, level: str, age: timedelta, job_id: str | None = None) -> None:
    """Write one log line of a given age straight into the database.

    Parameters
    ----------
    database : `Path`
        The logs database.
    level : `str`
        The line's level name.
    age : `timedelta`
        How long before `NOW` the line was written.
    job_id : `str`, optional
        The job the line belongs to.
    """
    conn = sqlite3.connect(database)
    conn.execute(
        "INSERT INTO log_entries (job_id, component, logger_name, level, message, created_at) "
        "VALUES (?, 'test', 'test', ?, 'line', ?)",
        (job_id, level, (NOW - age).isoformat(sep=" ", timespec="milliseconds")),
    )
    conn.commit()
    conn.close()


def _levels_left(database: Path) -> list[tuple[str | None, str]]:
    """Read the job and level of every line still stored.

    Parameters
    ----------
    database : `Path`
        The logs database.

    Returns
    -------
    lines : `list` [`tuple`]
        ``(job_id, level)`` of each line, oldest first.
    """
    conn = sqlite3.connect(database)
    rows = conn.execute("SELECT job_id, level FROM log_entries ORDER BY id").fetchall()
    conn.close()
    return rows


def _job(job_id: str) -> ProcessingJob:
    """Build a finished job record.

    Parameters
    ----------
    job_id : `str`
        The job's id.

    Returns
    -------
    job : `ProcessingJob`
        A completed stacking job of M 27.
    """
    return ProcessingJob(id=job_id, target_id="M 27", job_type="stacking", status="completed")


def test_delete_job_removes_its_log_lines(tmp_path: Path) -> None:
    """Deleting a job deletes its lines and keeps other jobs' lines."""
    store = JobStore(str(tmp_path / "log.db"))
    store.upsert_job(_job("gone"))
    store.upsert_job(_job("kept"))
    store.add_log_entry("test", "test", "INFO", "a", job_id="gone")
    store.add_log_entry("test", "test", "ERROR", "b", job_id="gone")
    store.add_log_entry("test", "test", "INFO", "c", job_id="kept")

    assert store.delete_job("gone") is True

    assert store.get_log_entries_for_job("gone") == []
    assert len(store.get_log_entries_for_job("kept")) == 1


def test_prune_honors_both_ages(tmp_path: Path) -> None:
    """Lower lines go after the short age, warnings after the long one."""
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    _add_line(database, "INFO", timedelta(days=31))
    _add_line(database, "DEBUG", timedelta(days=31))
    _add_line(database, "INFO", timedelta(days=29))
    _add_line(database, "WARNING", timedelta(days=31))
    _add_line(database, "ERROR", timedelta(days=181))
    _add_line(database, "WARNING", timedelta(days=179))

    removed = store._prune_log_entries(retention_days=30, warning_retention_days=180, now=NOW)

    assert removed == 3
    assert _levels_left(database) == [(None, "INFO"), (None, "WARNING"), (None, "WARNING")]


@pytest.mark.parametrize(
    ("retention_days", "warning_retention_days", "expected_left"),
    [
        (0, 180, [(None, "INFO"), (None, "WARNING")]),
        (30, 0, [(None, "ERROR"), (None, "WARNING")]),
        (0, 0, [(None, "INFO"), (None, "ERROR"), (None, "WARNING")]),
    ],
)
def test_zero_keeps_lines_forever(
    tmp_path: Path,
    retention_days: int,
    warning_retention_days: int,
    expected_left: list[tuple[str | None, str]],
) -> None:
    """An age of 0 keeps that kind of line however old it is."""
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    _add_line(database, "INFO", timedelta(days=4000))
    _add_line(database, "ERROR", timedelta(days=4000))
    _add_line(database, "WARNING", timedelta(days=1))

    store._prune_log_entries(
        retention_days=retention_days, warning_retention_days=warning_retention_days, now=NOW
    )

    assert _levels_left(database) == expected_left


def test_prune_removes_lines_of_jobs_that_no_longer_exist(tmp_path: Path) -> None:
    """A deleted job's lines go once they are an hour old, at any level."""
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    store.upsert_job(_job("kept"))
    _add_line(database, "ERROR", timedelta(days=2), job_id="deleted")
    _add_line(database, "INFO", timedelta(minutes=5), job_id="deleted")
    _add_line(database, "INFO", timedelta(days=2), job_id="kept")

    removed = store._prune_log_entries(retention_days=0, warning_retention_days=0, now=NOW)

    assert removed == 1
    assert _levels_left(database) == [("deleted", "INFO"), ("kept", "INFO")]


def test_prune_deletes_in_batches(tmp_path: Path) -> None:
    """Old lines go in batches of the given size until none are left."""
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    for _ in range(7):
        _add_line(database, "INFO", timedelta(days=40))
    conn = sqlite3.connect(database, isolation_level=None)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    cutoff = (NOW - timedelta(days=30)).isoformat(sep=" ", timespec="milliseconds")

    removed = store._delete_in_batches(conn, store_module._DELETE_OLD_LINES, (cutoff,), 3)
    conn.close()

    assert removed == 7
    # 3 + 3 + 1: the short last batch ends the loop.
    assert len([sql for sql in statements if sql.startswith("DELETE")]) == 3
    assert _levels_left(database) == []


def test_default_batch_size_is_five_thousand() -> None:
    """The clean-up deletes 5,000 lines per transaction by default."""
    assert store_module._LOG_PRUNE_BATCH_SIZE == 5000


def test_prune_never_touches_jobs_or_provenance(tmp_path: Path) -> None:
    """The job list and ``prov_*`` tables are the same after a clean-up."""
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    store.upsert_job(_job("kept"))
    conn = sqlite3.connect(database)
    conn.execute("CREATE TABLE prov_activity (id TEXT, created_at TEXT, level TEXT, job_id TEXT)")
    conn.execute("INSERT INTO prov_activity VALUES ('a', '2000-01-01 00:00:00.000', 'INFO', 'deleted')")
    conn.commit()
    conn.close()
    _add_line(database, "INFO", timedelta(days=4000), job_id="deleted")

    store._prune_log_entries(retention_days=30, warning_retention_days=180, now=NOW)

    conn = sqlite3.connect(database)
    assert conn.execute("SELECT id FROM processing_jobs").fetchall() == [("kept",)]
    assert conn.execute("SELECT COUNT(*) FROM prov_activity").fetchone()[0] == 1
    conn.close()
    assert _levels_left(database) == []


def test_settings_give_the_ages(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ages come from ``[Logs]``; a bad value gives the default."""

    class Settings:
        """Stand-in settings with fixed ``[Logs]`` values."""

        def get_value(self, section: str, key: str, fallback: str | None = None) -> str | None:
            """Return a ``[Logs]`` value.

            Parameters
            ----------
            section : `str`
                The section name.
            key : `str`
                The key name.
            fallback : `str`, optional
                Returned for any other section.

            Returns
            -------
            value : `str` or `None`
                The stored text.
            """
            values = {"retention_days": "0", "warning_retention_days": "soon"}
            return values[key] if section == "Logs" else fallback

    monkeypatch.setattr("astrometricslib.foundation.config.get_configuration", Settings)

    assert store_module._configured_retention_days() == (0, 180)


def test_settings_defaults_are_thirty_and_one_eighty(config_in_tmp_path: object) -> None:
    """A new settings file holds the two ``[Logs]`` defaults."""
    assert config_in_tmp_path.get_value("Logs", "retention_days") in ("30", 30)
    assert config_in_tmp_path.get_value("Logs", "warning_retention_days") in ("180", 180)


def _open_first_store(database: Path, monkeypatch: pytest.MonkeyPatch) -> JobStore:
    """Open a store as if it were the first one this process opens.

    Parameters
    ----------
    database : `Path`
        The logs database.
    monkeypatch : `pytest.MonkeyPatch`
        Used to forget the databases already set up.

    Returns
    -------
    store : `JobStore`
        The new store, with its clean-up thread finished if it started one.
    """
    monkeypatch.setattr(store_module, "_SET_UP_DATABASES", set())
    store = JobStore(str(database))
    if store._daily_prune_thread is not None:
        store._daily_prune_thread.join(timeout=10)
    return store


def test_start_prunes_at_most_once_a_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first store prunes; a later start within a day does not."""
    monkeypatch.setattr(store_module, "_configured_retention_days", lambda: (30, 180))
    database = tmp_path / "log.db"
    JobStore(str(database))
    now = datetime.now()
    conn = sqlite3.connect(database)
    old_line = (now - timedelta(days=40)).isoformat(sep=" ", timespec="milliseconds")
    insert = (
        "INSERT INTO log_entries (job_id, component, logger_name, level, message, created_at) "
        "VALUES (NULL, 'test', 'test', 'INFO', 'line', ?)"
    )
    conn.execute(insert, (old_line,))
    conn.commit()
    conn.close()

    first = _open_first_store(database, monkeypatch)
    assert first._daily_prune_thread is not None
    assert _levels_left(database) == []

    conn = sqlite3.connect(database)
    conn.execute(insert, (old_line,))
    conn.commit()
    conn.close()
    second = _open_first_store(database, monkeypatch)
    assert second._daily_prune_thread is None
    assert _levels_left(database) == [(None, "INFO")]

    conn = sqlite3.connect(database)
    conn.execute(
        "UPDATE log_retention SET last_pruned_at = ?", ((now - timedelta(days=1, minutes=1)).isoformat(),)
    )
    conn.commit()
    conn.close()
    third = _open_first_store(database, monkeypatch)
    assert third._daily_prune_thread is not None
    assert _levels_left(database) == []


def test_start_with_nothing_to_prune_starts_no_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tidy database starts no clean-up thread and records no run."""
    monkeypatch.setattr(store_module, "_configured_retention_days", lambda: (30, 180))
    database = tmp_path / "log.db"
    JobStore(str(database))

    store = _open_first_store(database, monkeypatch)

    assert store._daily_prune_thread is None
    conn = sqlite3.connect(database)
    assert conn.execute("SELECT COUNT(*) FROM log_retention").fetchone()[0] == 0
    conn.close()


def test_created_at_index_exists(tmp_path: Path) -> None:
    """The clean-up finds old lines through an index on their time."""
    database = tmp_path / "log.db"
    JobStore(str(database))
    conn = sqlite3.connect(database)
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    conn.close()
    assert "log_entries_created_at" in names


def _set_last_run(database: Path, moment: datetime) -> None:
    """Store the time the daily clean-up last ran.

    Parameters
    ----------
    database : `Path`
        The logs database.
    moment : `datetime`
        The time to store.
    """
    conn = sqlite3.connect(database)
    conn.execute(
        "INSERT INTO log_retention (id, last_pruned_at) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET last_pruned_at = excluded.last_pruned_at",
        (moment.isoformat(),),
    )
    conn.commit()
    conn.close()


def test_long_lived_store_prunes_on_the_next_job_after_a_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store kept open for days cleans up when it records a new job."""
    monkeypatch.setattr(store_module, "_configured_retention_days", lambda: (30, 180))
    database = tmp_path / "log.db"
    store = JobStore(str(database))
    _set_last_run(database, datetime.now() - timedelta(hours=1))
    _add_line(database, "INFO", NOW - (datetime.now() - timedelta(days=40)))

    store.upsert_job(_job("first"))
    assert store._daily_prune_thread is None
    assert _levels_left(database) == [(None, "INFO")]

    _set_last_run(database, datetime.now() - timedelta(days=1, minutes=1))
    store.upsert_job(_job("first"))
    assert store._daily_prune_thread is None, "updating a job starts no clean-up"

    store.upsert_job(_job("second"))
    assert store._daily_prune_thread is not None
    store._daily_prune_thread.join(timeout=10)
    assert _levels_left(database) == []
