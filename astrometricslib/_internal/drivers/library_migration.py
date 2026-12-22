"""The one-time move of the library database from layout version 4 to 5.

What changes (issue #214):

- ``stacks`` gets a ``job_id`` column (and an index on it): the job that
  made each stacked image.
- The column is filled from what the library already knows. First the
  stack's own stacking summary names the job (``provenanceActivityId``). If
  it does not, the newest stacking quality row of that stack's file does. The
  job must also still be in the job list; a stack whose job is gone, or that
  nothing names, keeps an empty ``job_id``.
- ``stacks`` also gets ``mid_exposure_timestamp``, the exposure-weighted
  middle of the stacked frames' exposures (issue #237). The frames are the
  ones the library recorded as members of the stack, by the
  ``stacking.frame_weight`` rows of the run that made it. It is left empty
  unless those rows name exactly as many frames as that run stacked and each
  frame's start time is in the library. It is never worked out from all of
  the target's frames.
- Nothing else changes.

The move is never made when the library opens. `migrate_library` is called by
`astrometricslib/scripts/migrate_library.py`, which only reports what it
would do unless told to apply it.

How an apply is made safe:

1. The library is claimed, and the database is switched out of write-ahead
   logging, which SQLite refuses while another program has the file open.
   A write lock is taken.
2. The database is copied to the local backup folder
   (``~/.cache/astrometrics/backup`` on Linux; never uploaded).
3. Every change, and the new layout version, is made in one transaction. Row
   counts and SQLite's own check are read before it is committed.

Any failure before the commit rolls everything back. A database that is not
in layout version 4 is refused, so running the move twice does nothing the
second time.

A later layout change edits this module: `SOURCE_LAYOUT_VERSION`,
`plan_migration` and `_apply_changes`.
"""

import json
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import quote

from astrometricslib._internal.drivers.library_tables import (
    LIBRARY_SCHEMA_VERSION,
    LibrarySchemaError,
    forget_checked_databases,
    library_schema_version,
    table_row_counts,
)
from astrometricslib._internal.drivers.local_database import backup_database_into_folder
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage.data_versions import TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.process_locks import claim_library
from astrometricslib.utilities.frame_identity import frame_subject_id, mid_exposure_timestamp

__all__ = [
    "MigrationPlan",
    "MigrationReport",
    "migrate_library",
    "plan_migration",
]

logger = logging.getLogger(__name__)

SOURCE_LAYOUT_VERSION = 4
"""The layout version this move starts from."""

_STACK_MADE_METRIC = "stacking.frames_stacked_count"
"""A quality row that only the run which made a stack writes on that stack.
Later measurements of a stack (its noise, its preview) have their own jobs
and must not be taken for the job that made it."""

_MEMBER_METRIC = "stacking.frame_weight"
"""The quality row a stacking run writes for each frame it put in a stack."""


@dataclass
class MigrationPlan:
    """What the move would do, worked out from the version 4 database.

    Attributes
    ----------
    stack_job_ids : `dict` [`int`, `str`]
        The job id each stack gets, by the stack's row key. Stacks that keep
        an empty job id are left out.
    stack_times : `dict` [`int`, `float`]
        The mid-exposure time each stack gets, by the stack's row key. Stacks
        whose frames are not known are left out.
    stack_count : `int`
        The stacks in the library.
    from_summary_count : `int`
        Stacks filled from their own stacking summary.
    from_quality_count : `int`
        Stacks filled from their stacking quality rows.
    job_gone_count : `int`
        Stacks that name a job which is no longer in the job list.
    unknown_count : `int`
        Stacks for which the library records no job.
    job_list_found : `bool`
        `False` when there is no job database, so every job counts as gone.
    kept_counts : `dict` [`str`, `int`]
        The row count of each table, which the move does not change.
    """

    stack_job_ids: dict[int, str] = field(default_factory=dict)
    stack_times: dict[int, float] = field(default_factory=dict)
    stack_count: int = 0
    from_summary_count: int = 0
    from_quality_count: int = 0
    job_gone_count: int = 0
    unknown_count: int = 0
    job_list_found: bool = True
    kept_counts: dict[str, int] = field(default_factory=dict)


@dataclass
class MigrationReport:
    """The result of `migrate_library`.

    Attributes
    ----------
    plan : `MigrationPlan`
        What was (or would be) done.
    applied : `bool`
        `True` when the library was changed; `False` for a dry run.
    backup_folder : `str` or `None`
        The folder that holds the database backup, after an apply.
    """

    plan: MigrationPlan
    applied: bool = False
    backup_folder: str | None = None


def _open_read_only(database_path: str) -> sqlite3.Connection:
    """Open a database for reading only.

    Parameters
    ----------
    database_path : `str`
        The database file.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection.
    """
    return sqlite3.connect(f"file:{quote(database_path)}?mode=ro", uri=True, timeout=30.0)


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    """Say whether a database has a table.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    table : `str`
        The table's name.

    Returns
    -------
    found : `bool`
        `True` when the table exists.
    """
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def _require_source_version(connection: sqlite3.Connection, database_path: str) -> None:
    """Refuse a database that is not in layout version 4.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    database_path : `str`
        The database file, for the message.

    Raises
    ------
    LibrarySchemaError
        If the database is in another layout (version 5 means the move was
        already made).
    """
    version = library_schema_version(connection)
    if version != SOURCE_LAYOUT_VERSION:
        raise LibrarySchemaError(
            f"The library database {database_path} uses storage layout version {version}; the move to "
            f"version {LIBRARY_SCHEMA_VERSION} needs version {SOURCE_LAYOUT_VERSION}.",
            details={"database": database_path, "version": version},
        )


def _known_job_ids(log_database_path: str) -> set[str] | None:
    """Read the ids of the jobs still in the job list.

    Parameters
    ----------
    log_database_path : `str`
        The database that holds the job list (``astrometrics_log.db``).

    Returns
    -------
    job_ids : `set` [`str`] or `None`
        The ids, or `None` when there is no job list to read.
    """
    if not os.path.isfile(log_database_path):
        return None
    connection = _open_read_only(log_database_path)
    try:
        if not _has_table(connection, "processing_jobs"):
            return None
        return {str(row[0]) for row in connection.execute("SELECT id FROM processing_jobs")}
    finally:
        connection.close()


def _summary_job_id(quality_json: str) -> str:
    """Read the job a stack's stacking summary names.

    Parameters
    ----------
    quality_json : `str`
        The stack's stored quality summaries.

    Returns
    -------
    job_id : `str`
        The job id, or ``""`` when the summary names none.
    """
    try:
        stacking = json.loads(quality_json).get("stacking") or {}
    except ValueError, AttributeError:
        return ""
    return str(stacking.get("provenanceActivityId") or "")


def _summary_frame_count(quality_json: str) -> float | None:
    """Read how many frames a stack's stacking summary says it holds.

    Parameters
    ----------
    quality_json : `str`
        The stack's stored quality summaries.

    Returns
    -------
    count : `float` or `None`
        The number, or `None` when there is no stacking summary.
    """
    try:
        return json.loads(quality_json)["stacking"]["stackingMetrics"]["framesStacked"]
    except ValueError, KeyError, TypeError:
        return None


def _making_run(
    connection: sqlite3.Connection, subject_id: str, summary_job_id: str
) -> tuple[str, str, float | None] | None:
    """Find the quality rows of the run that made a stack.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the library database.
    subject_id : `str`
        The stack's quality subject, ``<target id>/<file name>``.
    summary_job_id : `str`
        The job the stack's summary names, or ``""``. When it is given, only
        that run's rows count; otherwise the newest rows do.

    Returns
    -------
    run : `tuple` [`str`, `str`, `float` or `None`] or `None`
        The run id, the job id (``""`` when none) and the number of frames
        stacked, or `None` when there are no such rows.
    """
    if not _has_table(connection, "quality_measurements"):
        return None
    row = connection.execute(
        "SELECT run_id, job_id, value FROM quality_measurements WHERE subject_id = ? "
        "AND subject_level = 'stack' AND metric = ? AND (? = '' OR run_id = ?) "
        "ORDER BY measured_at DESC, row_id DESC LIMIT 1",
        (subject_id, _STACK_MADE_METRIC, summary_job_id, summary_job_id),
    ).fetchone()
    return (str(row[0]), str(row[1] or ""), row[2]) if row else None


def _stack_time(
    connection: sqlite3.Connection, run_id: str, frame_count: float, stack: sqlite3.Row
) -> float | None:
    """Work out when the frames of a stack were taken.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the library database.
    run_id : `str`
        The run that made the stack.
    frame_count : `float`
        How many frames that run says it stacked.
    stack : `sqlite3.Row`
        The stack's row, with its target's id.

    Returns
    -------
    timestamp : `float` or `None`
        The exposure-weighted middle of the member frames' exposures, or
        `None` when the library does not know all of them.
    """
    members = {
        str(row[0])
        for row in connection.execute(
            "SELECT subject_id FROM quality_measurements WHERE run_id = ? AND subject_level = 'frame' "
            "AND metric = ?",
            (run_id, _MEMBER_METRIC),
        )
    }
    # One job can make several stacks, so the camera and filter narrow its
    # frames to this stack's.
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    frames = [
        (row["timestamp"], row["exposure_s"])
        for row in cursor.execute(
            "SELECT path, filter, camera, timestamp, exposure_s FROM frames WHERE target_key = ?",
            (stack["target_key"],),
        )
        if row["camera"] == stack["camera"]
        and (not stack["filter"] or row["filter"] == stack["filter"])
        and frame_subject_id(row["path"], stack["target_id"]) in members
    ]
    if len(frames) != frame_count:
        return None
    return mid_exposure_timestamp(frames)


def plan_migration(connection: sqlite3.Connection, log_database_path: str) -> MigrationPlan:
    """Work out the job id and time of every stack.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 4 database (read-only is enough).
    log_database_path : `str`
        The database that holds the job list.

    Returns
    -------
    plan : `MigrationPlan`
        The job ids, the times and the counts.
    """
    known_jobs = _known_job_ids(log_database_path)
    plan = MigrationPlan(kept_counts=table_row_counts(connection), job_list_found=known_jobs is not None)
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        "SELECT s.*, t.id AS target_id FROM stacks s JOIN targets t USING (target_key) ORDER BY s.stack_key"
    ).fetchall()
    plan.stack_count = len(rows)
    for stack in rows:
        stack_key = int(stack["stack_key"])
        summary_job_id = _summary_job_id(stack["quality_json"])
        subject_id = f"{stack['target_id']}/{os.path.basename(stack['stacked_image'])}"
        run = _making_run(connection, subject_id, summary_job_id) if stack["stacked_image"] else None
        # Rows that count another number of frames than the stack's summary
        # belong to an older stack.
        summary_count = _summary_frame_count(stack["quality_json"])
        if run is not None and run[2] is not None and summary_count in (None, run[2]):
            time = _stack_time(connection, run[0], run[2], stack)
            if time is not None:
                plan.stack_times[stack_key] = time
        job_id = summary_job_id or (run[1] if run else "")
        from_summary = bool(summary_job_id)
        if not job_id:
            plan.unknown_count += 1
        elif job_id not in (known_jobs or set()):
            plan.job_gone_count += 1
        else:
            plan.stack_job_ids[stack_key] = job_id
            if from_summary:
                plan.from_summary_count += 1
            else:
                plan.from_quality_count += 1
    return plan


def _apply_changes(connection: sqlite3.Connection, plan: MigrationPlan) -> None:
    """Make every change of the move inside the open transaction.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the move.
    plan : `MigrationPlan`
        The plan read from this database.
    """
    connection.execute("ALTER TABLE stacks ADD COLUMN job_id TEXT NOT NULL DEFAULT ''")
    connection.execute("CREATE INDEX stacks_job_id ON stacks(job_id)")
    connection.execute("ALTER TABLE stacks ADD COLUMN mid_exposure_timestamp REAL")
    connection.executemany(
        "UPDATE stacks SET mid_exposure_timestamp = ? WHERE stack_key = ?",
        [(time, stack_key) for stack_key, time in plan.stack_times.items()],
    )
    connection.executemany(
        "UPDATE stacks SET job_id = ? WHERE stack_key = ?",
        [(job_id, stack_key) for stack_key, job_id in plan.stack_job_ids.items()],
    )
    connection.execute("DELETE FROM library_schema")
    connection.execute("INSERT INTO library_schema (version) VALUES (?)", (LIBRARY_SCHEMA_VERSION,))
    bump_data_version(connection, TARGETS_KIND)


def _check_result(connection: sqlite3.Connection, plan: MigrationPlan) -> None:
    """Check the changed database before the move is committed.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The connection whose transaction holds the move.
    plan : `MigrationPlan`
        The plan that was applied.

    Raises
    ------
    StorageError
        If a table's row count changed, or SQLite's own check fails.
    """
    after = table_row_counts(connection)
    problems = [
        f"{name}: expected {count} rows, found {after.get(name)}"
        for name, count in plan.kept_counts.items()
        if name not in ("data_versions", "library_schema") and after.get(name) != count
    ]
    result = [row[0] for row in connection.execute("PRAGMA quick_check").fetchall()]
    if result != ["ok"]:
        problems.append(f"SQLite's check failed: {result[:3]}")
    if problems:
        raise StorageError(
            "The changed library does not hold what the plan says: " + "; ".join(problems),
            details={"problems": problems},
        )


def migrate_library(
    database_path: str, log_database_path: str, *, apply: bool = False, backup_root: str | None = None
) -> MigrationReport:
    """Report, or make, the move to storage layout version 5.

    Parameters
    ----------
    database_path : `str`
        The library database (``astrometrics.db``).
    log_database_path : `str`
        The database that holds the job list (``astrometrics_log.db``). It is
        only read.
    apply : `bool`, optional
        Make the move. Without it the call only works out the plan.
    backup_root : `str`, optional
        The folder to back up into. The local backup folder when omitted.

    Returns
    -------
    report : `MigrationReport`
        The plan, and after an apply the backup folder.

    Raises
    ------
    StorageError
        If another program has the library open, the backup or a check
        fails. The library is left as it was. A database that is not in
        layout version 4 (one already moved, for example) raises a
        `LibrarySchemaError`.
    """
    if not os.path.exists(database_path):
        raise StorageError(
            f"There is no library database at {database_path}.", details={"database": database_path}
        )
    if not apply:
        connection = _open_read_only(database_path)
        try:
            _require_source_version(connection, database_path)
            return MigrationReport(plan=plan_migration(connection, log_database_path))
        finally:
            connection.close()

    # Claim before the first change, so a refused move leaves all as it was.
    claim_library()
    connection = sqlite3.connect(database_path, timeout=10.0)
    connection.isolation_level = None
    try:
        try:
            mode = str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower()
        except sqlite3.OperationalError:
            mode = "locked"
        if mode != "delete":
            raise StorageError(
                f"Another program has the library database {database_path} open. Stop the app and the "
                "scripts that use it, then try again.",
                details={"database": database_path, "journal_mode": mode},
            )
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            raise StorageError(
                f"Another program is writing to the library database {database_path}. Stop it and try again.",
                details={"database": database_path},
            ) from error
        _require_source_version(connection, database_path)
        plan = plan_migration(connection, log_database_path)
        report = MigrationReport(plan=plan, applied=True)
        report.backup_folder = backup_database_into_folder(database_path, backup_root, "library-v5")
        _apply_changes(connection, plan)
        _check_result(connection, plan)
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()
    forget_checked_databases()
    logger.info(
        "Library %s is now in storage layout version %s: %s of %s stacks have the job that made them.",
        database_path,
        LIBRARY_SCHEMA_VERSION,
        len(plan.stack_job_ids),
        plan.stack_count,
    )
    return report
