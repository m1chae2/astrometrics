r"""One-time move of the library database (layout version 4) to version 5.

Version 5 records, for each stacked image, the job that made it, the time its
frames were taken and the moving objects found with it. The move is never made
when the library opens. Run this script at a time you choose, with the app and
every other script that uses the library stopped.

What it does, in order:

1. Copies the database to the local backup folder
   (``~/.cache/astrometrics/backup``; nothing uploads it).
2. Makes every change below in one transaction. A failure leaves the library
   as it was.

What it changes:

- Each stack gets the job that made it, read from the stack's own summary or
  its quality rows. A stack whose job is gone or unknown keeps an empty job.
- Each stack gets the middle of the exposures of the frames the library
  recorded as stacked. When they are not all known, the time stays empty.
- Each stack names its equipment only by its observatory configuration. The
  camera, focal length and frame count kept beside it go: the configuration
  and the stacking summary have them.
- Asteroid results move from the target to the stack that was searched. Old
  candidates whose stack is not known are dropped.
- Each target keeps its position in degrees. The copy of it as text, the
  total exposure (it is added up from the frames), the image type, the field
  of view, and the main camera and telescope go. A target whose position was
  never set gets an empty one.
- Galaxies and nebulae get their width and the direction they point, so the
  app can draw their true shape. The values come from the offline catalogs on
  the disk. Nothing is downloaded.
- Each frame keeps its settings, its start time in UTC and what was measured
  from it. The words "light frame", the telescope's name (the configuration
  has it), the start in local time and six measured values that nothing reads
  go. An unknown camera becomes empty.
- The stored rows of the quality metrics that were removed are deleted.
- Nothing else is changed or removed. The backup keeps everything.

The shapes of nebulae come from Stellarium's catalog (12 MB). Without it the
move still works, and nebulae are drawn as circles. To get it, run this before
the move::

    python -m astrometricslib.scripts.set_up_offline_catalogs --only stellarium

Check first, then apply::

    python -m astrometricslib.scripts.migrate_library

    python -m astrometricslib.scripts.migrate_library --apply

``--database PATH`` works on another copy of the library. Its job list is read
from ``astrometrics_log.db`` beside it, or from ``--logs-database PATH``.
``--backup-root PATH`` puts the backup somewhere other than the local backup
folder. A database that is already in version 5 is reported and left alone.

To go back, use the older version of the app, keep the app stopped, and copy
``astrometrics.db`` from the backup folder over the library's. The last line
that ``--apply`` prints names the backup folder.
"""

import argparse
import logging
import os
import sys

from astrometricslib import configure_logging
from astrometricslib._internal.drivers.library_migration import MigrationPlan, migrate_library
from astrometricslib._internal.drivers.library_tables import LIBRARY_SCHEMA_VERSION, LibrarySchemaError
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
        prog="migrate_library", description="Move the library database to storage layout version 5."
    )
    parser.add_argument(
        "--apply", action="store_true", help="Make the move. Without this only a report is printed."
    )
    parser.add_argument(
        "--database", default=None, help="Another copy of astrometrics.db (default: the library's)."
    )
    parser.add_argument(
        "--logs-database",
        default=None,
        help="The astrometrics_log.db that holds the job list (default: the library's).",
    )
    parser.add_argument(
        "--backup-root", default=None, help="Where to put the backup (default: the local backup folder)."
    )
    return parser


def _print_missing_shapes(kind: str, catalog: str) -> None:
    """Print that a catalog of shapes is missing, and how to get it.

    Parameters
    ----------
    kind : `str`
        The objects whose shapes it has, such as ``"nebulae"``.
    catalog : `str`
        The catalog's name for ``set_up_offline_catalogs --only``.
    """
    print(f"  no catalog of shapes for {kind} on this computer: they stay circles. To get it before the move:")
    print(f"  python -m astrometricslib.scripts.set_up_offline_catalogs --only {catalog}")


def _print_plan(plan: MigrationPlan, apply: bool) -> None:
    """Print what the move fills in, or would.

    Parameters
    ----------
    plan : `MigrationPlan`
        The plan.
    apply : `bool`
        Whether the move was made (changes the wording).
    """
    print("Moving a layout version 4 library to version 5.")
    print(f"Stacks: {plan.stack_count}")
    print(f"  {'got' if apply else 'would get'} their job: {len(plan.stack_job_ids)}")
    print(f"    from the stack's summary: {plan.from_summary_count}")
    print(f"    from its quality rows: {plan.from_quality_count}")
    print(f"  job no longer in the job list, left empty: {plan.job_gone_count}")
    print(f"  no job recorded, left empty: {plan.unknown_count}")
    if not plan.job_list_found:
        print("No job list was found, so every recorded job counts as gone.")
    print(f"  {'got' if apply else 'would get'} the time they were taken: {len(plan.stack_times)}")
    print(f"  frames not fully known, time left empty: {plan.stack_count - len(plan.stack_times)}")
    print(f"  setup found from its camera and focal length: {len(plan.found_configurations)}")
    print(f"  no setup known, left empty: {plan.no_configuration_count}")
    print(f"  {'got' if apply else 'would get'} asteroid results: {len(plan.asteroid_results)}")
    for target_id, count in plan.dropped_candidates.items():
        print(
            f"{target_id}: {count} asteroid candidates name no stack; {'dropped' if apply else 'would drop'}"
        )
    emptied = ", ".join(plan.placeholder_targets) or "(none)"
    print(f"Targets whose position was never set, {'now' if apply else 'would be'} empty: {emptied}")
    print(f"Targets that {'got' if apply else 'would get'} their true shape: {plan.shape_count}")
    if not plan.galaxy_shapes_found:
        _print_missing_shapes("galaxies", "openngc")
    if not plan.nebula_shapes_found:
        _print_missing_shapes("nebulae", "stellarium")
    print(f"Frames {'written' if apply else 'that would be written'} in the new form: {plan.frame_count}")
    print(f"  camera unknown, left empty: {plan.unnamed_camera_count}")
    print(f"Rows of removed metrics {'deleted' if apply else 'that would be deleted'}: {plan.cut_row_count}")


def run_migration(argv: list[str] | None = None) -> int:
    """Report or make the move to storage layout version 5.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; taken from `sys.argv` when omitted.

    Returns
    -------
    exit_code : `int`
        ``0`` on success (or when the library is already in version 5), ``1``
        when the move was refused or failed. The library is unchanged then.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("migrate_library", level=logging.INFO, log_dir="")
    database_path = arguments.database
    log_database_path = arguments.logs_database
    if database_path is None:
        configuration = get_configuration()
        database_path = f"{configuration.get_library_path()}/astrometrics.db"
        log_database_path = log_database_path or configuration.get_logs_db_path()
    elif log_database_path is None:
        log_database_path = os.path.join(os.path.dirname(database_path), "astrometrics_log.db")
    try:
        report = migrate_library(
            database_path, log_database_path, apply=arguments.apply, backup_root=arguments.backup_root
        )
    except LibrarySchemaError as error:
        if (error.details or {}).get("version") == LIBRARY_SCHEMA_VERSION:
            print(
                f"{database_path} is already in storage layout version {LIBRARY_SCHEMA_VERSION}. "
                "Nothing to do."
            )
            return 0
        print(f"Refused: {error}")
        return 1
    except StorageError as error:
        print(f"The library was not changed: {error}")
        return 1
    _print_plan(report.plan, report.applied)
    if report.applied:
        print(f"Backup: {report.backup_folder}")
    else:
        print("Dry run: nothing was changed. Stop the app, then run again with --apply.")
    return 0


if __name__ == "__main__":
    sys.exit(run_migration())
