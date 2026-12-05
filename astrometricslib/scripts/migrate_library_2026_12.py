r"""Bring the library database up to the December 2026 layout, once.

Record steps (`STEPS`) read one stored target record (the raw JSON in the old
``targets.data_json``) and return the changed record, or nothing when it needs
no change. Database steps (`DATABASE_STEPS`) then work on whole databases.
Every step can run again without changing anything a second time.

Record steps:

1. ``move_photometry_summary_onto_stack``: the photometry summary moves from
   the target (``quality.photometry``) onto the stack it ran on
   (``stacks[i].quality.photometry``), without its old ``stacksUsed`` list,
   and the target's ``quality`` section is removed. The stack is the one
   whose ``stackedImage`` is the first ``stacksUsed`` path, or else the
   newest image stack of that entry's ``configurationId``. A summary with an
   empty ``stacksUsed`` goes onto the target's newest image stack. A target
   with no image stack at all (a star seen only through the grating, such as
   Alcor) loses the summary, reported as dropped. A record where no stack
   matches is listed and left as it is.
2. ``drop_old_target_keys``: the old ``stacking`` and ``spectralStacking``
   sections are removed once every stack they list is in ``stacks``.

Database steps:

3. ``move_to_library_tables``: targets, frames, stacks, stars, light-curve
   points and spectra move into the version 2 tables
   (`astrometricslib._internal.drivers.library_tables`); spectrum arrays go
   into FITS files under the stacks folder; ``spectraHistory`` is dropped.
   The work happens in a copy (``astrometrics.db.v2-build``), compacted into
   ``astrometrics.db.v2`` and checked against the original before it
   replaces it. It refuses to start while a job is marked running or an app
   lock is held.
4. ``prune_job_logs``: the log database loses the lines of deleted jobs and
   the lines past the retention rule, and is compacted.

Run it without ``--apply`` first. That opens the databases read-only, prints
what would change, and does the database steps on copies in
``--spectra-scratch``. With ``--apply`` it first copies each database (with
the SQLite backup call) into ``--backup-folder`` under a dated name, checks
the copy, and only then writes::

    python -m astrometricslib.scripts.migrate_library_2026_12

    python -m astrometricslib.scripts.migrate_library_2026_12 --apply

The database is ``astrometrics.db`` in the library folder of the settings
file (``ASTROMETRICS_CONFIG_PATH`` picks another settings file), or the file
given with ``--database`` (then also give ``--stacks``, and
``--log-database`` unless the log database sits beside it). Stop the app
first, so nothing writes to the databases while it runs.
"""

import argparse
import copy
import json
import math
import os
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from astrometricslib.utilities.frame_identity import frame_is_spectral

Document = dict[str, Any]
"""One stored target record, as parsed from ``targets.data_json``."""


@dataclass
class StepOutcome:
    """What one step did, or would do, to one target record.

    Attributes
    ----------
    document : `dict` or `None`
        The changed record, or `None` when the step changes nothing.
    message : `str`
        One line on what the step did or why it did nothing. Empty when the
        record had nothing for the step.
    problem : `bool`
        `True` when the step could not do its work on this record (the
        record is left as it is and should be looked at).
    """

    document: Document | None = None
    message: str = ""
    problem: bool = False


@dataclass(frozen=True)
class MigrationStep:
    """One named step of the migration.

    Attributes
    ----------
    name : `str`
        The step's name, as the report prints it.
    run : `Callable`
        Takes a record (not changed) and returns a `StepOutcome`.
    """

    name: str
    run: Callable[[Document], StepOutcome]


@dataclass
class TargetReport:
    """What the migration did, or would do, to one target.

    Attributes
    ----------
    target_id : `str`
        The target's id.
    document : `dict` or `None`
        The record after every step, or `None` when no step changed it.
    lines : `list` [`str`]
        One line for each step that had something to say.
    problems : `int`
        How many steps could not do their work on the record.
    """

    target_id: str
    document: Document | None = None
    lines: list[str] = field(default_factory=list)
    problems: int = 0


def _stack_made_at(stack: Document) -> str:
    """Give the time a stored stack was made, as stored text.

    Parameters
    ----------
    stack : `dict`
        A stored stack entry.

    Returns
    -------
    made_at : `str`
        Its stacking summary's ``createdAt``, or the empty text when it has
        none (older than any stack with one).
    """
    stacking = (stack.get("quality") or {}).get("stacking") or {}
    return str(stacking.get("createdAt") or "")


def _same_path(first: Any, second: Any) -> bool:
    """Say whether two stored paths name the same file, by their text.

    Parameters
    ----------
    first, second : `Any`
        The stored paths.

    Returns
    -------
    same : `bool`
        `True` when both are non-empty text and equal once normalized.
    """
    if not (isinstance(first, str) and isinstance(second, str) and first and second):
        return False
    return os.path.normpath(first) == os.path.normpath(second)


def _newest_image_stack(stacks: list[Document], configuration_id: str | None) -> int | None:
    """Find the newest stored image stack, optionally of one configuration.

    Only the stored record is read, never the stack file.

    Parameters
    ----------
    stacks : `list` [`dict`]
        The record's stored stack entries.
    configuration_id : `str` or `None`
        Keep only stacks of this configuration; `None` keeps every image
        stack.

    Returns
    -------
    index : `int` or `None`
        The index of the stack with the latest stored stacking ``createdAt``;
        of equally old stacks (or stacks with no time) the one recorded
        last. `None` when there is no image stack with a file.
    """
    candidates = [
        index
        for index, stack in enumerate(stacks)
        if (configuration_id is None or stack.get("configurationId") == configuration_id)
        and stack.get("stackedImage")
        and not frame_is_spectral({"filter": stack.get("filter") or ""})
    ]
    if not candidates:
        return None
    newest = candidates[0]
    for index in candidates[1:]:
        if _stack_made_at(stacks[index]) >= _stack_made_at(stacks[newest]):
            newest = index
    return newest


def _find_photometry_stack(stacks: list[Document], used: Document | None) -> tuple[int | None, str]:
    """Find the stack a target-level photometry summary ran on.

    Parameters
    ----------
    stacks : `list` [`dict`]
        The record's stored stack entries.
    used : `dict` or `None`
        The summary's first ``stacksUsed`` entry.

    Returns
    -------
    index : `int` or `None`
        The index of the stack in ``stacks``, or `None` when none matches.
    how : `str`
        How the stack was found, or why none was.
    """
    if not used:
        newest = _newest_image_stack(stacks, None)
        if newest is None:
            return None, "the summary lists no stack used and the target has no image stack"
        return newest, "newest image stack of the target (the summary lists no stack used)"
    path = used.get("path")
    for index, stack in enumerate(stacks):
        if _same_path(stack.get("stackedImage"), path):
            return index, f"stack file {path}"
    configuration_id = used.get("configurationId")
    if not configuration_id:
        return None, f"no stack has the file {path} and the summary names no configuration"
    newest = _newest_image_stack(stacks, configuration_id)
    if newest is None:
        return None, f"no stack has the file {path} and no image stack has configuration {configuration_id}"
    return newest, f"newest image stack of configuration {configuration_id} (no stack has the file {path})"


def move_photometry_summary_onto_stack(document: Document) -> StepOutcome:
    """Move a target-level photometry summary onto the stack it ran on.

    Parameters
    ----------
    document : `dict`
        One stored target record. It is not changed.

    Returns
    -------
    outcome : `StepOutcome`
        The record with the summary on its stack (without ``stacksUsed``)
        and no top-level ``quality``. A record with no top-level ``quality``
        is unchanged and says nothing. A record with no image stack at all
        loses the summary, reported as dropped (not as a problem). A record
        whose ``quality`` holds no photometry summary loses the empty
        section. When the stack has a
        photometry summary already, the newer of the two (``createdAt``) is
        kept. A record where no stack matches is unchanged and is a problem.
    """
    if "quality" not in document:
        return StepOutcome()
    quality = document.get("quality")
    summary = quality.get("photometry") if isinstance(quality, dict) else None
    if not isinstance(summary, dict):
        changed = {key: value for key, value in document.items() if key != "quality"}
        return StepOutcome(changed, "removed the target's quality section (no photometry summary in it)")
    stacks = [stack for stack in document.get("stacks") or [] if isinstance(stack, dict)]
    used_list = summary.get("stacksUsed") or []
    used = used_list[0] if used_list and isinstance(used_list[0], dict) else None
    index, how = _find_photometry_stack(stacks, used)
    if index is None and _newest_image_stack(stacks, None) is None:
        # The summary ran on an image stack the target no longer has (a star
        # observed with the grating only, such as Alcor). There is nowhere to
        # put it, so it is dropped (decision of 2026-12-05).
        changed = {key: value for key, value in document.items() if key != "quality"}
        return StepOutcome(changed, f"dropped the photometry summary: {how}")
    if index is None:
        return StepOutcome(None, f"left as it is: {how}", problem=True)
    changed = copy.deepcopy({key: value for key, value in document.items() if key != "quality"})
    stack = [entry for entry in changed.get("stacks") or [] if isinstance(entry, dict)][index]
    moved = {key: value for key, value in summary.items() if key != "stacksUsed"}
    stack_quality = stack.setdefault("quality", {})
    if not isinstance(stack_quality, dict):
        stack_quality = stack["quality"] = {}
    existing = stack_quality.get("photometry")
    if isinstance(existing, dict) and str(existing.get("createdAt") or "") > str(
        moved.get("createdAt") or ""
    ):
        return StepOutcome(
            changed,
            f"kept the newer photometry summary already on the {how}; removed the target's older one",
        )
    stack_quality["photometry"] = moved
    return StepOutcome(changed, f"moved the photometry summary onto the {how}")


_OLD_STACK_SECTIONS = ("stacking", "spectralStacking", "spectral_stacking")
"""The old stacking sections that ``drop_old_target_keys`` removes."""


def _old_section_entries(section: Any) -> list[Document]:
    """List the stack entries an old stacking section keeps.

    Parameters
    ----------
    section : `Any`
        The stored ``stacking`` or ``spectralStacking`` value.

    Returns
    -------
    entries : `list` [`dict`]
        Its ``stacks`` list and its ``stacksByConfiguration`` entries (an
        entry with no configuration key gets the mapping key).
    """
    if not isinstance(section, dict):
        return []
    entries = [entry for entry in section.get("stacks") or [] if isinstance(entry, dict)]
    for name in ("stacksByConfiguration", "stacks_by_configuration"):
        mapping = section.get(name)
        if isinstance(mapping, dict):
            for key, entry in mapping.items():
                if isinstance(entry, dict):
                    entries.append(
                        entry if entry.get("configurationKey") else {**entry, "configurationKey": key}
                    )
    return entries


def drop_old_target_keys(document: Document) -> StepOutcome:
    """Remove the old ``stacking`` and ``spectralStacking`` sections.

    Every stack these sections list must already be in the record's
    ``stacks`` list (matched by its stack file). A record with no ``stacks``
    list gets the old entries as its list, the imaging ones first, which is
    what reading the record did before.

    Parameters
    ----------
    document : `dict`
        One stored target record. It is not changed.

    Returns
    -------
    outcome : `StepOutcome`
        The record without the old sections. A record whose old sections
        list a stack file that ``stacks`` lacks is unchanged and is a
        problem.
    """
    present = [name for name in _OLD_STACK_SECTIONS if name in document]
    if not present:
        return StepOutcome()
    old_entries = [entry for name in present for entry in _old_section_entries(document[name])]
    changed = {key: value for key, value in document.items() if key not in _OLD_STACK_SECTIONS}
    if "stacks" not in document:
        changed["stacks"] = copy.deepcopy(old_entries)
        return StepOutcome(
            changed, f"moved {len(old_entries)} stack(s) out of the old {', '.join(present)} section(s)"
        )
    stacks = [stack for stack in document.get("stacks") or [] if isinstance(stack, dict)]
    missing = [
        entry.get("stackedImage")
        for entry in old_entries
        if entry.get("stackedImage")
        and not any(_same_path(entry.get("stackedImage"), stack.get("stackedImage")) for stack in stacks)
    ]
    if missing:
        return StepOutcome(
            None, f"left as it is: the old sections list stack(s) not in stacks: {missing}", problem=True
        )
    return StepOutcome(changed, f"removed the old {', '.join(present)} section(s)")


STEPS: tuple[MigrationStep, ...] = (
    MigrationStep("move_photometry_summary_onto_stack", move_photometry_summary_onto_stack),
    MigrationStep("drop_old_target_keys", drop_old_target_keys),
)
"""The migration steps, run in this order on every target record."""


def migrate_document(target_id: str, document: Document) -> TargetReport:
    """Run every step on one target record.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    document : `dict`
        The stored record. It is not changed.

    Returns
    -------
    report : `TargetReport`
        The changed record (or `None`) and one line per step that had
        something to say.
    """
    report = TargetReport(target_id)
    current = document
    for step in STEPS:
        outcome = step.run(current)
        if outcome.message:
            report.lines.append(f"{step.name}: {outcome.message}")
        if outcome.problem:
            report.problems += 1
        if outcome.document is not None:
            current = outcome.document
    if current is not document:
        report.document = current
    return report


def migrate_rows(rows: list[tuple[str, Any]]) -> list[TargetReport]:
    """Run every step on each stored target row.

    Parameters
    ----------
    rows : `list` [`tuple`]
        The ``(id, data_json)`` rows of the ``targets`` table.

    Returns
    -------
    reports : `list` [`TargetReport`]
        One report for each row, in the order given. A row that is not a JSON
        object is reported as a problem and left as it is.
    """
    reports = []
    for target_id, text in rows:
        try:
            document = json.loads(text) if isinstance(text, str) else None
        except json.JSONDecodeError:
            document = None
        if not isinstance(document, dict):
            reports.append(
                TargetReport(str(target_id), lines=["the record is not a JSON object"], problems=1)
            )
            continue
        reports.append(migrate_document(str(target_id), document))
    return reports


def _read_rows(connection: sqlite3.Connection) -> list[tuple[str, Any]]:
    """Read every target row.

    Parameters
    ----------
    connection : `sqlite3.Connection`
        An open connection to the library database.

    Returns
    -------
    rows : `list` [`tuple`]
        The ``(id, data_json)`` rows, sorted by id.
    """
    columns = {row[1] for row in connection.execute("PRAGMA table_info(targets)")}
    if "data_json" not in columns:
        # Already in the version 2 layout: the record steps have run.
        return []
    return [
        tuple(row) for row in connection.execute("SELECT id, data_json FROM targets ORDER BY id").fetchall()
    ]


def back_up(database: Path, backup_folder: Path, check_table: str = "targets") -> Path:
    """Copy the database into the backup folder, then check the copy.

    Parameters
    ----------
    database : `pathlib.Path`
        The library database.
    backup_folder : `pathlib.Path`
        The folder that receives the dated copy.
    check_table : `str`, optional
        The table whose row count must match (``targets`` for the library,
        ``log_entries`` for the log database).

    Returns
    -------
    copy : `pathlib.Path`
        The copy made.

    Raises
    ------
    RuntimeError
        If the copy fails its integrity check or holds a different number of
        rows of ``check_table`` from the source.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_folder.mkdir(parents=True, exist_ok=True)
    destination_path = (
        backup_folder / f"{database.stem}_before_migrate_library_2026_12_{stamp}{database.suffix}"
    )
    source = _read_only(database)
    destination = sqlite3.connect(destination_path)
    try:
        source.backup(destination)
        integrity = destination.execute("PRAGMA integrity_check").fetchone()[0]
        copied = destination.execute(f'SELECT COUNT(*) FROM "{check_table}"').fetchone()[0]
        original = source.execute(f'SELECT COUNT(*) FROM "{check_table}"').fetchone()[0]
    finally:
        destination.close()
        source.close()
    if integrity != "ok":
        raise RuntimeError(f"the copy {destination_path} fails its integrity check: {integrity}")
    if copied != original:
        raise RuntimeError(
            f"the copy {destination_path} has {copied} {check_table} rows, the database {original}"
        )
    return destination_path


def _write(database: Path, reports: list[TargetReport]) -> int:
    """Write the changed records, in one transaction.

    Parameters
    ----------
    database : `pathlib.Path`
        The library database.
    reports : `list` [`TargetReport`]
        The reports; those with a changed record are written.

    Returns
    -------
    written : `int`
        How many target rows were written.
    """
    connection = sqlite3.connect(database)
    written = 0
    try:
        connection.execute("BEGIN")
        for report in reports:
            if report.document is None:
                continue
            connection.execute(
                "UPDATE targets SET data_json = ? WHERE id = ?",
                (json.dumps(report.document), report.target_id),
            )
            written += 1
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return written


@dataclass
class DatabaseOutcome:
    """What one database step did, or would do.

    Attributes
    ----------
    lines : `list` [`str`]
        What the step reports, one line each.
    problem : `bool`
        `True` when the step could not do its work (nothing was changed).
    """

    lines: list[str] = field(default_factory=list)
    problem: bool = False


@dataclass
class MigrationContext:
    """What the database steps need to know about this run.

    Attributes
    ----------
    database : `pathlib.Path`
        The library database.
    apply : `bool`
        Write the changes (`False` is a read-only dry run).
    documents : `dict` [`str`, `dict`]
        Each target's record after the record steps, by id.
    stacks_path : `pathlib.Path` or `None`
        The stacks folder, where the spectrum files go.
    work_folder : `pathlib.Path`
        Where a dry run writes its trial database, spectrum files and log
        copy (``--spectra-scratch``).
    log_database : `pathlib.Path` or `None`
        The log database (``astrometrics_log.db``).
    backup_folder : `pathlib.Path`
        Where copies are kept before a write.
    """

    database: Path
    apply: bool
    documents: dict[str, Document]
    stacks_path: Path | None
    work_folder: Path
    log_database: Path | None
    backup_folder: Path


@dataclass(frozen=True)
class DatabaseStep:
    """One named step that works on whole databases, after the record steps.

    Attributes
    ----------
    name : `str`
        The step's name, as the report prints it.
    run : `Callable`
        Takes the `MigrationContext` and returns a `DatabaseOutcome`.
    """

    name: str
    run: Callable[[MigrationContext], DatabaseOutcome]


_OLD_LIBRARY_TABLES = ("targets", "stellar_objects")
"""The tables of the old layout that ``move_to_library_tables`` replaces."""

_STAR_CHUNK = 1000
"""Stars converted (and checked) per transaction."""


def _read_only(database: Path) -> sqlite3.Connection:
    """Open a database read-only.

    Parameters
    ----------
    database : `pathlib.Path`
        The file.

    Returns
    -------
    connection : `sqlite3.Connection`
        The connection, with rows by column name.
    """
    from urllib.parse import quote

    connection = sqlite3.connect(f"file:{quote(str(database))}?mode=ro", uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def _same_dump(first: Any, second: Any, path: str = "", *, bitwise: bool = False) -> str | None:
    """Compare two model dumps, NaN equal to NaN.

    Parameters
    ----------
    first, second : `Any`
        The dumps.
    path : `str`, optional
        Where in the dump this is, for the message.
    bitwise : `bool`, optional
        Compare numbers bit for bit (for the spectrum arrays).

    Returns
    -------
    difference : `str` or `None`
        Where the dumps first differ, or `None` when they are equal.
    """
    if isinstance(first, dict) and isinstance(second, dict):
        if first.keys() != second.keys():
            return f"{path}: keys {sorted(set(first) ^ set(second))}"
        for key in first:
            inner = _same_dump(
                first[key], second[key], f"{path}.{key}", bitwise=bitwise or key == "spectroscopy"
            )
            if inner:
                return inner
        return None
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)):
        if len(first) != len(second):
            return f"{path}: length {len(first)} != {len(second)}"
        for index, (one, other) in enumerate(zip(first, second, strict=True)):
            inner = _same_dump(one, other, f"{path}[{index}]", bitwise=bitwise)
            if inner:
                return inner
        return None
    if isinstance(first, float) and isinstance(second, float):
        if bitwise:
            same = first.hex() == second.hex() or (math.isnan(first) and math.isnan(second))
        else:
            same = first == second or (math.isnan(first) and math.isnan(second))
        return None if same else f"{path}: {first!r} != {second!r}"
    return None if first == second else f"{path}: {first!r} != {second!r}"


def _held_locks() -> list[str]:
    """List the app's lock files that another program holds now.

    Returns
    -------
    held : `list` [`str`]
        The held lock files (each is tried and released at once).
    """
    import filelock

    from astrometricslib.foundation.paths import locks_directory

    held = []
    folder = Path(locks_directory())
    for lock_file in sorted(folder.glob("*.lock")):
        lock = filelock.FileLock(str(lock_file), timeout=0, is_singleton=False)
        try:
            lock.acquire()
        except filelock.Timeout:
            held.append(lock_file.name)
        else:
            lock.release()
    return held


def _running_jobs(log_database: Path | None) -> list[str]:
    """List the jobs the job list says are still running.

    Parameters
    ----------
    log_database : `pathlib.Path` or `None`
        The log database.

    Returns
    -------
    jobs : `list` [`str`]
        ``"<id> (<type>)"`` for each started or running job.
    """
    if log_database is None or not log_database.is_file():
        return []
    connection = _read_only(log_database)
    try:
        rows = connection.execute(
            "SELECT id, job_type FROM processing_jobs WHERE status IN ('started', 'running')"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        connection.close()
    return [f"{row['id']} ({row['job_type']})" for row in rows]


def _remove_database_files(path: Path) -> None:
    """Delete a database file with its write-ahead log and shared memory.

    Parameters
    ----------
    path : `pathlib.Path`
        The database file.
    """
    for leftover in (path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}-journal")):
        leftover.unlink(missing_ok=True)


def _build_library_tables(
    context: MigrationContext, build: Path, spectra_root: Path, lines: list[str]
) -> dict[str, int]:
    """Convert the old tables of the build copy into the version 2 tables.

    Parameters
    ----------
    context : `MigrationContext`
        The run.
    build : `pathlib.Path`
        The snapshot to convert in place.
    spectra_root : `pathlib.Path`
        The stacks folder the spectrum files go into.
    lines : `list` [`str`]
        Receives report lines.

    Returns
    -------
    expected : `dict` [`str`, `int`]
        The row counts the new tables must have.
    """
    from astrometricslib._internal.drivers.library_tables import (
        StarStore,
        TargetStore,
        create_library_tables,
        stellar_object_from_row,
    )
    from astrometricslib.foundation.storage.data_versions import STARS_KIND, TARGETS_KIND, bump_data_version
    from astrometricslib.models.target import Target

    connection = sqlite3.connect(build, timeout=30)
    connection.row_factory = sqlite3.Row
    expected = {"targets": 0, "frames": 0, "stacks": 0, "stars": 0, "points": 0, "spectrum_files": 0}
    try:
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL AND tbl_name IN (?, ?)",
            _OLD_LIBRARY_TABLES,
        ).fetchall():
            connection.execute(f'DROP INDEX "{name}"')
        for table in _OLD_LIBRARY_TABLES:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                connection.execute(f'ALTER TABLE "{table}" RENAME TO "{table}_v1"')
        connection.commit()
        create_library_tables(connection)
        connection.execute("PRAGMA foreign_keys=ON")

        connection.execute("BEGIN IMMEDIATE")
        has_targets = connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'targets_v1'").fetchone()
        rows = (
            connection.execute("SELECT id, data_json FROM targets_v1 ORDER BY rowid").fetchall()
            if has_targets
            else []
        )
        for row in rows:
            document = context.documents.get(str(row["id"])) or json.loads(row["data_json"])
            target = Target.model_validate(document)
            TargetStore.write_with(connection, target)
            expected["targets"] += 1
            expected["frames"] += len({frame.path for frame in target.frames})
            expected["stacks"] += len({(stack.configuration_key, stack.filter) for stack in target.stacks})
        bump_data_version(connection, TARGETS_KIND)
        connection.commit()

        store = StarStore(str(build), str(spectra_root))
        has_stars = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'stellar_objects_v1'"
        ).fetchone()
        last_rowid = 0
        dropped_history = 0
        files: set[str] = set()
        while has_stars:
            chunk = connection.execute(
                "SELECT rowid, id, name, ra, dec, magnitude, target_id, data_json FROM stellar_objects_v1 "
                "WHERE rowid > ? ORDER BY rowid LIMIT ?",
                (last_rowid, _STAR_CHUNK),
            ).fetchall()
            if not chunk:
                break
            last_rowid = chunk[-1]["rowid"]
            connection.execute("BEGIN IMMEDIATE")
            written: list[str] = []
            for row in chunk:
                payload = json.loads(row["data_json"])
                if payload.pop("spectraHistory", None) is not None:
                    dropped_history += 1
                star = stellar_object_from_row(payload, {column: row[column] for column in _STAR_COLUMNS})
                store.write_with(connection, star, written)
                expected["stars"] += 1
                if star.photometry is not None:
                    expected["points"] += max(
                        (len(getattr(star.photometry, name) or []) for name in _LIGHT_CURVE_FIELD_NAMES),
                        default=0,
                    )
            files.update(written)
            connection.commit()
        expected["spectrum_files"] = len(files)
        connection.execute("BEGIN IMMEDIATE")
        bump_data_version(connection, STARS_KIND)
        for table in _OLD_LIBRARY_TABLES:
            connection.execute(f'DROP TABLE IF EXISTS "{table}_v1"')
        connection.commit()
        lines.append(
            f"converted {expected['targets']} targets ({expected['frames']} frames, {expected['stacks']} "
            f"stacks) and {expected['stars']} stars ({expected['points']} light-curve points, "
            f"{expected['spectrum_files']} spectrum files); "
            f"dropped spectraHistory from {dropped_history} stars"
        )
    finally:
        connection.close()
    return expected


_STAR_COLUMNS = ("id", "name", "ra", "dec", "magnitude", "target_id")
"""The old star row's columns the star reader needs."""

_LIGHT_CURVE_FIELD_NAMES = (
    "timestamps",
    "fluxes",
    "fluxes_normalized",
    "fluxes_detrended",
    "airmasses",
    "magnitudes",
    "is_saturated",
    "flux_errors",
    "fluxes_normalized_errors",
    "fluxes_detrended_errors",
    "time_bjd_tdb",
)
"""The per-point lists of a light curve, for the expected point count."""


def _verify_library_tables(
    context: MigrationContext, source: Path, built: Path, spectra_root: Path, expected: dict[str, int]
) -> list[str]:
    """Check the converted database against the old one.

    Parameters
    ----------
    context : `MigrationContext`
        The run (for the migrated target records).
    source : `pathlib.Path`
        The old database (not changed).
    built : `pathlib.Path`
        The converted database.
    spectra_root : `pathlib.Path`
        The stacks folder holding the new spectrum files.
    expected : `dict` [`str`, `int`]
        The counts the conversion expects.

    Returns
    -------
    problems : `list` [`str`]
        What failed; empty when everything matches.
    """
    from astrometricslib._internal.drivers.library_tables import (
        StarStore,
        TargetStore,
        resolve_spectrum_path,
        stellar_object_from_row,
    )
    from astrometricslib.models.target import Target

    problems: list[str] = []
    old = _read_only(source)
    new = _read_only(built)
    try:
        counts = {
            "targets": "SELECT COUNT(*) FROM targets",
            "frames": "SELECT COUNT(*) FROM frames",
            "stacks": "SELECT COUNT(*) FROM stacks",
            "stars": "SELECT COUNT(*) FROM stellar_objects",
            "points": "SELECT COUNT(*) FROM photometry_measurements",
            "spectrum_files": "SELECT COUNT(DISTINCT file_path) FROM spectra WHERE file_path IS NOT NULL",
        }
        for name, statement in counts.items():
            found = new.execute(statement).fetchone()[0]
            if found != expected[name]:
                problems.append(f"{name}: {found} rows, expected {expected[name]}")
        paths = [row[0] for row in new.execute("SELECT file_path FROM spectra WHERE file_path IS NOT NULL")]
        missing = [
            path for path in paths if not os.path.exists(resolve_spectrum_path(path, str(spectra_root)))
        ]
        if missing:
            problems.append(f"{len(missing)} spectrum files are missing, such as {missing[:3]}")
        if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append("PRAGMA integrity_check failed")
        if new.execute("PRAGMA foreign_key_check").fetchall():
            problems.append("PRAGMA foreign_key_check found rows")
        old_tables = {
            row[0]
            for row in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if row[0] not in _OLD_LIBRARY_TABLES and not row[0].startswith("sqlite_")
        }
        for table in sorted(old_tables):
            before = old.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            try:
                after = new.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            except sqlite3.OperationalError:
                after = None
            if before != after and table != "data_versions":
                problems.append(f"table {table}: {after} rows, {before} before")

        loaded = {target.id: target for target in TargetStore.load_with(new)}
        for row in old.execute("SELECT id, data_json FROM targets ORDER BY rowid"):
            document = context.documents.get(str(row["id"])) or json.loads(row["data_json"])
            original = Target.model_validate(document)
            converted = loaded.get(original.id)
            difference = (
                "missing" if converted is None else _same_dump(original.model_dump(), converted.model_dump())
            )
            if difference:
                problems.append(f"target {original.id}: {difference}")

        store = StarStore(str(built), str(spectra_root))
        last_rowid = 0
        while True:
            chunk = old.execute(
                "SELECT rowid, id, name, ra, dec, magnitude, target_id, data_json FROM stellar_objects "
                "WHERE rowid > ? ORDER BY rowid LIMIT ?",
                (last_rowid, _STAR_CHUNK),
            ).fetchall()
            if not chunk:
                break
            last_rowid = chunk[-1]["rowid"]
            converted_stars = {star.id: star for star in store.read_with(new, [row["id"] for row in chunk])}
            for row in chunk:
                payload = json.loads(row["data_json"])
                payload.pop("spectraHistory", None)
                original = stellar_object_from_row(payload, {column: row[column] for column in _STAR_COLUMNS})
                converted = converted_stars.get(original.id)
                difference = (
                    "missing"
                    if converted is None
                    else _same_dump(original.model_dump(), converted.model_dump())
                )
                if difference:
                    problems.append(f"star {original.id}: {difference}")
    finally:
        old.close()
        new.close()
    return problems


def move_to_library_tables(context: MigrationContext) -> DatabaseOutcome:
    """Move targets and stars into the version 2 tables, then check and swap.

    The database is copied (SQLite backup) to ``astrometrics.db.v2-build``,
    converted there, compacted into ``astrometrics.db.v2`` and checked
    against the original: row counts, every target and star equal (NaN equal
    to NaN, spectrum arrays bit for bit), the integrity and foreign-key
    checks, and the other tables unchanged. Only with ``--apply`` and a
    passing check is the original replaced. A dry run does all of it in the
    ``--spectra-scratch`` folder and touches nothing else.

    Parameters
    ----------
    context : `MigrationContext`
        The run.

    Returns
    -------
    outcome : `DatabaseOutcome`
        What was done, with timings and sizes.
    """
    import shutil
    import time

    from astrometricslib._internal.drivers.library_tables import (
        LIBRARY_SCHEMA_VERSION,
        library_schema_version,
    )

    outcome = DatabaseOutcome()
    connection = _read_only(context.database)
    try:
        version = library_schema_version(connection)
    finally:
        connection.close()
    if version == LIBRARY_SCHEMA_VERSION:
        outcome.lines.append("nothing to do: the database is already in layout version 2")
        return outcome
    running = _running_jobs(context.log_database)
    held = _held_locks()
    if running or held:
        outcome.lines.append(f"jobs still marked running: {running or 'none'}; locks held: {held or 'none'}")
        if context.apply:
            outcome.lines.append("refused: stop the app and every job first")
            outcome.problem = True
            return outcome
    folder = context.database.parent if context.apply else context.work_folder
    folder.mkdir(parents=True, exist_ok=True)
    size = context.database.stat().st_size
    free = shutil.disk_usage(folder).free
    if free < 2 * size:
        outcome.lines.append(f"refused: {free / 1e6:.0f} MB free in {folder}, {2 * size / 1e6:.0f} MB needed")
        outcome.problem = True
        return outcome
    if context.apply:
        if context.stacks_path is None:
            outcome.lines.append("refused: no stacks folder is known for the spectrum files")
            outcome.problem = True
            return outcome
        spectra_root = context.stacks_path
    else:
        spectra_root = context.work_folder / "stacks"
    build = folder / f"{context.database.name}.v2-build"
    built = folder / f"{context.database.name}.v2"
    _remove_database_files(build)
    _remove_database_files(built)

    started = time.monotonic()
    source = _read_only(context.database)
    destination = sqlite3.connect(build)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    try:
        expected = _build_library_tables(context, build, spectra_root, outcome.lines)
    except (ValueError, TypeError, sqlite3.Error, OSError) as error:
        # A record that does not convert stops the step; the original is
        # unchanged. ValueError covers a record that fails validation.
        _remove_database_files(build)
        outcome.lines.append(f"conversion FAILED, the original is unchanged: {error}")
        outcome.problem = True
        return outcome
    converted_at = time.monotonic()
    compact = sqlite3.connect(build)
    try:
        compact.execute("VACUUM INTO ?", (str(built),))
    finally:
        compact.close()
    _remove_database_files(build)
    problems = _verify_library_tables(context, context.database, built, spectra_root, expected)
    checked_at = time.monotonic()
    outcome.lines.append(
        f"sizes: {size / 1e6:.1f} MB before, {built.stat().st_size / 1e6:.1f} MB after; "
        f"times: {converted_at - started:.0f} s converting, {checked_at - converted_at:.0f} s checking"
    )
    outcome.lines.append(f"spectrum files written under {spectra_root}")
    if problems:
        outcome.problem = True
        outcome.lines.append(f"check FAILED ({len(problems)} problems); the original is unchanged:")
        outcome.lines.extend(f"  {problem}" for problem in problems[:50])
        return outcome
    outcome.lines.append(f"check passed: counts {expected}")
    if not context.apply:
        outcome.lines.append(f"dry run: the converted copy is {built}")
        return outcome
    checkpoint = sqlite3.connect(context.database)
    try:
        checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        checkpoint.close()
    for leftover in (Path(f"{context.database}-wal"), Path(f"{context.database}-shm")):
        leftover.unlink(missing_ok=True)
    os.replace(built, context.database)
    outcome.lines.append(f"replaced {context.database} with the converted database")
    return outcome


def _count_log_lines(log_database: Path) -> int:
    """Count the lines of a log database.

    Parameters
    ----------
    log_database : `pathlib.Path`
        The log database.

    Returns
    -------
    count : `int`
        The rows of ``log_entries``.
    """
    connection = sqlite3.connect(log_database, timeout=60)
    try:
        return int(connection.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0])
    finally:
        connection.close()


def prune_job_logs(context: MigrationContext) -> DatabaseOutcome:
    """Delete old log lines and the lines of deleted jobs, then compact.

    The log database is copied first (into ``--backup-folder`` with
    ``--apply``, into ``--spectra-scratch`` for a dry run). The lines go by
    the library's retention rule (`JobStore._prune_log_entries`); the job
    list and the provenance tables are never touched. A dry run prunes and
    compacts the copy, so its numbers are the real ones.

    Parameters
    ----------
    context : `MigrationContext`
        The run.

    Returns
    -------
    outcome : `DatabaseOutcome`
        How many lines went and the sizes before and after.
    """
    from astrometricslib.foundation.jobs.store import JobStore

    outcome = DatabaseOutcome()
    if context.log_database is None or not context.log_database.is_file():
        outcome.lines.append("nothing to do: no log database")
        return outcome
    size = context.log_database.stat().st_size
    if context.apply:
        copy_path = back_up(context.log_database, context.backup_folder, check_table="log_entries")
        outcome.lines.append(f"backed up and checked: {copy_path}")
        target = context.log_database
    else:
        context.work_folder.mkdir(parents=True, exist_ok=True)
        target = context.work_folder / context.log_database.name
        _remove_database_files(target)
        source = _read_only(context.log_database)
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
    before = _count_log_lines(target)
    store = JobStore(str(target))
    store._prune_log_entries()
    # Opening the store may start its own daily clean-up in the background;
    # wait for it, so the count and the compaction see the final table.
    if store._daily_prune_thread is not None:
        store._daily_prune_thread.join()
    removed = before - _count_log_lines(target)
    if removed:
        connection = sqlite3.connect(target, timeout=60)
        try:
            connection.execute("VACUUM")
        finally:
            connection.close()
    verb = "removed" if context.apply else "would remove"
    outcome.lines.append(
        f"{verb} {removed} log lines; {size / 1e6:.1f} MB before, {target.stat().st_size / 1e6:.1f} MB after"
    )
    if not context.apply:
        _remove_database_files(target)
    return outcome


DATABASE_STEPS: tuple[DatabaseStep, ...] = (
    DatabaseStep("move_to_library_tables", move_to_library_tables),
    DatabaseStep("prune_job_logs", prune_job_logs),
)
"""The database steps, run in this order after the record steps."""


def _library_database() -> Path:
    """Give the library database the settings file names.

    Returns
    -------
    database : `pathlib.Path`
        ``astrometrics.db`` in the configured library folder.
    """
    from astrometricslib._internal.drivers.quality_store import quality_database_path

    return Path(quality_database_path())


def main(arguments: list[str] | None = None) -> int:
    """Report the migration, and with ``--apply`` back up and write it.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command-line arguments. Default is ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 when every record and database step could be done (or needed
        nothing), 1 when something was left as it is because a step could
        not do its work.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, help="The database file (default: the library's).")
    parser.add_argument(
        "--backup-folder",
        type=Path,
        default=Path.home() / ".cache" / "astrometrics" / "backup",
        help="Where the dated copy goes (default: ~/.cache/astrometrics/backup).",
    )
    parser.add_argument(
        "--stacks",
        type=Path,
        help="The stacks folder the spectrum files go into (default: the library's stacks folder).",
    )
    parser.add_argument(
        "--spectra-scratch",
        type=Path,
        default=Path.home() / ".cache" / "astrometrics" / "migrate_library_2026_12",
        help="Where a dry run writes its trial database, spectrum files and log copy.",
    )
    parser.add_argument(
        "--log-database", type=Path, help="The log database (default: the library's astrometrics_log.db)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", default=True, help="Report only; open read-only (the default)."
    )
    mode.add_argument("--apply", action="store_true", help="Back up the database, then write the changes.")
    options = parser.parse_args(arguments)

    database = options.database.expanduser() if options.database else _library_database()
    if not database.is_file():
        print(f"No database at {database}.")
        return 1
    print(f"Database: {database}")
    connection = _read_only(database)
    try:
        reports = migrate_rows(_read_rows(connection))
    finally:
        connection.close()

    verb = "changed" if options.apply else "would change"
    for report in reports:
        for line in report.lines:
            print(f"  {report.target_id}: {line}")
    changed = sum(1 for report in reports if report.document is not None)
    problems = sum(1 for report in reports if report.problems)
    print(f"Summary: {len(reports)} target(s); {changed} {verb}; {problems} left as they are with a problem.")
    backup_folder = options.backup_folder.expanduser()
    if options.apply and changed:
        print(f"Backed up and checked: {back_up(database, backup_folder)}")
        print(f"Target rows written: {_write(database, reports)}")
    if problems:
        print("Database steps skipped: fix the records left with a problem first.")
        if not options.apply:
            print("Dry run: nothing was written. Add --apply to back up and write.")
        return 1
    context = MigrationContext(
        database=database,
        apply=options.apply,
        documents={report.target_id: report.document for report in reports if report.document is not None},
        stacks_path=_stacks_folder(options.stacks, options.database),
        work_folder=options.spectra_scratch.expanduser(),
        log_database=_log_database(options.log_database, options.database),
        backup_folder=backup_folder,
    )
    if options.apply and not changed and _needs_database_steps(context):
        print(f"Backed up and checked: {back_up(database, backup_folder)}")
    status = 0
    for step in DATABASE_STEPS:
        outcome = step.run(context)
        for line in outcome.lines:
            print(f"  {step.name}: {line}")
        if outcome.problem:
            status = 1
            break
    if not options.apply:
        print("Dry run: nothing was written. Add --apply to back up and write.")
    return status


def _needs_database_steps(context: MigrationContext) -> bool:
    """Say whether the library database is still in the old layout.

    Parameters
    ----------
    context : `MigrationContext`
        The run.

    Returns
    -------
    needed : `bool`
        `True` when ``move_to_library_tables`` has work to do.
    """
    from astrometricslib._internal.drivers.library_tables import (
        LIBRARY_SCHEMA_VERSION,
        library_schema_version,
    )

    connection = _read_only(context.database)
    try:
        return library_schema_version(connection) != LIBRARY_SCHEMA_VERSION
    finally:
        connection.close()


def _stacks_folder(given: Path | None, database_given: Path | None) -> Path | None:
    """Pick the stacks folder for the spectrum files.

    Parameters
    ----------
    given : `pathlib.Path` or `None`
        ``--stacks``.
    database_given : `pathlib.Path` or `None`
        ``--database``; with it and no ``--stacks`` there is no default, so a
        copy is never paired with the real stacks folder.

    Returns
    -------
    folder : `pathlib.Path` or `None`
        The folder, or `None` when none is known.
    """
    if given is not None:
        return given.expanduser()
    if database_given is not None:
        return None
    from astrometricslib.foundation.config import get_configuration

    return Path(get_configuration().get_stacks_path())


def _log_database(given: Path | None, database_given: Path | None) -> Path | None:
    """Pick the log database.

    Parameters
    ----------
    given : `pathlib.Path` or `None`
        ``--log-database``.
    database_given : `pathlib.Path` or `None`
        ``--database``; with it and no ``--log-database`` the log database
        beside it is used, so a copy is never paired with the real one.

    Returns
    -------
    log_database : `pathlib.Path` or `None`
        The file, or `None` when there is none.
    """
    if given is not None:
        return given.expanduser()
    if database_given is not None:
        beside = database_given.expanduser().parent / "astrometrics_log.db"
        return beside if beside.is_file() else None
    from astrometricslib.foundation.config import get_configuration

    return Path(get_configuration().get_logs_db_path())


if __name__ == "__main__":
    sys.exit(main())
