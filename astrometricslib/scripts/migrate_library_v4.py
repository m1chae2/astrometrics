r"""One-time move of the library database (layout version 2 or 3) to version 4.

Version 4 stores each star in a new shape: the position we measured, the
catalog values, the photometry summary, the variability list, one light-curve
row for each frame, one spectrum for each stack and one detection table for
each stack. The old star records cannot be converted, so the move drops
them. It reads a version 2 or a version 3 database directly. The move is
never made when the library opens. Run this script at a time you choose, with
the app and every other script that uses the library stopped.

What it does, in order:

1. Copies the database and every spectrum file to the local backup folder
   (``~/.cache/astrometrics/backup``; nothing uploads it).
2. Builds an empty version 4 database in a new file beside the old one,
   copies the kept tables into it, checks the row counts and SQLite's own
   checks, and swaps it in with one atomic rename. A failure before the swap
   leaves the library as it was.
3. Deletes the spectrum files from the stacks folder (the backup holds them).

What it changes:

- Every star, light-curve row, spectrum row and detection row is dropped,
  and the spectrum files move into the backup. Rerun astrometry, photometry
  and spectroscopy afterwards to rebuild them.
- Targets, frames, stacks and calibration data are kept as they are.

Check first, then apply::

    python -m astrometricslib.scripts.migrate_library_v4

    python -m astrometricslib.scripts.migrate_library_v4 --apply

``--database PATH`` and ``--stacks PATH`` work on another copy of the library.
``--backup-root PATH`` puts the backup somewhere other than the local backup
folder. A database that is already in version 4 is reported and left alone.
"""

import argparse
import logging
import sys

from astrometricslib import configure_logging
from astrometricslib._internal.drivers.library_migration_v4 import MigrationPlan, migrate_library_to_v4
from astrometricslib._internal.drivers.library_tables import LibrarySchemaError
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import StorageError

logger = logging.getLogger(__name__)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser covering whether to write, and which library to move.
    """
    parser = argparse.ArgumentParser(
        prog="migrate_library_v4", description="Move the library database to storage layout version 4."
    )
    parser.add_argument(
        "--apply", action="store_true", help="Make the move. Without this only a report is printed."
    )
    parser.add_argument(
        "--database", default=None, help="Another copy of astrometrics.db (default: the library's)."
    )
    parser.add_argument("--stacks", default=None, help="That copy's stacks folder (default: the library's).")
    parser.add_argument(
        "--backup-root", default=None, help="Where to put the backup (default: the local backup folder)."
    )
    return parser


def _print_plan(plan: MigrationPlan, apply: bool) -> None:
    """Print what the move keeps and what it drops, or would.

    Parameters
    ----------
    plan : `MigrationPlan`
        The plan.
    apply : `bool`
        Whether the move was made (changes the wording).
    """
    print(f"Moving a layout version {plan.source_version} library to version 4.")
    print("Dropped (the reruns rebuild these)" if apply else "Would drop (the reruns rebuild these)")
    for table, count in plan.dropped_counts.items():
        print(f"  {table}: {count} rows")
    print(f"  spectrum files moved into the backup: {len(plan.spectrum_files)}")
    print("Kept" if apply else "Would keep")
    for table, count in sorted(plan.kept_counts.items()):
        print(f"  {table}: {count} rows")
    if plan.renamed_metric_rows:
        print("Renamed quality metrics" if apply else "Would rename quality metrics")
        for metric, count in sorted(plan.renamed_metric_rows.items()):
            print(f"  {metric}: {count} rows")


def run_migration(argv: list[str] | None = None) -> int:
    """Report or make the move to storage layout version 4.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success (or when the library is already in version 4), ``1``
        when the move was refused or failed. The library is unchanged then.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("migrate_library_v4", level=logging.INFO, log_dir="")
    database_path = arguments.database
    stacks_path = arguments.stacks
    if database_path is None or stacks_path is None:
        configuration = get_configuration()
        database_path = database_path or f"{configuration.get_library_path()}/astrometrics.db"
        stacks_path = stacks_path or str(configuration.get_stacks_path())
    try:
        report = migrate_library_to_v4(
            database_path, stacks_path, apply=arguments.apply, backup_root=arguments.backup_root
        )
    except LibrarySchemaError as error:
        version = (error.details or {}).get("version")
        if version == 4:
            print(f"{database_path} is already in storage layout version 4. Nothing to do.")
            return 0
        print(f"Refused: {error}")
        return 1
    except StorageError as error:
        print(f"The library was not changed: {error}")
        return 1
    _print_plan(report.plan, report.applied)
    if report.applied:
        print(
            f"Backup: {report.backup_folder} ({len(report.copied_files)} spectrum files copied, "
            f"{len(report.deleted_files)} deleted from the stacks folder)"
        )
    else:
        print("Dry run: nothing was changed. Stop the app, then run again with --apply.")
    return 0


if __name__ == "__main__":
    sys.exit(run_migration())
