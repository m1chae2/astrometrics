r"""Bring the stored target records up to the December 2026 shape, once.

Each step of the migration (`STEPS`) reads one stored target record (the raw
JSON in ``targets.data_json``) and returns the changed record, or nothing
when the record needs no change. The steps run in order, and each one can run
again on a record it already changed without changing it again. Add a step by
writing its function and adding it to `STEPS`.

Steps:

1. ``move_photometry_summary_onto_stack``: the photometry summary moves from
   the target (``quality.photometry``) onto the stack it ran on
   (``stacks[i].quality.photometry``), without its old ``stacksUsed`` list,
   and the target's ``quality`` section is removed. The stack is the one
   whose ``stackedImage`` is the first ``stacksUsed`` path, or else the
   newest image stack of that entry's ``configurationId``. A summary with an
   empty ``stacksUsed`` goes onto the target's newest image stack (by the
   stored stacking time; with none, the last one listed). A record where no
   stack matches is listed and left as it is.

Run it without ``--apply`` first. That opens the database read-only, prints
what would change for each target and writes nothing. With ``--apply`` it
first copies the database (with the SQLite backup call) into
``--backup-folder`` under a dated name, checks the copy, and only then writes
every changed record in one transaction::

    python -m astrometricslib.scripts.migrate_library_2026_12

    python -m astrometricslib.scripts.migrate_library_2026_12 --apply

The database is ``astrometrics.db`` in the library folder of the settings
file (``ASTROMETRICS_CONFIG_PATH`` picks another settings file), or the file
given with ``--database``. Stop the app first, so nothing writes to the
database while it runs.
"""

import argparse
import copy
import json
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
        is unchanged and says nothing. A record whose ``quality`` holds no
        photometry summary loses the empty section. When the stack has a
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


STEPS: tuple[MigrationStep, ...] = (
    MigrationStep("move_photometry_summary_onto_stack", move_photometry_summary_onto_stack),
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
    return list(connection.execute("SELECT id, data_json FROM targets ORDER BY id").fetchall())


def back_up(database: Path, backup_folder: Path) -> Path:
    """Copy the database into the backup folder, then check the copy.

    Parameters
    ----------
    database : `pathlib.Path`
        The library database.
    backup_folder : `pathlib.Path`
        The folder that receives the dated copy.

    Returns
    -------
    copy : `pathlib.Path`
        The copy made.

    Raises
    ------
    RuntimeError
        If the copy fails its integrity check or holds a different number of
        target rows from the source.
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_folder.mkdir(parents=True, exist_ok=True)
    destination_path = (
        backup_folder / f"{database.stem}_before_migrate_library_2026_12_{stamp}{database.suffix}"
    )
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    destination = sqlite3.connect(destination_path)
    try:
        source.backup(destination)
        integrity = destination.execute("PRAGMA integrity_check").fetchone()[0]
        copied = destination.execute("SELECT COUNT(*) FROM targets").fetchone()[0]
        original = source.execute("SELECT COUNT(*) FROM targets").fetchone()[0]
    finally:
        destination.close()
        source.close()
    if integrity != "ok":
        raise RuntimeError(f"the copy {destination_path} fails its integrity check: {integrity}")
    if copied != original:
        raise RuntimeError(f"the copy {destination_path} has {copied} target rows, the database {original}")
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
        0 when every record could be migrated (or needed nothing), 1 when a
        record was left as it is because a step could not do its work.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, help="The database file (default: the library's).")
    parser.add_argument(
        "--backup-folder",
        type=Path,
        default=Path.home() / ".cache" / "astrometrics" / "backup",
        help="Where the dated copy goes (default: ~/.cache/astrometrics/backup).",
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
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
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
    if not options.apply:
        print("Dry run: nothing was written. Add --apply to back up and write.")
        return 1 if problems else 0
    if changed:
        print(f"Backed up and checked: {back_up(database, options.backup_folder.expanduser())}")
        print(f"Target rows written: {_write(database, reports)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
