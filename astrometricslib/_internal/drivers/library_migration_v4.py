"""Moves the library database from storage layout version 2 or 3 to version 4.

What changes (issue #239):

- Every star record and every measurement is dropped: ``stellar_objects``,
  ``photometry_measurements``, ``spectra`` (with their FITS files) and
  ``stack_detections``. Version 4 stores the stars in a new shape (our
  measured position, the catalog values, the photometry summary, the
  variability list, a light-curve row for each frame, a spectrum for each
  stack, a detection table for each stack). The old records cannot be
  converted, so the combined rerun of astrometry, photometry and spectroscopy
  rebuilds them.
- Targets, their frames and stacks, and the calibration data are kept. They
  have the same columns in versions 2, 3 and 4, so one move reads either
  older layout (there is no separate version 3 move).
- Stored quality rows of a renamed metric take the new name
  (``photometry.astrometry_identified_star_count`` becomes
  ``photometry.simbad_named_star_count``).

The move is never made when the library opens. `migrate_library_to_v4` is
called by `astrometricslib/scripts/migrate_library_v4.py`, which only reports
what it would do unless told to apply it.

How an apply is made safe:

1. The database is opened for writing by this program alone: it is switched
   out of write-ahead logging (which SQLite refuses while another program
   has the file open) and a write lock is taken. Readers may still read the
   old file.
2. The database and every spectrum file are copied to the local backup
   folder (``~/.cache/astrometrics/backup`` on Linux; never uploaded).
3. A new, empty version 4 database is made in a new file beside the old one.
   The kept tables are copied into it from the old file inside one
   transaction. Row counts are checked, SQLite's own checks are run, and the
   file is compacted.
4. The new file replaces the old one with one atomic rename. A program that
   still holds the old file open keeps reading the old file; a program that
   opens the library again finds the new file, whose layout version the
   older code refuses (`LibrarySchemaError`).
5. The spectrum files that the new library has no row for are deleted from
   the stacks folder (their copies are in the backup).

Any failure before the rename removes the new file and leaves the library as
it was. A database that is in neither version 2 nor 3 is refused, so running
the move twice does nothing the second time.
"""

import logging
import os
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import quote

from astrometricslib._internal.drivers.library_tables import (
    _SCHEMA_STATEMENTS,
    LIBRARY_SCHEMA_VERSION,
    LibrarySchemaError,
    forget_checked_databases,
    library_schema_version,
    resolve_spectrum_path,
    table_row_counts,
)
from astrometricslib._internal.drivers.local_database import (
    backup_database_into_folder,
    copy_files_into_backup,
)
from astrometricslib.foundation.errors import StorageError
from astrometricslib.foundation.storage import library_files
from astrometricslib.foundation.storage.data_versions import STARS_KIND, TARGETS_KIND, bump_data_version
from astrometricslib.foundation.storage.process_locks import claim_library

__all__ = [
    "MigrationPlan",
    "MigrationReport",
    "migrate_library_to_v4",
    "plan_migration",
]

logger = logging.getLogger(__name__)

SOURCE_LAYOUT_VERSIONS = (2, 3)
"""The layout versions this move accepts. Version 2 is the user's library;
version 3 is read too, for copies that reached it."""

_NEW_FILE_SUFFIX = ".v4-new"
"""Added to the database's file name for the new layout's file."""

_STAR_TABLES = ("stack_detections", "spectra", "photometry_measurements", "stellar_objects")
"""The star tables the move drops (none of their rows is copied)."""

_KEPT_SCHEMA_TABLES = ("targets", "frames", "stacks")
"""The tables of the version 4 layout that hold kept data, parents first so a
frame or stack is copied after its target."""

_COPY_TEMPLATE = 'INSERT INTO main."TABLE" (COLUMNS) SELECT COLUMNS FROM old."TABLE"'
"""The statement that copies a table from the old file; TABLE and COLUMNS are
filled with names read from the databases themselves, never with user text."""

_SKIPPED_TABLES = ("library_schema",)
"""Tables the move writes itself (the new file records its own version)."""

_QUALITY_TABLE = "quality_measurements"
"""The table of stored quality measurements, whose metric names may change."""

_RENAMED_METRICS = {
    "photometry.astrometry_identified_star_count": "photometry.simbad_named_star_count",
}
"""Old metric name to new metric name. The photometry count of the stars that
SIMBAD names was called "astrometry identified", which read as every star
the plate solution placed (issue #239)."""


@dataclass
class MigrationPlan:
    """What the move would do, worked out from the version 2 or 3 database.

    Attributes
    ----------
    source_version : `int`
        The layout version of the database being moved (2 or 3).
    dropped_counts : `dict` [`str`, `int`]
        The row count of each star table that the move drops.
    star_count : `int`
        Stars deleted.
    measurement_rows : `int`
        Light-curve rows deleted.
    spectrum_rows : `int`
        Spectrum rows deleted.
    detection_rows : `int`
        Detection rows deleted.
    spectrum_files : `list` [`str`]
        The spectrum files the old rows name (relative to the stacks folder).
        They are copied to the backup and then deleted.
    kept_counts : `dict` [`str`, `int`]
        The row count of every other table, which the move keeps.
    renamed_metric_rows : `dict` [`str`, `int`]
        For each renamed metric, the number of stored quality rows that
        carry the old name and are given the new one.
    """

    source_version: int = 0
    dropped_counts: dict[str, int] = field(default_factory=dict)
    star_count: int = 0
    measurement_rows: int = 0
    spectrum_rows: int = 0
    detection_rows: int = 0
    spectrum_files: list[str] = field(default_factory=list)
    kept_counts: dict[str, int] = field(default_factory=dict)
    renamed_metric_rows: dict[str, int] = field(default_factory=dict)


@dataclass
class MigrationReport:
    """The result of `migrate_library_to_v4`.

    Attributes
    ----------
    plan : `MigrationPlan`
        What was (or would be) done.
    applied : `bool`
        `True` when the library was changed; `False` for a dry run.
    backup_folder : `str` or `None`
        The folder that holds the database backup, after an apply.
    copied_files : `list` [`str`]
        Spectrum files copied into the backup, by relative name.
    deleted_files : `list` [`str`]
        Spectrum files deleted from the stacks folder, by relative name.
    """

    plan: MigrationPlan
    applied: bool = False
    backup_folder: str | None = None
    copied_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)


def _require_source_version(connection: sqlite3.Connection, database_path: str) -> int:
    """Refuse a database that is not in layout version 2 or 3.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection.
    database_path : `str`
        The database file, for the message.

    Returns
    -------
    version : `int`
        The layout version found (2 or 3).

    Raises
    ------
    LibrarySchemaError
        If the database is in another layout (version 4 means the move was
        already made).
    """
    version = library_schema_version(connection)
    if version not in SOURCE_LAYOUT_VERSIONS:
        raise LibrarySchemaError(
            f"The library database {database_path} uses storage layout version {version}; the move to "
            f"version {LIBRARY_SCHEMA_VERSION} needs version 2 or 3.",
            details={"database": database_path, "version": version},
        )
    return int(version)


def plan_migration(connection: sqlite3.Connection) -> MigrationPlan:
    """Work out what the move deletes and keeps.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        A connection to the version 2 or 3 database (read-only is enough).

    Returns
    -------
    plan : `MigrationPlan`
        The counts and the spectrum files.
    """
    counts = table_row_counts(connection)
    plan = MigrationPlan(
        source_version=int(library_schema_version(connection) or 0),
        dropped_counts={name: counts.get(name, 0) for name in _STAR_TABLES},
        star_count=counts.get("stellar_objects", 0),
        measurement_rows=counts.get("photometry_measurements", 0),
        spectrum_rows=counts.get("spectra", 0),
        detection_rows=counts.get("stack_detections", 0),
        kept_counts={name: count for name, count in counts.items() if name not in _STAR_TABLES},
    )
    plan.spectrum_files = [
        str(row[0])
        for row in connection.execute("SELECT file_path FROM spectra WHERE file_path IS NOT NULL ORDER BY 1")
    ]
    if _QUALITY_TABLE in counts:
        for old_name in _RENAMED_METRICS:
            (count,) = connection.execute(
                "SELECT COUNT(*) FROM quality_measurements WHERE metric = ?", (old_name,)
            ).fetchone()
            if count:
                plan.renamed_metric_rows[old_name] = int(count)
    return plan


def _rename_metrics(connection: sqlite3.Connection) -> None:
    """Give the stored quality rows of each renamed metric its new name.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The new file's connection, after the kept tables were copied.
    """
    has_table = connection.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?", (_QUALITY_TABLE,)
    ).fetchone()
    if not has_table:
        return
    for old_name, new_name in _RENAMED_METRICS.items():
        connection.execute(
            "UPDATE main.quality_measurements SET metric = ? WHERE metric = ?", (new_name, old_name)
        )


def _copy_kept_table(connection: sqlite3.Connection, table: str) -> None:
    """Copy one kept table from the attached old file into the new file.

    Only the columns both layouts have are copied; a column the old file
    lacks takes its default.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The new file's connection, with the old file attached as ``old``.
    table : `str`
        A table of the version 4 layout (a fixed name).
    """
    old_columns = {row[1] for row in connection.execute(f"PRAGMA old.table_info({table})")}
    shared = [
        row[1] for row in connection.execute(f"PRAGMA main.table_info({table})") if row[1] in old_columns
    ]
    names = ", ".join(f'"{name}"' for name in shared)
    connection.execute(_COPY_TEMPLATE.replace("TABLE", table).replace("COLUMNS", names))


def _copy_extra_tables(connection: sqlite3.Connection) -> None:
    """Copy the tables of the old file that the version 4 layout does not name.

    Examples are the data-version counters. A table is made from the old
    file's own definition, with its indexes, and filled with every row. The
    old file's views (such as the newest quality rows) are made again after
    all the tables, because a view reads its tables by name.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        The new file's connection, with the old file attached as ``old``.
    """
    known = {*_KEPT_SCHEMA_TABLES, *_STAR_TABLES, *_SKIPPED_TABLES}
    for name, sql in connection.execute(
        "SELECT name, sql FROM old.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall():
        if name in known:
            continue
        connection.execute(sql)
        connection.execute(_COPY_TEMPLATE.replace("TABLE", name).replace("COLUMNS", "*").replace("(*)", ""))
        for (index_sql,) in connection.execute(
            "SELECT sql FROM old.sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
            (name,),
        ).fetchall():
            connection.execute(index_sql)
    for (view_sql,) in connection.execute(
        "SELECT sql FROM old.sqlite_master WHERE type = 'view' AND sql IS NOT NULL"
    ).fetchall():
        connection.execute(view_sql)


def _build_version_4_file(new_path: str, old_path: str) -> None:
    """Make the version 4 file and copy the kept tables into it.

    The whole copy is one transaction, so a failure leaves nothing behind.

    Parameters
    ----------
    new_path : `str`
        The new database file (must not exist yet).
    old_path : `str`
        The version 2 or 3 database to copy from. It is opened read-only.

    Raises
    ------
    StorageError
        If a check after the copy fails.
    """
    connection = sqlite3.connect(f"file:{quote(new_path)}", uri=True, timeout=60.0)
    try:
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("ATTACH DATABASE ? AS old", (f"file:{quote(old_path)}?mode=ro",))
        connection.execute("BEGIN IMMEDIATE")
        for statement in _SCHEMA_STATEMENTS:
            connection.execute(statement)
        for table in _KEPT_SCHEMA_TABLES:
            _copy_kept_table(connection, table)
        _copy_extra_tables(connection)
        _rename_metrics(connection)
        connection.execute("DELETE FROM library_schema")
        connection.execute("INSERT INTO library_schema (version) VALUES (?)", (LIBRARY_SCHEMA_VERSION,))
        bump_data_version(connection, STARS_KIND)
        bump_data_version(connection, TARGETS_KIND)
        connection.execute("COMMIT")
        connection.execute("DETACH DATABASE old")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise StorageError("The new library file has rows that name a missing star, stack or frame.")
        result = connection.execute("PRAGMA integrity_check").fetchall()
        if [row[0] for row in result] != ["ok"]:
            raise StorageError(f"The new library file failed SQLite's integrity check: {result[:3]}")
        connection.execute("VACUUM")
        connection.execute("PRAGMA journal_mode=DELETE")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _check_counts(after: dict[str, int], plan: MigrationPlan) -> None:
    """Check that the new file holds exactly what the plan says.

    Parameters
    ----------
    after : `dict` [`str`, `int`]
        Row counts of the new file.
    plan : `MigrationPlan`
        The plan the new file was built from.

    Raises
    ------
    StorageError
        If a star table is not empty, or any other table's count changed.
    """
    problems = [
        f"{table}: expected 0, found {after.get(table)}" for table in _STAR_TABLES if after.get(table)
    ]
    problems += [
        f"{name}: expected {count}, found {after.get(name)}"
        for name, count in plan.kept_counts.items()
        if name not in ("data_versions", *_SKIPPED_TABLES) and after.get(name) != count
    ]
    if problems:
        raise StorageError(
            "The new library file does not hold what the plan says: " + "; ".join(problems),
            details={"problems": problems},
        )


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


def _sync_folder(folder: str) -> None:
    """Flush a folder's entries to disk, so the rename survives a power loss.

    Parameters
    ----------
    folder : `str`
        The folder.
    """
    try:
        descriptor = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _remove_leftovers(new_path: str) -> None:
    """Remove the new file and its SQLite side files.

    Parameters
    ----------
    new_path : `str`
        The new database file's path.
    """
    for leftover in (new_path, new_path + "-wal", new_path + "-shm", new_path + "-journal"):
        if os.path.exists(leftover):
            library_files.delete_file(leftover)


def migrate_library_to_v4(
    database_path: str, stacks_path: str | None, *, apply: bool = False, backup_root: str | None = None
) -> MigrationReport:
    """Report, or make, the move to storage layout version 4.

    Parameters
    ----------
    database_path : `str`
        The library database (``astrometrics.db``).
    stacks_path : `str` or `None`
        The stacks folder that holds the spectrum files. Without it no file
        is copied to the backup or deleted.
    apply : `bool`, optional
        Make the move. Without it the call only works out the plan.
    backup_root : `str`, optional
        The folder to back up into. The local backup folder when omitted.

    Returns
    -------
    report : `MigrationReport`
        The plan, and after an apply the backup folder, the files copied to
        it and the files deleted.

    Raises
    ------
    StorageError
        If another program has the library open, the backup or a check
        fails. The library is left as it was. A database that is not in
        layout version 2 or 3 (one already moved, for example) raises a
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
            return MigrationReport(plan=plan_migration(connection))
        finally:
            connection.close()

    # Claim before the first change, so a refused move leaves all as it was.
    claim_library()
    lock = sqlite3.connect(database_path, timeout=10.0)
    lock.isolation_level = None
    new_path = database_path + _NEW_FILE_SUFFIX
    try:
        try:
            mode = str(lock.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower()
        except sqlite3.OperationalError:
            mode = "locked"
        if mode != "delete":
            raise StorageError(
                f"Another program has the library database {database_path} open. Stop the app and the "
                "scripts that use it, then try again.",
                details={"database": database_path, "journal_mode": mode},
            )
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            raise StorageError(
                f"Another program is writing to the library database {database_path}. Stop it and try again.",
                details={"database": database_path},
            ) from error
        _require_source_version(lock, database_path)
        plan = plan_migration(lock)
        report = MigrationReport(plan=plan, applied=True)
        report.backup_folder = backup_database_into_folder(database_path, backup_root, "library-v4")
        if stacks_path:
            report.copied_files = copy_files_into_backup(
                ((resolve_spectrum_path(path, stacks_path), path) for path in plan.spectrum_files),
                report.backup_folder,
            )
        _remove_leftovers(new_path)
        _build_version_4_file(new_path, database_path)
        built = sqlite3.connect(new_path)
        try:
            _check_counts(table_row_counts(built), plan)
        finally:
            built.close()
        library_files.replace(new_path, database_path)
        _sync_folder(os.path.dirname(database_path))
    except BaseException:
        _remove_leftovers(new_path)
        raise
    finally:
        if lock.in_transaction:
            lock.execute("ROLLBACK")
        lock.close()
    forget_checked_databases()
    if stacks_path:
        for path in report.copied_files:
            try:
                library_files.delete_file(resolve_spectrum_path(path, stacks_path))
                report.deleted_files.append(path)
            except OSError:
                logger.warning("Could not delete the spectrum file %s after the move.", path, exc_info=True)
    logger.info(
        "Library %s is now in storage layout version %s: %s stars, %s light-curve rows, %s spectrum rows and "
        "%s detection rows deleted; %s spectrum files moved to the backup.",
        database_path,
        LIBRARY_SCHEMA_VERSION,
        plan.star_count,
        plan.measurement_rows,
        plan.spectrum_rows,
        plan.detection_rows,
        len(report.deleted_files),
    )
    return report
