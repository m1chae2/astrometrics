r"""Remake the color picture of monochrome stacks that already have one.

The color step (see `stacking/post_processing/color_from_other_stack.py`)
saves the color picture as a JPEG and as a three-plane FITS file. Color
pictures made earlier have only the JPEG, so the Image Viewer cannot measure
stars on them. This script runs the color step again, and only that step, on
the stacks you name: it does not remake the monochrome picture and never
restacks. A target's color picture is replaced only when the new one is made;
when the step is skipped or fails, the old JPEG and record are put back.

The step takes minutes per target (the record ``<stack>_color_preview.json``
holds ``runtime_seconds``). Targets are saved once, at the end, and only with
``--apply``.

Check first, then apply::

    python -m astrometricslib.scripts.remake_color_preview --all --dry-run

    python -m astrometricslib.scripts.remake_color_preview \
        --targets "M 13" --apply
"""

import argparse
import logging
import os
import shutil
import sys
import tempfile
from typing import Any

from astrometricslib import Astrometrics, configure_logging
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path
from astrometricslib.pipelines.shared.stack_preview_path import (
    color_preview_fits_path_for,
    color_preview_path_for,
    color_preview_record_path_for,
)
from astrometricslib.pipelines.stacking.post_processing.color_from_other_stack import (
    make_color_preview_for_target,
)

logger = logging.getLogger(__name__)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser, with the selection and mode options.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--targets", nargs="+", metavar="NAME", help="Target names to process.")
    selection.add_argument("--all", action="store_true", help="Every target that has a color picture.")
    parser.add_argument(
        "--missing-fits-only",
        action="store_true",
        help="Skip targets whose color picture already has its FITS file.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="List what would happen and change nothing.")
    mode.add_argument("--apply", action="store_true", help="Remake the pictures and save the targets.")
    return parser


def _old_files(stacked_path: str) -> list[str]:
    """List the color picture files of a stack that exist.

    Parameters
    ----------
    stacked_path : `str`
        The monochrome stack.

    Returns
    -------
    files : `list` [`str`]
        The JPEG, FITS and record that are on disk.
    """
    names = (
        color_preview_path_for(stacked_path),
        color_preview_fits_path_for(stacked_path),
        color_preview_record_path_for(stacked_path),
    )
    return [name for name in names if os.path.isfile(name)]


def select_stacks(
    targets: list[Any], names: list[str] | None, missing_fits_only: bool
) -> list[tuple[Any, str]]:
    """Pick the stacks whose color picture should be remade.

    Parameters
    ----------
    targets : `list`
        All targets in the library.
    names : `list` [`str`] or `None`
        Target names to keep, or `None` for every target.
    missing_fits_only : `bool`
        Keep only stacks whose color picture has no FITS file yet.

    Returns
    -------
    stacks : `list` [`tuple`]
        Each target and the path of its imaging stack, for the targets that
        have a stack on disk and a color JPEG beside it.
    """
    selected = []
    for target in targets:
        if names is not None and target.id not in names:
            continue
        stacked_path = newest_stack_path(target, spectral=False)
        if not stacked_path or not os.path.isfile(color_preview_path_for(stacked_path)):
            continue
        if missing_fits_only and os.path.isfile(color_preview_fits_path_for(stacked_path)):
            continue
        selected.append((target, stacked_path))
    return selected


def remake_one(target: Any, stacked_path: str) -> bool:
    """Run the color step on one stack, keeping the old picture if it fails.

    Parameters
    ----------
    target : `Target`
        The target that owns the stack. Its color-picture pointer is updated.
    stacked_path : `str`
        The monochrome stack.

    Returns
    -------
    made : `bool`
        `True` if a new color picture was made.
    """
    with tempfile.TemporaryDirectory(prefix="color_preview_old_") as keep:
        for name in _old_files(stacked_path):
            shutil.copy2(name, keep)
        outcome = make_color_preview_for_target(target, stacked_path)
        if outcome.made:
            return True
        for name in os.listdir(keep):
            shutil.copy2(os.path.join(keep, name), os.path.dirname(stacked_path))
        target.stacking.color_preview_image = color_preview_path_for(stacked_path)
        print(f"{target.id}: not remade ({outcome.reason}); the old picture was put back")
        return False


def main(argv: list[str] | None = None) -> int:
    """Run the remake.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    exit_code : `int`
        0 if every selected stack got a new color picture, 1 otherwise.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("remake_color_preview", level=logging.INFO, log_dir="")
    astrometrics = Astrometrics()
    everything = [
        astrometrics.targets.get(listed.id) for listed in astrometrics.targets.query(include_empty=True).items
    ]
    stacks = select_stacks([t for t in everything if t], arguments.targets, arguments.missing_fits_only)
    failures = 0
    for target, stacked_path in stacks:
        if arguments.dry_run:
            print(f"{target.id}: would remake the color picture of {os.path.basename(stacked_path)}")
        elif remake_one(target, stacked_path):
            print(f"{target.id}: color picture and FITS made")
        else:
            failures += 1
    if arguments.apply:
        astrometrics.targets._save()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
