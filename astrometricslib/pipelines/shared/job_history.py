"""Purpose: Read the job history, a job's log and checks, and delete a job.

Description: A "job" is any piece of work slow enough to track: stacking a
target, running an analysis, downloading frames. The app records each job in
the logs database, with its status, its progress and the log lines it wrote.
The checks a job made are stored in the quality database; the ones that failed
are its warnings.

These functions are the owners of the `Jobs` methods. The reads open both
databases read-only and never create or change a table, so a caller can look
at the history without any chance of altering it. They return every match,
with whole messages and log lines; a client that needs a short reply cuts it
itself. `delete_job` is the one that changes anything. It refuses a job that a
current result names.

The store keeps a job's times as this computer's local time, without a time
zone. They are given here in UTC.
"""

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astrometricslib._internal.drivers.job_ownership import find_kept_jobs
from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
from astrometricslib.foundation.arguments import TimeInput, check_limit, to_epoch_seconds
from astrometricslib.foundation.errors import ConflictError, NotFoundError, StorageError
from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.runner import JobHandle
from astrometricslib.foundation.jobs.store import (
    JobStore,
    child_job_ids,
    read_job_inputs,
    read_picture_jobs,
)
from astrometricslib.foundation.paths import is_path_inside
from astrometricslib.foundation.storage import library_files
from astrometricslib.models.delete_result import DeleteItem, DeleteResult
from astrometricslib.models.image_deletion import FailedDeletion
from astrometricslib.models.job_queries import JobLog, JobLogLine, JobMeasurement, JobSummary
from astrometricslib.models.page import Page
from astrometricslib.models.quality.measurement import QualityMeasurement
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.star_catalog_queries import target_filter_id

logger = logging.getLogger(__name__)

__all__ = [
    "ACTIVE_STATUSES",
    "STALE_AFTER_MINUTES",
    "delete_job",
    "get_job",
    "get_job_checks",
    "get_job_log",
    "query_jobs",
    "summarize_handle",
]

ACTIVE_STATUSES = ("started", "running")
"""Job statuses that mean the job has not finished."""

STALE_AFTER_MINUTES = 60
"""Minutes without an update after which an unfinished job looks dead.

A running job writes to its row whenever its progress changes, and a single
stage (one Siril stack takes about 75 seconds, a long one a few minutes)
finishes well inside this time. A row that has not changed for an hour was
left behind by a process that was stopped or crashed.
"""


def _logs_database(config: Any) -> Path:
    """Give the path of the logs database.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.

    Returns
    -------
    path : `pathlib.Path`
        The logs database, which may not exist yet.
    """
    return Path(str(config.get_logs_db_path()))


def _utc_time(stored: str | None) -> datetime | None:
    """Read a stored time as UTC.

    Parameters
    ----------
    stored : `str` or `None`
        An ISO 8601 time. One without a time zone is this computer's local
        time, which is how the app writes them.

    Returns
    -------
    moment : `datetime.datetime` or `None`
        The time in UTC, or `None` if it is missing or unreadable.
    """
    if not stored:
        return None
    try:
        return datetime.fromisoformat(str(stored)).astimezone(UTC)
    except ValueError:
        return None


def _stored_time(moment: TimeInput | None) -> str | None:
    """Write a time the way the store keeps them, to compare the two.

    Parameters
    ----------
    moment : `TimeInput` or `None`
        A time. One without a time zone is taken as UTC.

    Returns
    -------
    stored : `str` or `None`
        This computer's local time, without a time zone.
    """
    seconds = to_epoch_seconds(moment, "until")
    return None if seconds is None else datetime.fromtimestamp(seconds).isoformat()


def _summarize(job: ProcessingJob, used: dict[str, Any] | None = None) -> JobSummary:
    """Describe one job.

    Parameters
    ----------
    job : `ProcessingJob`
        The job record.
    used : `dict` [`str`, `Any`], optional
        What the job used, from `read_job_inputs`.

    Returns
    -------
    summary : `JobSummary`
        The whole record. An unfinished
        job that has not been updated for `STALE_AFTER_MINUTES` has
        ``looks_stale`` set, ``is_active`` false and ``idle_min`` filled
        in: its process most likely died and left the row at ``started`` or
        ``running``.
    """
    unfinished = job.status in ACTIVE_STATUSES
    last_update = _utc_time(job.updated_at or job.created_at) if unfinished else None
    idle_min = None if last_update is None else (datetime.now(UTC) - last_update).total_seconds() / 60.0
    looks_stale = idle_min is not None and idle_min > STALE_AFTER_MINUTES
    return JobSummary(
        id=job.id,
        job_type=job.job_type,
        target_id=job.target_id,
        status=job.status,
        progress_done=job.progress_current,
        progress_total=job.progress_total,
        message="" if job.message is None else str(job.message),
        created_at=_utc_time(job.created_at),
        updated_at=_utc_time(job.updated_at),
        completed_at=_utc_time(job.completed_at),
        is_active=unfinished and not looks_stale,
        looks_stale=looks_stale,
        idle_min=None if idle_min is None else round(idle_min),
        input_metrics=dict(job.input_metrics or {}),
        output_metrics=dict(job.output_metrics or {}),
        log_file_path=job.log_file_path,
        **(used or {}),
    )


def _stored_job(config: Any, job_id: str) -> ProcessingJob | None:
    """Read one job's row, read-only.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    job_id : `str`
        The job's id.

    Returns
    -------
    job : `ProcessingJob` or `None`
        The row, or `None` when there is no such job or no logs database.
    """
    database = _logs_database(config)
    if not database.is_file():
        return None
    return JobStore(str(database), read_only=True).get_job(job_id)


def get_job(config: Any, job_id: str) -> JobSummary | None:
    """Read one job, with its stored input and output numbers.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the logs database.
    job_id : `str`
        The job's id.

    Returns
    -------
    job : `JobSummary` or `None`
        The whole record, or `None` when there is no such job (or no logs
        database yet).
    """
    job = _stored_job(config, job_id)
    if job is None:
        return None
    used = read_job_inputs(str(_logs_database(config)), [job_id])
    return _summarize(job, used.get(job_id))


def summarize_handle(config: Any, job: JobHandle, job_type: str, target_id: str) -> JobSummary:
    """Read the record of the job some work was made in.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings of the process, which name the logs database.
    job : `JobHandle`
        The work's job, once it has ended.
    job_type : `str`
        The kind of job it is.
    target_id : `str`
        What the job worked on.

    Returns
    -------
    summary : `JobSummary`
        The stored job. When the job could not be recorded (see
        `registered_job`), a summary made from the handle, with no record
        behind it.
    """
    if job.job_id:
        try:
            stored = get_job(config, job.job_id)
        except sqlite3.Error, OSError:
            stored = None
        if stored is not None:
            return stored
    return JobSummary(
        id=job.job_id or "",
        job_type=job.job_type or job_type,
        target_id=target_id,
        status=job.terminal_status or "completed",
    )


def query_jobs(
    config: Any,
    *,
    target: Target | None = None,
    job_type: str | None = None,
    status: str | None = None,
    active: bool = False,
    until: TimeInput | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[JobSummary]:
    """List the jobs that match some filters, newest first.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    target : `Target`, optional
        Only jobs recorded for this target.
    job_type : `str`, optional
        Only jobs of this type, such as ``"stacking"``.
    status : `str`, optional
        Only jobs with this status, such as ``"failed"``.
    active : `bool`, optional
        Only jobs that are not finished. Defaults to `False`.
    until : `TimeInput`, optional
        Only jobs created strictly before this time.
    limit : `int` or `None`, optional
        Most jobs to return. `None` returns every match, and 0 none, only
        the ``total``.
    offset : `int`, optional
        How many of the newest matching jobs to skip. Defaults to 0.

    Returns
    -------
    jobs : `Page` [`JobSummary`]
        The jobs. Empty when there is no logs database yet.

    Notes
    -----
    A ``target`` that is not a `Target`, an ``until`` that is not a time, or
    a ``limit`` or ``offset`` below 0 raises `InvalidArgumentError`.
    """
    target_id = target_filter_id(target)
    before = _stored_time(until)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    database = _logs_database(config)
    if not database.is_file():
        return Page[JobSummary](items=(), total=0)
    store = JobStore(str(database), read_only=True)
    # SQLite reads a limit of -1 as no limit.
    sql_limit = -1 if limit is None else limit
    rows = store.query_jobs(target_id, job_type, status, active, sql_limit, offset, before)
    total = store.count_jobs(target_id, job_type, status, active, before)
    end = offset + len(rows)
    used = read_job_inputs(str(database), [job.id for job in rows])
    return Page[JobSummary](
        items=tuple(_summarize(job, used.get(job.id)) for job in rows),
        total=total,
        next_offset=end if end < total else None,
    )


def get_job_log(config: Any, job_id: str, limit: int = 50) -> JobLog:
    """Read the last lines of a job's log.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings.
    job_id : `str`
        The job's id.
    limit : `int`, optional
        How many of the last lines to read, at least 1. Defaults to 50.

    Returns
    -------
    log : `JobLog`
        The lines, oldest first, whole, and how many the job wrote.

    Raises
    ------
    NotFoundError
        If there is no such job, or no logs database yet.

    Notes
    -----
    A ``limit`` below 1 raises `InvalidArgumentError`.
    """
    check_limit(limit, 1, None, allow_none=False)
    if _stored_job(config, job_id) is None:
        raise NotFoundError(f"No job with id {job_id!r}.", details={"job_id": job_id})
    store = JobStore(str(_logs_database(config)), read_only=True)
    entries, total = store.get_recent_log_entries_for_job(job_id, limit)
    return JobLog(
        lines=[
            JobLogLine(time=entry["created_at"], level=entry["level"], text=str(entry["message"] or ""))
            for entry in entries
        ],
        total=total,
    )


def _check_from_row(row: QualityMeasurement) -> JobMeasurement:
    """Describe one stored measurement that has a check outcome.

    Parameters
    ----------
    row : `QualityMeasurement`
        A stored measurement with a check outcome.

    Returns
    -------
    check : `JobMeasurement`
        The check, with the value, the limit and the register entry.
    """
    limit = row.check_limit
    return JobMeasurement(
        pipeline=row.metric.split(".", 1)[0],
        name=row.metric,
        subject=row.subject.subject_id,
        subject_level=row.subject.level.value,
        target_id=row.subject.target_id,
        reason=row.reason or "",
        outcome=str(getattr(row.check_outcome, "value", row.check_outcome)),
        value=row.value,
        limit=None if limit is None else limit.value,
        unit=None if limit is None else limit.unit,
        limit_tier=None if limit is None else limit.tier.value,
        limit_derivation=None if limit is None else limit.derivation,
        register_entry=None if limit is None else limit.register_entry,
        action_taken=row.action_taken,
        measured_at=row.measured_at.isoformat(),
        row_id=row.row_id,
    )


def get_job_checks(config: Any, job_id: str) -> Page[JobMeasurement]:
    """List every check one job made.

    A job's checks are found by its id, so those of a job that the logs
    database no longer knows are still listed. The checks of the jobs made
    inside it (its pipeline runs) are listed with its own. A stacking run made
    inside a job also lists those of the run that made its stack's picture.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give both databases.
    job_id : `str`
        The job's id.

    Returns
    -------
    checks : `Page` [`JobMeasurement`]
        Every check, oldest first: passed, failed or not checked. Empty for a
        job that made none.

    Raises
    ------
    NotFoundError
        If neither the logs database nor the measurement table knows the id.
    """
    job = _stored_job(config, job_id)
    store = QualityStore(quality_database_path(config))
    logs = str(_logs_database(config))
    rows = [
        row
        for one_job in (job_id, *child_job_ids(logs, job_id), *read_picture_jobs(logs).get(job_id, []))
        for row in store.query(job_id=one_job, latest_only=False)
    ]
    if job is None and not rows:
        raise NotFoundError(f"No job with id {job_id!r}.", details={"job_id": job_id})
    return Page[JobMeasurement].of([_check_from_row(row) for row in rows if row.check_outcome is not None])


def _delete_log_file(config: Any, stored_path: str) -> str | None:
    """Delete a job's log file, but only inside the app's own logs folder.

    A path outside it is left alone: the record can name a file of another
    library, for example in a copied database.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings, which name the logs folder.
    stored_path : `str`
        The path in the job's record.

    Returns
    -------
    deleted : `str` or `None`
        The file removed, or `None` when there was nothing to remove.

    Notes
    -----
    A file that cannot be removed raises `OSError`.
    """
    path = Path(stored_path)
    if not path.is_absolute():
        path = Path(config.get_project_root()) / path
    folder = Path(config.get_logs_path())
    if not is_path_inside(str(folder.resolve()), str(path.resolve())):
        logger.debug("Left the log file %s alone: it is outside %s.", path, folder)
        return None
    if not path.exists():
        return None
    library_files.delete_file(path)
    return str(path)


def delete_job(config: Any, job: JobSummary) -> DeleteResult:
    """Delete a job, the jobs made inside it, their log lines and log files.

    Parameters
    ----------
    config : `AppConfiguration`
        The application settings. They give the databases and the logs
        folder.
    job : `JobSummary`
        The job.

    Returns
    -------
    result : `DeleteResult`
        What was removed, and each log file that could not be.

    Raises
    ------
    NotFoundError
        If the job is no longer stored.
    ConflictError
        If the job, or one made inside it, is still running or owns a current
        result, or the library cannot be read to find out. Nothing is deleted
        then.
    StorageError
        If the job list cannot be changed.
    """
    logs = str(_logs_database(config))
    if _stored_job(config, job.id) is None:
        raise NotFoundError(f"No job with id {job.id!r}.", details={"job_id": job.id})
    store = JobStore(logs)
    family = [
        stored
        for member in (job.id, *child_job_ids(logs, job.id))
        if (stored := store.get_job(member)) is not None
    ]
    if any(_summarize(member).is_active for member in family):
        raise ConflictError(
            f"Job {job.id!r} is still running. Cancel it or wait for it to end.", details={"job_id": job.id}
        )
    library = quality_database_path(config)
    kept = find_kept_jobs(logs, library) if Path(library).is_file() else set()
    if kept is None:
        raise ConflictError(
            f"The library cannot be read, so it is not known whether job {job.id!r} made a result that "
            "is still in it.",
            details={"job_id": job.id},
            retryable=True,
        )
    if any(member.id in kept for member in family):
        raise ConflictError(
            f"Job {job.id!r} made a result that is still in the library, so its record stays with it.",
            details={"job_id": job.id},
        )
    items = [DeleteItem(kind="job", name=member.id) for member in family]
    failed = []
    for member in family:
        if not member.log_file_path:
            continue
        try:
            deleted = _delete_log_file(config, member.log_file_path)
        except OSError as error:
            failed.append(FailedDeletion(path=member.log_file_path, reason=str(error)))
        else:
            if deleted is not None:
                items.append(DeleteItem(kind="log file", name=deleted))
    if not store.delete_job(job.id):
        raise StorageError(f"Job {job.id!r} could not be deleted from the job list.")
    logger.info("Deleted job %s.", job.id)
    return DeleteResult(outcome="deleted", items=items, failed=failed)
