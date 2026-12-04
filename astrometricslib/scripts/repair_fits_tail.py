r"""Repair stack files left damaged by a shorter header rewrite.

When a file's header was rewritten shorter (for example old plate-solution
keywords were replaced), older code left the old last 2880-byte block at the
end of the file, and astropy could no longer open it ("Header missing END
card"). This script cuts that stale tail off. A copy of each file goes to the
backup folder first, and a tail that starts a real extension is never cut.

It can also write a stack's current plate solution into its viewer copy
(``<stack>_processed.fits``), moved by the crop when the copy is cropped, so
the copy and the stack agree. The viewer copy is backed up first.

Run::

    python -m astrometricslib.scripts.repair_fits_tail \\
        --backup-folder BACKUP --dry-run FILE [FILE ...]

    python -m astrometricslib.scripts.repair_fits_tail \\
        --backup-folder BACKUP FILE [FILE ...]

    python -m astrometricslib.scripts.repair_fits_tail \\
        --backup-folder BACKUP --sync-viewer-solution STACK.fits
"""

import argparse
import logging
import os
import shutil
import sys

from astropy.io import fits

from astrometricslib._internal.drivers.fits_access import read_header, stale_tail_start
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs

logger = logging.getLogger(__name__)


def repair_file(path: str, backup_folder: str, dry_run: bool = False) -> str:
    """Cut the stale tail off one file, after backing it up.

    Parameters
    ----------
    path : `str`
        The FITS file to check.
    backup_folder : `str`
        Folder that receives a copy of the file before it is cut.
    dry_run : `bool`, optional
        If True, only report what would be done.

    Returns
    -------
    outcome : `str`
        A one-line description of what was found or done.
    """
    expected_length = stale_tail_start(path)
    if expected_length is None:
        return f"{path}: no stale tail"
    extra = os.path.getsize(path) - expected_length
    if dry_run:
        return f"{path}: would cut {extra} stale bytes (keep {expected_length})"
    os.makedirs(backup_folder, exist_ok=True)
    shutil.copy2(path, os.path.join(backup_folder, os.path.basename(path)))
    stale_tail_start(path, trim=True)
    with fits.open(path, memmap=False) as hdul:
        hdul[0].header  # ruff: ignore[useless-expression] - opening the file proves it is readable again
    return f"{path}: cut {extra} stale bytes"


def sync_viewer_solution(stack_path: str, backup_folder: str, dry_run: bool = False) -> str:
    """Write a stack's current plate solution into its viewer copy.

    Parameters
    ----------
    stack_path : `str`
        The imaging stack, whose header holds the solution.
    backup_folder : `str`
        Folder that receives a copy of the viewer copy before it changes.
    dry_run : `bool`, optional
        If True, only report what would be done.

    Returns
    -------
    outcome : `str`
        A one-line description of what was done.
    """
    from astrometricslib.pipelines.stacking.stage import save_solution_in_viewer_copy
    from astrometricslib.utilities.stack_preview_path import processed_fits_path_for

    processed_path = processed_fits_path_for(stack_path)
    if not os.path.exists(processed_path):
        return f"{stack_path}: no viewer copy"
    wcs = celestial_wcs(read_header(stack_path))
    if wcs is None:
        return f"{stack_path}: the stack has no plate solution"
    if dry_run:
        return f"{processed_path}: would be given the stack's solution"
    os.makedirs(backup_folder, exist_ok=True)
    shutil.copy2(processed_path, os.path.join(backup_folder, os.path.basename(processed_path)))
    save_solution_in_viewer_copy(stack_path, wcs, replace=True)
    return f"{processed_path}: given the stack's solution"


def run_repair(argv: list[str] | None = None) -> int:
    """Run the repair from the command line.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Arguments; the process arguments when omitted.

    Returns
    -------
    exit_code : `int`
        0 when every file was handled, 1 when one could not be.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="FITS files to check for a stale tail")
    parser.add_argument(
        "--backup-folder", required=True, help="Folder that receives a copy of each changed file"
    )
    parser.add_argument("--dry-run", action="store_true", help="Report only; change nothing")
    parser.add_argument(
        "--sync-viewer-solution",
        action="append",
        default=[],
        metavar="STACK",
        help="Stack whose solution goes into its viewer copy",
    )
    arguments = parser.parse_args(argv)
    failed = False
    for path in arguments.files:
        try:
            print(repair_file(path, arguments.backup_folder, arguments.dry_run))
        except (OSError, ValueError, KeyError) as error:
            print(f"{path}: failed ({error})")
            failed = True
    for stack_path in arguments.sync_viewer_solution:
        try:
            print(sync_viewer_solution(stack_path, arguments.backup_folder, arguments.dry_run))
        except (OSError, ValueError, KeyError) as error:
            print(f"{stack_path}: failed ({error})")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run_repair())
