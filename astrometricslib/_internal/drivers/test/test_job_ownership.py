"""Purpose: Tests for which old jobs may be deleted.

Description: A job that current results name is kept, with its parent. These
tests build a library database with the real tables, put one job id in each
place a result can name its job, and a job list with jobs made eight days ago.
"""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from astrometricslib._internal.drivers.job_ownership import find_expired_jobs, owning_job_ids
from astrometricslib._internal.drivers.library_tables import open_library_database
from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.store import JobStore, recording_child_of

_OLD = (datetime.now() - timedelta(days=8)).isoformat()


def _add_job(store: JobStore, job_id: str, parent: str | None = None, created_at: str = _OLD) -> None:
    """Put one finished job in the list.

    Parameters
    ----------
    store : `JobStore`
        The job list.
    job_id : `str`
        The job's id.
    parent : `str`, optional
        The job it was made in.
    created_at : `str`, optional
        When it was made. Eight days ago by default.
    """
    job = ProcessingJob(
        id=job_id, target_id="M 1", job_type="analysis", status="completed", created_at=created_at
    )
    if parent is None:
        store.upsert_job(job)
        return
    with recording_child_of(parent):
        store.upsert_job(job)


_SOURCES = {
    "curve-point": ("photometry_measurements", {"job_id": "?"}),
    "spectrum": ("spectra", {"generated_by_job_id": "?"}),
    "spectrum-record": ("spectra", {"result_json": {"job_id": "?"}}),
    "spectrum-quality": ("spectra", {"result_json": {"quality": {"headline": {"job_id": "?"}}}}),
    "position": ("stellar_objects", {"data_json": {"sky_job_id": "?"}}),
    "match": ("stellar_objects", {"data_json": {"catalog": {"job_id": "?"}}}),
    "curve": ("stellar_objects", {"data_json": {"photometry": {"job_id": "?"}}}),
    "curve-quality": (
        "stellar_objects",
        {"data_json": {"photometry": {"quality": {"headline": {"job_id": "?"}}}}},
    ),
    "stacking": ("stacks", {"quality_json": {"stacking": {"provenanceActivityId": "?"}}}),
    "astrometry": (
        "stacks",
        {"quality_json": {"stacking": None, "astrometry": {"provenanceActivityId": "?"}}},
    ),
    "photometry": ("stacks", {"quality_json": {"photometry": {"provenanceActivityId": "?"}}}),
    "spectroscopy": ("stacks", {"quality_json": {"spectroscopy": {"provenanceActivityId": "?"}}}),
    "asteroids": (
        "targets",
        {"asteroid_detection_json": {"qualitySummary": {"provenanceActivityId": "?"}}},
    ),
}
"""For each job id: the table and the columns of a row that names it."""


def _named(value: object, job_id: str) -> object:
    """Put a job id where a template says ``?``.

    Returns
    -------
    value : `object`
        The column value: the id, or JSON text holding it.
    """
    return job_id if value == "?" else json.dumps(value).replace('"?"', json.dumps(job_id))


def _library(folder: Path, sources: dict = _SOURCES, *, stack_job_column: bool = True) -> None:
    """Write a library database whose results name some jobs.

    Parameters
    ----------
    folder : `pathlib.Path`
        The library folder.
    sources : `dict`, optional
        The rows to add, as in `_SOURCES`.
    stack_job_column : `bool`, optional
        Give the stacks table its ``job_id`` column.
    """
    path = str(folder / "astrometrics.db")
    open_library_database(path).close()
    # A second connection, without the foreign key checks: a row here needs
    # only the columns the queries read.
    connection = sqlite3.connect(path)
    with connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(stacks)")}
        if stack_job_column and "job_id" not in columns:
            connection.execute("ALTER TABLE stacks ADD COLUMN job_id TEXT")
        for number, (job_id, (table, values)) in enumerate(sources.items()):
            info = connection.execute(f"PRAGMA table_info({table})").fetchall()
            # A value for each required column, different for each row.
            row = {name: number for _, name, _, required, default, _ in info if required and default is None}
            row.update({name: _named(value, job_id) for name, value in values.items()})
            connection.execute(
                # The names come from `_SOURCES` above, so the text is safe.
                f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",  # ruff: ignore[hardcoded-sql-expression]
                tuple(row.values()),
            )
        if stack_job_column:
            connection.execute("UPDATE stacks SET job_id = 'stack' WHERE rowid = 1")
    connection.close()


def _expired(store: JobStore) -> set[str]:
    """Give the ids of the jobs that may be deleted.

    Returns
    -------
    ids : `set` [`str`]
        The ids.
    """
    return {job.id for job in find_expired_jobs(store, days=7)}


def test_jobs_behind_current_results_are_kept_with_their_parents(tmp_path: Path) -> None:
    """Every place a result names its job keeps the job and its parent."""
    _library(tmp_path)
    assert owning_job_ids(str(tmp_path / "astrometrics.db")) == {*_SOURCES, "stack"}

    store = JobStore(str(tmp_path / "astrometrics_log.db"))
    for owner in (*_SOURCES, "stack"):
        _add_job(store, f"{owner}-parent")
        _add_job(store, owner, parent=f"{owner}-parent")
    _add_job(store, "nothing")
    _add_job(store, "replaced", parent="curve-parent")
    _add_job(store, "new", created_at=datetime.now().isoformat())

    assert _expired(store) == {"nothing", "replaced"}


def test_a_job_named_only_by_a_stack_astrometry_summary_survives(tmp_path: Path) -> None:
    """A stack's saved summary alone keeps the job that made it."""
    _library(tmp_path, {"astrometry": _SOURCES["astrometry"]}, stack_job_column=False)
    store = JobStore(str(tmp_path / "astrometrics_log.db"))
    _add_job(store, "astrometry")
    _add_job(store, "other")

    assert _expired(store) == {"other"}


def test_the_picture_job_of_a_kept_stack_is_kept(tmp_path: Path) -> None:
    """The job that made a kept stack's picture stays with the stack."""
    _library(tmp_path, {"stacking": _SOURCES["stacking"]})
    store = JobStore(str(tmp_path / "astrometrics_log.db"))
    _add_job(store, "outer")
    for job_id, job_type in (("stacking", "stacking"), ("picture", "preview"), ("other", "analysis")):
        with recording_child_of("outer"):
            store.upsert_job(
                ProcessingJob(
                    id=job_id, target_id="M 1", job_type=job_type, status="completed", created_at=_OLD
                )
            )

    assert _expired(store) == {"other"}


def test_an_unreadable_library_expires_nothing(tmp_path: Path) -> None:
    """With no library, or a damaged one, every job is kept."""
    store = JobStore(str(tmp_path / "astrometrics_log.db"))
    _add_job(store, "nothing")

    assert _expired(store) == set()
    (tmp_path / "astrometrics.db").write_bytes(b"not a database" * 100)
    assert _expired(store) == set()


def test_an_old_job_database_gets_the_new_columns(tmp_path: Path) -> None:
    """A database made before child jobs is read, then extended on write."""
    path = tmp_path / "astrometrics_log.db"
    connection = sqlite3.connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE processing_jobs (id TEXT PRIMARY KEY, target_id TEXT NOT NULL, "
            "job_type TEXT NOT NULL, status TEXT NOT NULL, progress_current INTEGER, "
            "progress_total INTEGER, message TEXT, log_file_path TEXT, created_at TIMESTAMP, "
            "updated_at TIMESTAMP, completed_at TIMESTAMP, input_metrics TEXT, output_metrics TEXT, "
            "owner_pid INTEGER, owner_started_at TEXT)"
        )
        connection.execute(
            "INSERT INTO processing_jobs (id, target_id, job_type, status, progress_current, progress_total) "
            "VALUES ('a', 't', 'x', 'failed', 0, 0)"
        )
    connection.close()

    reader = JobStore(str(path), read_only=True)
    assert [job.id for job in reader.query_jobs()] == ["a"]
    assert reader.count_jobs() == 1

    store = JobStore(str(path))
    _add_job(store, "b", parent="a")
    connection = sqlite3.connect(path)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(processing_jobs)")}
    connection.close()
    assert {
        "parent_id",
        "pipeline_version",
        "library_version",
        "parameters",
        "camera_profile",
        "catalogs",
    } <= (columns)
    assert [job.id for job in store.query_jobs()] == ["a"]
