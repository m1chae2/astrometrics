r"""One-time move of the library database to storage layout version 3.

Version 3 keeps one spectrum for each star and stack, one light-curve point
for each star and frame, and one detection row (pixel position, flux and
radius) for each star and stack. The move is never made when the library
opens. Run this script at a time you choose, with the app and every other
script that uses the library stopped.

What it does, in order:

1. Copies the database to the local backup folder
   (``~/.cache/astrometrics/backup``; nothing uploads it), with the spectrum
   files that the move leaves without a row.
2. Builds the version 3 database in a new file beside the old one, checks
   its row counts and SQLite's own checks, and swaps it in with one atomic
   rename. A failure before the swap leaves the library as it was.

What it changes:

- Light-curve points are dropped. Rerun photometry afterwards.
- Each spectrum is tied to the one spectral stack of its target. A spectrum
  whose target has none or several is dropped and listed.
- A ``<id>::spectroscopy`` copy of a star is folded into the star and deleted.
- A star's pixel position, flux and radius move to the stack's detection row
  when the star has one target with one stack, and are left empty otherwise
  (astrometry fills them again).

Check first, then apply::

    python -m astrometricslib.scripts.migrate_library_v3

    python -m astrometricslib.scripts.migrate_library_v3 --apply

``--database PATH`` and ``--stacks PATH`` work on another copy of the library.
``--backup-root PATH`` puts the backup somewhere other than the local backup
folder. A database that is already in version 3 is reported and left alone.
"""

import argparse
import logging
import sys

from astrometricslib import configure_logging
from astrometricslib._internal.drivers.library_migration_v3 import MigrationPlan, migrate_library_to_v3
from astrometricslib._internal.drivers.library_tables import LibrarySchemaError
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import StorageError

logger = logging.getLogger(__name__)

_LISTED_ROWS = 20
"""How many dropped spectrum rows and orphaned files the report lists before
it says how many more there are. Chosen to keep the report on one screen."""


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        Parser covering whether to write, and which library to move.
    """
    parser = argparse.ArgumentParser(
        prog="migrate_library_v3", description="Move the library database to storage layout version 3."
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
    """Print what the move does, or would do.

    Parameters
    ----------
    plan : `MigrationPlan`
        The plan.
    apply : `bool`
        Whether the move was made (changes the wording).
    """
    verb = "Did" if apply else "Would"
    print(f"{verb} move {plan.star_count} stars, {plan.spectrum_rows} spectrum rows.")
    print(f"  Light-curve points dropped: {plan.light_curve_points}")
    print(f"  Spectrum rows kept: {len(plan.kept_spectra)}; dropped: {len(plan.dropped_spectra)}")
    for star_id, reason in plan.dropped_spectra[:_LISTED_ROWS]:
        print(f"    dropped {star_id}: {reason}")
    if len(plan.dropped_spectra) > _LISTED_ROWS:
        print(f"    ... and {len(plan.dropped_spectra) - _LISTED_ROWS} more")
    print(f"  Copies folded into their stars and deleted: {len(plan.folded_copies)}")
    print(f"  Copies renamed to the star they copy: {len(plan.renamed_stars)}")
    print(f"  Detection rows moved to stacks: {plan.detections_moved}; left empty: {plan.detections_cleared}")
    print(f"  Spectrum files left without a row: {len(plan.orphaned_files)} (copied to the backup)")
    for path in plan.orphaned_files[:_LISTED_ROWS]:
        print(f"    {path}")
    if len(plan.orphaned_files) > _LISTED_ROWS:
        print(f"    ... and {len(plan.orphaned_files) - _LISTED_ROWS} more")
    print(f"  Stars with no spectrum or light curve before the rerun: {plan.stars_without_measurements}")


def run_migration(argv: list[str] | None = None) -> int:
    """Report or make the move to storage layout version 3.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success (or when the library is already in version 3), ``1``
        when the move was refused or failed. The library is unchanged then.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("migrate_library_v3", level=logging.INFO, log_dir="")
    database_path = arguments.database
    stacks_path = arguments.stacks
    if database_path is None or stacks_path is None:
        configuration = get_configuration()
        database_path = database_path or f"{configuration.get_library_path()}/astrometrics.db"
        stacks_path = stacks_path or str(configuration.get_stacks_path())
    try:
        report = migrate_library_to_v3(
            database_path, stacks_path, apply=arguments.apply, backup_root=arguments.backup_root
        )
    except LibrarySchemaError as error:
        version = (error.details or {}).get("version")
        if version == 3:
            print(f"{database_path} is already in storage layout version 3. Nothing to do.")
            return 0
        print(f"Refused: {error}")
        return 1
    except StorageError as error:
        print(f"The library was not changed: {error}")
        return 1
    _print_plan(report.plan, report.applied)
    if report.applied:
        print(f"Backup: {report.backup_folder} ({len(report.copied_files)} spectrum files copied)")
    else:
        print("Dry run: nothing was changed. Stop the app, then run again with --apply.")
    return 0


if __name__ == "__main__":
    sys.exit(run_migration())
