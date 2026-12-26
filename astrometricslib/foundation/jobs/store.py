"""Purpose: Keep the job list and each job's log lines in the logs database.

Description: `JobStore` reads and writes two tables in the logs database
(``astrometrics_log.db``):

* ``processing_jobs``: one `ProcessingJob` row per background job, with
  its status, progress, and results.
* ``log_entries``: the log lines a job wrote, so the app can show them.
* ``log_retention``: one row, the time the daily log clean-up last ran.

Log lines do not stay forever. Deleting a job deletes its lines too, and
`JobStore._prune_log_entries` removes lines past the ages set by
``[Logs] retention_days`` and ``[Logs] warning_retention_days``. The first
store a process opens on a logs database runs that clean-up in a
background thread, at most once a day, and so does each new job a store
records, so a program that runs for days, such as the backend, still
cleans up daily.

A job row can be a child of another job: each pipeline run made inside a
job has its own row (see `runner.registered_child_job`). The job lists here
give only jobs without a parent. A child is deleted, and cancelled, with its
parent. The row also keeps what the run used (`write_job_inputs`). Neither
is part of `ProcessingJob`; the module functions at the end read and write
them.

`DbLogHandler` is a `logging.Handler` that writes each record it receives
into ``log_entries``. The job runner (`astrometricslib.foundation.jobs.runner`)
registers one for each job with the job log router.
"""

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.storage.process_locks import claim_library, library_holder

logger = logging.getLogger(__name__)

# First-time setup of a logs database (WAL mode, tables, column migrations)
# runs once per database per process, one thread at a time. Two jobs that
# start together would otherwise both set it up, and SQLite answers the
# second "database is locked" at once instead of waiting.
_SETUP_LOCK = threading.Lock()
_SET_UP_DATABASES: set[str] = set()

# Log retention. A day is the shortest gap between two clean-ups that a
# store starts by itself; the backend also runs one every hour.
_LOG_PRUNE_BATCH_SIZE = 5000
_DEFAULT_LOG_RETENTION_DAYS = 30
_DEFAULT_WARNING_LOG_RETENTION_DAYS = 180
_DAILY_PRUNE_INTERVAL = timedelta(days=1)
# A line whose job is not in the job list is deleted only once it is this
# old, so a line written just before its job row is saved is not lost.
_ORPHAN_LINE_GRACE = timedelta(hours=1)
# The three deletes of the clean-up, each one batch of at most ``LIMIT``
# lines. WARNING, ERROR and CRITICAL lines are kept for the longer time; every
# other level (INFO, DEBUG and the backend's VERBOSE) for the shorter one.
_DELETE_ORPHAN_LINES = (
    "DELETE FROM log_entries WHERE id IN (SELECT id FROM log_entries "
    "WHERE job_id = ? AND created_at < ? LIMIT ?)"
)
_DELETE_OLD_LINES = (
    "DELETE FROM log_entries WHERE id IN (SELECT id FROM log_entries "
    "WHERE created_at < ? AND level NOT IN ('WARNING', 'ERROR', 'CRITICAL') LIMIT ?)"
)
_DELETE_OLD_WARNING_LINES = (
    "DELETE FROM log_entries WHERE id IN (SELECT id FROM log_entries "
    "WHERE created_at < ? AND level IN ('WARNING', 'ERROR', 'CRITICAL') LIMIT ?)"
)
# The same rules, asked as look-ups for one line.
_FIND_ORPHAN_LINE = (
    "SELECT 1 FROM log_entries WHERE job_id IS NOT NULL AND created_at < ? "
    "AND job_id NOT IN (SELECT id FROM processing_jobs) LIMIT 1"
)
_FIND_OLD_LINE = (
    "SELECT 1 FROM log_entries WHERE created_at < ? AND level NOT IN ('WARNING', 'ERROR', 'CRITICAL') LIMIT 1"
)
_FIND_OLD_WARNING_LINE = (
    "SELECT 1 FROM log_entries WHERE created_at < ? AND level IN ('WARNING', 'ERROR', 'CRITICAL') LIMIT 1"
)


_new_job_parent: ContextVar[str | None] = ContextVar("new_job_parent", default=None)
"""The parent of the job row being made, set by `recording_child_of`."""

_ADDED_COLUMNS = (
    "parent_id",
    "pipeline_version",
    "library_version",
    "parameters",
    "camera_profile",
    "catalogs",
)
"""The text columns of ``processing_jobs`` that older databases lack."""

_INPUT_COLUMNS = _ADDED_COLUMNS[1:]
"""The columns that say what a job used."""

_JSON_COLUMNS = frozenset({"parameters", "camera_profile", "catalogs"})
"""The columns of `_INPUT_COLUMNS` stored as JSON text."""

# A job and every job under it. The ``?`` is the top job's id.
_FAMILY = (
    "WITH RECURSIVE family(id) AS (SELECT ? UNION SELECT j.id FROM processing_jobs j "
    "JOIN family f ON j.parent_id = f.id) "
)


@contextmanager
def recording_child_of(parent_id: str) -> Generator[None]:
    """Make the job rows added in this block children of another job.

    Parameters
    ----------
    parent_id : `str`
        The parent job's id.

    Yields
    ------
    None
        The block runs with the parent set.
    """
    token = _new_job_parent.set(parent_id)
    try:
        yield
    finally:
        _new_job_parent.reset(token)


def _columns(conn: sqlite3.Connection) -> set[str]:
    """Name the columns the job table has.

    Parameters
    ----------
    conn : `sqlite3.Connection`
        An open connection to the logs database.

    Returns
    -------
    names : `set` [`str`]
        The column names. Empty when there is no job table.
    """
    return {row[1] for row in conn.execute("PRAGMA table_info(processing_jobs)")}


def _top_level_only(conn: sqlite3.Connection) -> str:
    """Give the SQL condition that leaves child jobs out of a list.

    Parameters
    ----------
    conn : `sqlite3.Connection`
        An open connection to the logs database.

    Returns
    -------
    condition : `str`
        Text to add after a ``WHERE`` condition. Empty for an older database
        opened read-only, which has no child jobs.
    """
    return " AND parent_id IS NULL" if "parent_id" in _columns(conn) else ""


def _configured_retention_days() -> tuple[int, int]:
    """Read the two log retention ages from the settings.

    Returns
    -------
    retention_days : `int`
        Days to keep INFO and DEBUG lines (``[Logs] retention_days``).
    warning_retention_days : `int`
        Days to keep WARNING and ERROR lines
        (``[Logs] warning_retention_days``). For both, 0 keeps lines
        forever, and a value that is not a whole number of 0 or more gives
        the default.
    """
    from astrometricslib.foundation.config import get_configuration

    configuration = get_configuration()
    values = []
    for key, default in (
        ("retention_days", _DEFAULT_LOG_RETENTION_DAYS),
        ("warning_retention_days", _DEFAULT_WARNING_LOG_RETENTION_DAYS),
    ):
        raw = configuration.get_value("Logs", key, fallback=str(default))
        try:
            days = int(raw)
        except TypeError, ValueError:
            days = default
        values.append(days if days >= 0 else default)
    return values[0], values[1]


def _timestamp_text(moment: datetime) -> str:
    """Write a time the way ``log_entries.created_at`` stores it.

    Parameters
    ----------
    moment : `datetime`
        The local time to write.

    Returns
    -------
    text : `str`
        The time as ``YYYY-MM-DD HH:MM:SS.mmm``, so text comparison in SQL
        orders it the same as the stored times.
    """
    return moment.isoformat(sep=" ", timespec="milliseconds")


class JobStore:
    """Read and write job records and job log lines in the logs database.

    Attributes
    ----------
    db_path : `str`
        Filesystem path to the SQLite database backing this
        repository.
    """

    _claims_library = True
    """Whether writing through this store takes the library claim."""

    def __init__(self, db_path: str, read_only: bool = False) -> None:
        """Initialize the repository and ensure its tables exist.

        Parameters
        ----------
        db_path : `str`
            Path of the logs database file.
        read_only : `bool`, optional
            Open the database read-only and do not create tables. Use it
            for code that only looks at the records, so it can never
            change the database. The file must already exist. Defaults to
            `False`.
        """
        self.db_path = db_path
        self.read_only = read_only
        # The thread of the daily log clean-up this store started, if any.
        self._daily_prune_thread: threading.Thread | None = None
        if not read_only:
            self._init_db_once()

    def _init_db_once(self) -> None:
        """Set the database up the first time this process opens it.

        Later stores for the same file skip the setup. The lock makes threads
        that start together wait for the first one instead of racing it. The
        store that sets the database up also starts the daily log clean-up.
        """
        database_key = str(Path(self.db_path).resolve())
        with _SETUP_LOCK:
            if database_key in _SET_UP_DATABASES and Path(self.db_path).exists():
                return
            self._init_db()
            _SET_UP_DATABASES.add(database_key)
        self._start_daily_prune()

    def _start_daily_prune(self) -> None:
        """Start the log clean-up in a background thread if it is due.

        It is due when it has not run on this database in the last day and
        at least one line is past its keeping time, so a new or tidy
        database starts no thread. The run is claimed before the thread
        starts, so two programs that start together do not both run it. The
        thread keeps a job start or the backend start from waiting while
        many old lines are deleted. A store whose clean-up thread still runs
        starts no second one.
        """
        if self._daily_prune_thread is not None and self._daily_prune_thread.is_alive():
            return
        try:
            claimed = self._claim_daily_prune(datetime.now())
        except sqlite3.Error as exc:
            logger.warning("Could not check when the log clean-up last ran: %s", exc)
            return
        if not claimed:
            return
        self._daily_prune_thread = threading.Thread(
            target=self._run_daily_prune, daemon=True, name="LogRetentionThread"
        )
        self._daily_prune_thread.start()

    def _claim_daily_prune(self, now: datetime) -> bool:
        """Record a clean-up run now if one is due.

        A run is due when none ran in the last day and a line is past its
        keeping time.

        Parameters
        ----------
        now : `datetime`
            The current local time.

        Returns
        -------
        claimed : `bool`
            `True` if the run was recorded and should go ahead.
        """
        conn = self._connect()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT last_pruned_at FROM log_retention WHERE id = 1").fetchone()
            if row and row[0]:
                try:
                    last_run = datetime.fromisoformat(row[0])
                except ValueError:
                    last_run = None
                if last_run is not None and now - last_run < _DAILY_PRUNE_INTERVAL:
                    conn.execute("ROLLBACK")
                    return False
            if not self._has_lines_to_prune(conn, now):
                conn.execute("ROLLBACK")
                return False
            conn.execute(
                "INSERT INTO log_retention (id, last_pruned_at) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET last_pruned_at = excluded.last_pruned_at",
                (now.isoformat(),),
            )
            conn.execute("COMMIT")
            return True
        finally:
            conn.close()

    @staticmethod
    def _has_lines_to_prune(conn: sqlite3.Connection, now: datetime) -> bool:
        """Say whether any log line is past its keeping time.

        Parameters
        ----------
        conn : `sqlite3.Connection`
            An open connection to the logs database.
        now : `datetime`
            The current local time.

        Returns
        -------
        found : `bool`
            `True` if `_prune_log_entries` would delete at least one line.
        """
        retention_days, warning_retention_days = _configured_retention_days()
        if conn.execute(_FIND_ORPHAN_LINE, (_timestamp_text(now - _ORPHAN_LINE_GRACE),)).fetchone():
            return True
        for query, days in (
            (_FIND_OLD_LINE, retention_days),
            (_FIND_OLD_WARNING_LINE, warning_retention_days),
        ):
            if days > 0 and conn.execute(query, (_timestamp_text(now - timedelta(days=days)),)).fetchone():
                return True
        return False

    def _run_daily_prune(self) -> None:
        """Run the log clean-up; the body of the daily clean-up thread."""
        try:
            removed = self._prune_log_entries()
        except sqlite3.Error as exc:
            logger.warning("The daily log clean-up stopped early: %s", exc)
            return
        if removed:
            logger.info("Removed %s old log lines from %s.", removed, self.db_path)

    def _prune_log_entries(
        self,
        retention_days: int | None = None,
        warning_retention_days: int | None = None,
        batch_size: int = _LOG_PRUNE_BATCH_SIZE,
        now: datetime | None = None,
    ) -> int:
        """Delete log lines that are past their keeping time.

        Three kinds of line go, each in batches of ``batch_size`` with a
        commit after each batch, so a writer never waits long:

        - lines of a job that is no longer in the job list (older than an
          hour, so a line saved just before its job row is kept);
        - INFO, DEBUG and other lower lines older than ``retention_days``;
        - WARNING, ERROR and CRITICAL lines older than
          ``warning_retention_days``.

        Only ``log_entries`` changes. The job list and the provenance tables
        in the same file are never touched.

        Parameters
        ----------
        retention_days : `int`, optional
            Days to keep lower lines; 0 keeps them forever. Defaults to
            ``[Logs] retention_days`` (30).
        warning_retention_days : `int`, optional
            Days to keep warning and error lines; 0 keeps them forever.
            Defaults to ``[Logs] warning_retention_days`` (180).
        batch_size : `int`, optional
            Most lines deleted in one transaction. Defaults to 5,000.
        now : `datetime`, optional
            The local time the ages count back from. Defaults to now.

        Returns
        -------
        removed : `int`
            How many lines were deleted.

        Notes
        -----
        A database error (`sqlite3.Error`) reaches the caller. Batches
        deleted before it stay deleted.
        """
        if retention_days is None or warning_retention_days is None:
            configured_days, configured_warning_days = _configured_retention_days()
            if retention_days is None:
                retention_days = configured_days
            if warning_retention_days is None:
                warning_retention_days = configured_warning_days
        moment = now or datetime.now()
        removed = 0
        conn = self._connect()
        try:
            conn.isolation_level = None
            orphan_cutoff = _timestamp_text(moment - _ORPHAN_LINE_GRACE)
            orphan_job_ids = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT job_id FROM log_entries WHERE job_id IS NOT NULL "
                    "AND job_id NOT IN (SELECT id FROM processing_jobs)"
                ).fetchall()
            ]
            for job_id in orphan_job_ids:
                removed += self._delete_in_batches(
                    conn, _DELETE_ORPHAN_LINES, (job_id, orphan_cutoff), batch_size
                )
            if retention_days > 0:
                removed += self._delete_in_batches(
                    conn,
                    _DELETE_OLD_LINES,
                    (_timestamp_text(moment - timedelta(days=retention_days)),),
                    batch_size,
                )
            if warning_retention_days > 0:
                removed += self._delete_in_batches(
                    conn,
                    _DELETE_OLD_WARNING_LINES,
                    (_timestamp_text(moment - timedelta(days=warning_retention_days)),),
                    batch_size,
                )
        finally:
            conn.close()
        return removed

    @staticmethod
    def _delete_in_batches(
        conn: sqlite3.Connection, statement: str, parameters: tuple, batch_size: int
    ) -> int:
        """Run one of the clean-up deletes until it finds no more lines.

        Parameters
        ----------
        conn : `sqlite3.Connection`
            An open connection in autocommit mode, so each batch is its own
            transaction.
        statement : `str`
            One of the module's ``_DELETE_*`` statements. Its last ``?`` is
            the batch size.
        parameters : `tuple`
            The values for the statement's other ``?`` marks.
        batch_size : `int`
            Most lines deleted in one batch.

        Returns
        -------
        removed : `int`
            How many lines were deleted.
        """
        removed = 0
        while True:
            cursor = conn.execute(statement, (*parameters, batch_size))
            removed += cursor.rowcount
            if cursor.rowcount < batch_size:
                return removed

    def _connect(self, timeout: float = 30.0, for_write: bool = True) -> sqlite3.Connection:
        """Open a connection to astrometrics_log.db with WAL mode.

        Mirrors `connect_db` in `astrometricslib.foundation.storage`: WAL lets
        readers and writers proceed concurrently, and the busy timeout makes a
        concurrent writer retry briefly instead of immediately
        raising "database is locked" once multiple processes (not
        just threads within one process) write to this database at
        the same time.

        Parameters
        ----------
        timeout : `float`, optional
            Connection timeout in seconds.
        for_write : `bool`, optional
            `True` (the default) when the caller will change the database.
            That claims the library, and raises `LibraryInUseError` if
            another process holds it. A caller that only reads passes
            `False`: it takes no claim, and the database opens read-only
            while another process holds the library.

        Returns
        -------
        connection : `sqlite3.Connection`
            Open connection with WAL mode, normal synchronous mode,
            and a 30-second busy timeout configured.
        """
        if self.read_only or (not for_write and library_holder() is not None):
            conn = sqlite3.connect(
                f"{Path(self.db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=timeout
            )
            conn.execute("PRAGMA busy_timeout=30000;")
            return conn
        if for_write and self._claims_library:
            claim_library()
        conn = sqlite3.connect(self.db_path, timeout=timeout)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _init_db(self) -> None:
        """Create the job and log line tables if they are missing.

        Raises
        ------
        sqlite3.Error
            Re-raised after logging if the database cannot be set up.
        """
        try:
            conn = self._connect()
            # Take the write lock before reading the schema. A plain (deferred)
            # transaction reads first and upgrades later, and when another
            # program holds the lock SQLite refuses the upgrade at once rather
            # than waiting out the busy timeout.
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS processing_jobs (
                    id TEXT PRIMARY KEY,
                    target_id TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_current INTEGER DEFAULT 0,
                    progress_total INTEGER DEFAULT 0,
                    message TEXT,
                    log_file_path TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP,
                    input_metrics TEXT,
                    output_metrics TEXT,
                    owner_pid INTEGER,
                    owner_started_at TEXT
                )
            """)
            present = _columns(conn)
            for column in _ADDED_COLUMNS:
                if column not in present:
                    cursor.execute(f"ALTER TABLE processing_jobs ADD COLUMN {column} TEXT")
            cursor.execute("CREATE INDEX IF NOT EXISTS processing_jobs_parent ON processing_jobs(parent_id)")

            # Per-component / per-job log recording
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS log_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT,
                    component TEXT NOT NULL,
                    logger_name TEXT NOT NULL,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_entries_job_id ON log_entries(job_id, id)")
            # The log clean-up finds old lines by time.
            cursor.execute("CREATE INDEX IF NOT EXISTS log_entries_created_at ON log_entries(created_at)")
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS log_retention "
                "(id INTEGER PRIMARY KEY CHECK (id = 1), last_pruned_at TEXT)"
            )

            conn.execute("COMMIT")
            conn.close()
        except sqlite3.Error:
            logger.exception("Error initializing job database at %s", self.db_path)
            raise

    def upsert_job(self, job: ProcessingJob) -> None:
        """Insert or update a job record.

        Parameters
        ----------
        job : `ProcessingJob`
            Job record to insert (if `job.id` is new) or update (if
            `job.id` already exists in the processing_jobs table). A job
            stored as "cancelled" is final: a write that gives it any
            other status is ignored. Recording a new job also starts the
            daily log clean-up if it is due.

        Raises
        ------
        sqlite3.Error
            Re-raised after logging if the underlying SQLite
            operation fails.
        """
        try:
            conn = self._connect()
            cursor = conn.cursor()

            # Check if exists
            cursor.execute("SELECT id, status FROM processing_jobs WHERE id = ?", (job.id,))
            exists = cursor.fetchone()

            # A cancelled job is final: a late write from work that has not
            # noticed the cancel yet (a stage report, a progress line, the
            # end of the task) must not turn it back into a running job.
            if exists and exists[1] == "cancelled" and job.status != "cancelled":
                logger.debug("Ignored a '%s' write to cancelled job %s", job.status, job.id)
                conn.close()
                return

            now = datetime.now().isoformat()

            input_metrics_json = json.dumps(job.input_metrics) if job.input_metrics else None
            output_metrics_json = json.dumps(job.output_metrics) if job.output_metrics else None

            if exists:
                cursor.execute(
                    """
                    UPDATE processing_jobs SET
                        status = ?,
                        progress_current = ?,
                        progress_total = ?,
                        message = ?,
                        log_file_path = ?,
                        updated_at = ?,
                        completed_at = ?,
                        input_metrics = ?,
                        output_metrics = ?
                    WHERE id = ?
                """,
                    (
                        job.status,
                        job.progress_current,
                        job.progress_total,
                        job.message,
                        job.log_file_path,
                        now,
                        job.completed_at,
                        input_metrics_json,
                        output_metrics_json,
                        job.id,
                    ),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO processing_jobs (
                        id, target_id, job_type, status, progress_current,
                        progress_total, message, log_file_path, created_at, updated_at,
                        input_metrics, output_metrics, owner_pid, owner_started_at, parent_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        job.id,
                        job.target_id,
                        job.job_type,
                        job.status,
                        job.progress_current,
                        job.progress_total,
                        job.message,
                        job.log_file_path,
                        job.created_at or now,
                        now,
                        input_metrics_json,
                        output_metrics_json,
                        job.owner_pid,
                        job.owner_started_at,
                        _new_job_parent.get(),
                    ),
                )

            if job.status == "cancelled":
                # A cancelled job takes its unfinished child jobs with it.
                cursor.execute(
                    _FAMILY + "UPDATE processing_jobs SET status = 'cancelled', message = ?, "
                    "updated_at = ?, completed_at = ? WHERE id IN (SELECT id FROM family) "
                    "AND id != ? AND status IN ('started', 'running')",
                    (job.id, job.message, now, now, job.id),
                )

            conn.commit()
            conn.close()
        except sqlite3.Error:
            logger.exception("Error upserting job %s", job.id)
            raise
        if not exists:
            self._start_daily_prune()

    def get_job(self, job_id: str) -> ProcessingJob | None:
        """Retrieve a specific job by ID.

        Parameters
        ----------
        job_id : `str`
            Identifier of the job to retrieve.

        Returns
        -------
        job : `ProcessingJob` or `None`
            The matching job record, or `None` if no such job exists
            or the query fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,))
            row = cursor.fetchone()
            conn.close()

            if row:
                return self._row_to_job(row)
            return None
        except sqlite3.Error:
            logger.exception("Error retrieving job %s", job_id)
            return None

    def get_jobs_by_target(
        self,
        target_id: str,
        job_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[ProcessingJob]:
        """Retrieve all jobs for a specific target, sorted by newest first.

        Parameters
        ----------
        target_id : `str`
            Identifier of the target to filter jobs by.
        job_type : `str`, optional
            If given, restrict results to jobs of this type. Default
            `None` (no filter).
        status : `str`, optional
            If given, restrict results to jobs with this status.
            Default `None` (no filter).
        limit : `int`, optional
            Maximum number of jobs to return, default 50.

        Returns
        -------
        jobs : `list` of `ProcessingJob`
            Matching jobs ordered by creation time, newest first. An
            empty list is returned if the query fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            query = "SELECT * FROM processing_jobs WHERE target_id = ?" + _top_level_only(conn)
            params = [target_id]

            if job_type:
                query += " AND job_type = ?"
                params.append(job_type)

            if status:
                query += " AND status = ?"
                params.append(status)

            query += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            conn.close()

            return [self._row_to_job(row) for row in rows]
        except sqlite3.Error:
            logger.exception("Error retrieving jobs for target %s", target_id)
            return []

    def delete_job(self, job_id: str) -> bool:
        """Delete a job entry and its log lines from the database.

        Its child jobs and their lines are deleted with it.

        The job row and its lines go in one transaction, so a job is never
        left without lines that it had or lines without their job.

        Parameters
        ----------
        job_id : `str`
            Identifier of the job to delete.

        Returns
        -------
        was_deleted : `bool`
            `True` if a row was deleted, `False` if no matching row
            was found or the operation failed.

        Notes
        -----
        Implements persistent job history tracking.
        """
        try:
            conn = self._connect()
            cursor = conn.cursor()
            family = [row[0] for row in cursor.execute(_FAMILY + "SELECT id FROM family", (job_id,))]
            cursor.execute("DELETE FROM processing_jobs WHERE id = ?", (job_id,))
            deleted = cursor.rowcount > 0
            for member in family:
                cursor.execute("DELETE FROM processing_jobs WHERE id = ?", (member,))
                cursor.execute("DELETE FROM log_entries WHERE job_id = ?", (member,))
            conn.commit()
            conn.close()
            return deleted
        except sqlite3.Error:
            logger.exception("Error deleting job %s", job_id)
            return False

    def get_jobs_older_than(self, days: int) -> list[ProcessingJob]:
        """Retrieve all jobs older than the specified number of days.

        Parameters
        ----------
        days : `int`
            Age threshold in days; jobs created before "now - days"
            are returned.

        Returns
        -------
        jobs : `list` of `ProcessingJob`
            Matching jobs. An empty list is returned if the query
            fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Using SQLite's datetime functions to compare
            cursor.execute(
                """
                SELECT * FROM processing_jobs
                WHERE created_at < datetime('now', ?)
            """,
                (f"-{days} days",),
            )

            rows = cursor.fetchall()
            conn.close()

            return [self._row_to_job(row) for row in rows]
        except sqlite3.Error:
            logger.exception("Error retrieving old jobs")
            return []

    def get_recent_jobs(self, limit: int = 50, job_type: str | None = None) -> list[ProcessingJob]:
        """Retrieve the most recent jobs across all targets.

        Parameters
        ----------
        limit : `int`, optional
            Maximum number of jobs to return, default 50.
        job_type : `str`, optional
            If given, restrict results to jobs of this type. Default
            `None` (no filter).

        Returns
        -------
        jobs : `list` of `ProcessingJob`
            Matching jobs ordered by creation time, newest first. An
            empty list is returned if the query fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            query = "SELECT * FROM processing_jobs WHERE 1" + _top_level_only(conn)
            params = []

            if job_type:
                query += " AND job_type = ?"
                params.append(job_type)

            query += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            conn.close()

            return [self._row_to_job(row) for row in rows]
        except sqlite3.Error:
            logger.exception("Error retrieving recent jobs")
            return []

    def _row_to_job(self, row: sqlite3.Row) -> ProcessingJob:
        """Convert a database row to a ProcessingJob pydantic model.

        Returns
        -------
        job : `ProcessingJob`
            Pydantic model constructed from `row`.
        """
        input_metrics = {}
        output_metrics = {}
        if "input_metrics" in row.keys() and row["input_metrics"]:
            try:
                input_metrics = json.loads(row["input_metrics"])
            except TypeError, ValueError:
                input_metrics = {}
        if "output_metrics" in row.keys() and row["output_metrics"]:
            try:
                output_metrics = json.loads(row["output_metrics"])
            except TypeError, ValueError:
                output_metrics = {}

        return ProcessingJob(
            id=row["id"],
            target_id=row["target_id"],
            job_type=row["job_type"],
            status=row["status"],
            progress_current=row["progress_current"],
            progress_total=row["progress_total"],
            message=row["message"],
            log_file_path=row["log_file_path"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            input_metrics=input_metrics,
            output_metrics=output_metrics,
            owner_pid=row["owner_pid"],
            owner_started_at=row["owner_started_at"],
        )

    def interrupt_orphaned_jobs(
        self,
        is_process_alive: Callable[[int, str], bool],
        stale_after_minutes: int = 60,
    ) -> list[ProcessingJob]:
        """Close the jobs that a program left open when it ended.

        A job is closed by the code that runs it. If that program is killed or
        crashes, the job stays "started" or "running" forever. This finds those
        jobs and marks them "interrupted". Two kinds are found:

        - A job whose owner program (number and start time) no longer runs.
        - A job recorded before owners were kept, which has not been updated
          for `stale_after_minutes`. Nothing says who owns it, so only age
          can.

        A job owned by a program that still runs is never touched, even when
        that program is a different one, such as the backend while the MCP
        server runs this.

        Parameters
        ----------
        is_process_alive : `Callable`
            Given a program's number and start time, says if it still runs.
        stale_after_minutes : `int`, optional
            Minutes without an update after which a job with no recorded owner
            counts as left behind. Defaults to 60.

        Returns
        -------
        interrupted : `list` [`ProcessingJob`]
            The jobs that were closed, as they were before.
        """
        interrupted: list[ProcessingJob] = []
        try:
            conn = self._connect()
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM processing_jobs WHERE status IN ('started', 'running')")
            open_jobs = [self._row_to_job(row) for row in cursor.fetchall()]
            now = datetime.now()
            for job in open_jobs:
                if job.owner_pid is not None and job.owner_started_at is not None:
                    orphaned = not is_process_alive(job.owner_pid, job.owner_started_at)
                else:
                    last_update = datetime.fromisoformat(job.updated_at) if job.updated_at else None
                    orphaned = (
                        last_update is not None
                        and (now - last_update).total_seconds() > stale_after_minutes * 60
                    )
                if not orphaned:
                    continue
                cursor.execute(
                    "UPDATE processing_jobs SET status = 'interrupted', message = ?, "
                    "updated_at = ?, completed_at = ? WHERE id = ? AND status IN ('started', 'running')",
                    (
                        "The program running this job ended before it finished.",
                        now.isoformat(),
                        now.isoformat(),
                        job.id,
                    ),
                )
                if cursor.rowcount:
                    interrupted.append(job)
            conn.commit()
            conn.close()
        except sqlite3.Error:
            logger.exception("Could not close interrupted jobs")
        return interrupted

    def add_log_entry(
        self,
        component: str,
        logger_name: str,
        level: str,
        message: str,
        job_id: str | None = None,
    ) -> None:
        """Record a single emitted log record.

        Called from DbLogHandler.emit(), which runs inside the logging
        framework itself. Failures here must stay silent (no logger.error
        call) to avoid feeding a new log record back into this same handler
        and recursing.

        Parameters
        ----------
        component : `str`
            Top-level component name the log record originated from.
        logger_name : `str`
            Full dotted name of the originating logger.
        level : `str`
            Log level name (e.g. "INFO", "ERROR").
        message : `str`
            Formatted log message text.
        job_id : `str`, optional
            Processing job this entry is scoped to, default `None`
            for general/unscoped log entries.
        """
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO log_entries (job_id, component, logger_name, level, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    component,
                    logger_name,
                    level,
                    message,
                    datetime.now().isoformat(sep=" ", timespec="milliseconds"),
                ),
            )
            conn.commit()
            conn.close()
        except sqlite3.Error as exc:
            logger.debug("Error recording a job log line: %s", exc)

    def get_log_entries_for_job(self, job_id: str) -> list[dict]:
        """Retrieve all recorded log entries for a job, oldest first.

        Parameters
        ----------
        job_id : `str`
            Identifier of the job to retrieve log entries for.

        Returns
        -------
        entries : `list` of `dict`
            Log entry rows for the job, ordered oldest first. An
            empty list is returned if the query fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM log_entries WHERE job_id = ? ORDER BY id ASC", (job_id,))
            rows = cursor.fetchall()
            conn.close()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            logger.exception("Error retrieving log entries for job %s", job_id)
            return []

    def query_jobs(
        self,
        target_id: str | None = None,
        job_type: str | None = None,
        status: str | None = None,
        active_only: bool = False,
        limit: int = 50,
        offset: int = 0,
        before: str | None = None,
    ) -> list[ProcessingJob]:
        """Find jobs by target, type and status, newest first.

        Parameters
        ----------
        target_id : `str`, optional
            Only jobs for this target.
        job_type : `str`, optional
            Only jobs of this type, such as ``"stacking"``.
        status : `str`, optional
            Only jobs with this status.
        active_only : `bool`, optional
            Only jobs that are still running (status ``started`` or
            ``running``). Defaults to `False`.
        limit : `int`, optional
            Most jobs to return. Defaults to 50.
        offset : `int`, optional
            How many of the newest matching jobs to skip. Defaults to 0.
        before : `str`, optional
            Only jobs created strictly before this ISO time, so a caller can
            page back through the history. Defaults to `None` (no cutoff).

        Returns
        -------
        jobs : `list` of `ProcessingJob`
            Matching jobs, newest first. Empty if the query fails.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM processing_jobs WHERE (? IS NULL OR target_id = ?) "
                "AND (? IS NULL OR job_type = ?) AND (? IS NULL OR status = ?) "
                "AND (? = 0 OR status IN ('started', 'running')) AND (? IS NULL OR created_at < ?) "
                f"{_top_level_only(conn)} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (
                    target_id,
                    target_id,
                    job_type,
                    job_type,
                    status,
                    status,
                    int(active_only),
                    before,
                    before,
                    limit,
                    offset,
                ),
            ).fetchall()
            conn.close()
            return [self._row_to_job(row) for row in rows]
        except sqlite3.Error:
            logger.exception("Error querying jobs")
            return []

    def count_jobs(
        self,
        target_id: str | None = None,
        job_type: str | None = None,
        status: str | None = None,
        active_only: bool = False,
        before: str | None = None,
    ) -> int:
        """Count the jobs `query_jobs` would find with the same filters.

        Parameters
        ----------
        target_id : `str`, optional
            Only jobs for this target.
        job_type : `str`, optional
            Only jobs of this type.
        status : `str`, optional
            Only jobs with this status.
        active_only : `bool`, optional
            Only jobs that are still running. Defaults to `False`.
        before : `str`, optional
            Only jobs created strictly before this ISO time.

        Returns
        -------
        count : `int`
            How many jobs match. 0 if the count fails.
        """
        try:
            conn = self._connect(for_write=False)
            count = conn.execute(
                "SELECT COUNT(*) FROM processing_jobs WHERE (? IS NULL OR target_id = ?) "
                "AND (? IS NULL OR job_type = ?) AND (? IS NULL OR status = ?) "
                "AND (? = 0 OR status IN ('started', 'running')) AND (? IS NULL OR created_at < ?)"
                + _top_level_only(conn),
                (target_id, target_id, job_type, job_type, status, status, int(active_only), before, before),
            ).fetchone()[0]
            conn.close()
            return int(count)
        except sqlite3.Error:
            logger.exception("Error counting jobs")
            return 0

    def get_recent_log_entries_for_job(self, job_id: str, limit: int = 50) -> tuple[list[dict], int]:
        """Read the last few log entries of a job without loading them all.

        Parameters
        ----------
        job_id : `str`
            Identifier of the job.
        limit : `int`, optional
            Most entries to return. Defaults to 50.

        Returns
        -------
        entries : `list` of `dict`
            The last ``limit`` entries, oldest first.
        total : `int`
            How many entries the job has in all.
        """
        try:
            conn = self._connect(for_write=False)
            conn.row_factory = sqlite3.Row
            total = conn.execute("SELECT COUNT(*) FROM log_entries WHERE job_id = ?", (job_id,)).fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM log_entries WHERE job_id = ? ORDER BY id DESC LIMIT ?", (job_id, limit)
            ).fetchall()
            conn.close()
            return [dict(row) for row in reversed(rows)], total
        except sqlite3.Error:
            logger.exception("Error reading recent log entries for job %s", job_id)
            return [], 0


def _read_rows(db_path: str, columns: tuple[str, ...], condition: str, values: tuple) -> list[sqlite3.Row]:
    """Read some columns of some job rows, without changing the database.

    Parameters
    ----------
    db_path : `str`
        The logs database.
    columns : `tuple` [`str`, ...]
        The columns wanted. One the database lacks is left out of the rows.
    condition : `str`
        The ``WHERE`` condition.
    values : `tuple`
        The values of its ``?`` marks.

    Returns
    -------
    rows : `list` [`sqlite3.Row`]
        The rows. Empty when there is no database, or it lacks a column the
        condition needs.

    Notes
    -----
    A database that cannot be read raises `sqlite3.Error`.
    """
    if not Path(db_path).is_file():
        return []
    conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
    try:
        conn.row_factory = sqlite3.Row
        present = _columns(conn)
        if "parent_id" not in present:
            return []
        wanted = ", ".join(column for column in columns if column in present)
        return conn.execute(f"SELECT {wanted} FROM processing_jobs WHERE {condition}", values).fetchall()
    finally:
        conn.close()


def write_job_inputs(db_path: str, job_id: str, inputs: dict[str, Any]) -> None:
    """Store what a job used on its row.

    Parameters
    ----------
    db_path : `str`
        The logs database, already set up by a `JobStore`.
    job_id : `str`
        The job.
    inputs : `dict` [`str`, `Any`]
        Values keyed by ``pipeline_version``, ``library_version``,
        ``parameters``, ``camera_profile`` and ``catalogs``. Keys left out,
        and `None` values, are not stored.

    Notes
    -----
    A row that cannot be written raises `sqlite3.Error`.
    """
    names = [name for name in _INPUT_COLUMNS if inputs.get(name) is not None]
    if not names:
        return
    stored = [json.dumps(inputs[name]) if name in _JSON_COLUMNS else str(inputs[name]) for name in names]
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        with conn:
            assignments = ", ".join(f"{name} = ?" for name in names)
            conn.execute(f"UPDATE processing_jobs SET {assignments} WHERE id = ?", (*stored, job_id))
    finally:
        conn.close()


def read_job_inputs(db_path: str, job_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Read what some jobs used.

    Parameters
    ----------
    db_path : `str`
        The logs database.
    job_ids : `~collections.abc.Iterable` [`str`]
        The jobs.

    Returns
    -------
    inputs : `dict` [`str`, `dict`]
        For each job that stored something, its values keyed as in
        `write_job_inputs`.
    """
    ids = json.dumps(list(job_ids))
    rows = _read_rows(db_path, ("id", *_INPUT_COLUMNS), "id IN (SELECT value FROM json_each(?))", (ids,))
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        values = {
            name: json.loads(row[name]) if name in _JSON_COLUMNS else row[name]
            for name in row.keys()
            if name != "id" and row[name] is not None
        }
        if values:
            found[row["id"]] = values
    return found


def child_job_ids(db_path: str, job_id: str) -> list[str]:
    """List the jobs made inside a job, at any depth.

    Parameters
    ----------
    db_path : `str`
        The logs database.
    job_id : `str`
        The outer job.

    Returns
    -------
    ids : `list` [`str`]
        The child jobs' ids, oldest first.
    """
    parents = read_job_parents(db_path)
    family = {job_id}
    ids = []
    for child, parent in parents.items():
        if parent in family:
            family.add(child)
            ids.append(child)
    return ids


def read_job_parents(db_path: str) -> dict[str, str]:
    """Read which job each child job was made in.

    Parameters
    ----------
    db_path : `str`
        The logs database.

    Returns
    -------
    parents : `dict` [`str`, `str`]
        Parent id keyed by child id, oldest child first.
    """
    rows = _read_rows(db_path, ("id", "parent_id"), "parent_id IS NOT NULL ORDER BY rowid", ())
    return {row["id"]: row["parent_id"] for row in rows}


def read_picture_jobs(db_path: str) -> dict[str, list[str]]:
    """Read which jobs made the picture of each stacking run.

    An outer job (the app's Stack button) stacks a target and then makes its
    picture, as two child jobs. The picture's job belongs to the stacking job
    before it: the same outer job and target, with no other stacking job
    between them.

    Parameters
    ----------
    db_path : `str`
        The logs database.

    Returns
    -------
    pictures : `dict` [`str`, `list` [`str`]]
        The ids of the ``preview`` jobs, keyed by their stacking job.
    """
    condition = "parent_id IS NOT NULL AND job_type IN ('stacking', 'preview') ORDER BY rowid"
    pictures: dict[str, list[str]] = {}
    latest: dict[tuple[str, str], str] = {}
    for row in _read_rows(db_path, ("id", "parent_id", "target_id", "job_type"), condition, ()):
        run = (row["parent_id"], row["target_id"])
        if row["job_type"] == "stacking":
            latest[run] = row["id"]
        elif run in latest:
            pictures.setdefault(latest[run], []).append(row["id"])
    return pictures


def has_open_job(db_path: str, target_id: str, job_type: str) -> bool:
    """Say whether an unfinished job of a kind exists, child jobs included.

    Parameters
    ----------
    db_path : `str`
        The logs database.
    target_id : `str`
        The target.
    job_type : `str`
        The kind of job.

    Returns
    -------
    found : `bool`
        `True` when such a job is ``started`` or ``running``.
    """
    condition = "target_id = ? AND job_type = ? AND status IN ('started', 'running')"
    return bool(_read_rows(db_path, ("id",), condition, (target_id, job_type)))


class DbLogHandler(logging.Handler):
    """Logging handler that records emitted records into log_entries.

    Bind a job_id to scope all records emitted through this handler
    instance to a specific processing job; leave it None for
    general/unscoped logs. Safe to call from any thread: each
    emit() opens and closes its own sqlite3 connection through the
    `JobStore`.

    Attributes
    ----------
    job_id : `str`, optional
        Processing job this handler's records are scoped to, or
        `None` for general/unscoped logs.
    """

    def __init__(self, job_store: JobStore, job_id: str | None = None) -> None:
        """Initialize the handler.

        Parameters
        ----------
        job_store : `JobStore`
            Where emitted log records are written.
        job_id : `str`, optional
            Processing job to scope records to, default `None` for
            general/unscoped logs.
        """
        super().__init__()
        self._job_store = job_store
        self.job_id = job_id

    def emit(self, record: logging.LogRecord) -> None:
        """Write a log record through the bound `JobStore`.

        Parameters
        ----------
        record : `logging.LogRecord`
            The log record emitted by the logging framework.
        """
        try:
            component = record.name.split(".")[0] if record.name else "root"
            self._job_store.add_log_entry(
                component=component,
                logger_name=record.name,
                level=record.levelname,
                message=self.format(record),
                job_id=self.job_id,
            )
        except TypeError, ValueError, KeyError:
            # The message could not be formatted. Let the logging system
            # report it in its usual way.
            self.handleError(record)


class JobRecordStore(JobStore):
    """The store a running job writes its own row and log lines through.

    A record of work is not part of the library, so writing it claims nothing:
    a lookup listed as a job must not keep the library from the app. What the
    job writes to the library claims it where it is written.
    """

    _claims_library = False
