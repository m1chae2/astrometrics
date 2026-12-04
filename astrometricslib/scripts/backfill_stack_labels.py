r"""Write the small labels file for stacks that were named before it existed.

An astrometry run names the stars of a stack and saves two files beside it:
the full record, ``<stack>_identification.json``, and the small
``<stack>_labels.json``, which holds only the matched stars that have a
library id (see `utilities/stack_labels.py`). The image viewer shows names
from the small file only. A stack named before the small file existed has
only the full record, so it looks unnamed.

This script writes the small file from the full record. It calls the same
function an astrometry run uses, so the file is exactly what a run would
write for that record: the matched stars with a library id, the ``complete``
flag, the versions, and no job id (the job that made the record is not known
here).

It walks the ``lights`` folder under the stacks path and the one under the
frames path (old stacks live in the second one), and looks at each
``*_identification.json`` file. It skips, and counts, a record when:

* its stack file is missing,
* the record is out of date or cannot be read (the stack changed since the
  record was saved), or
* the stack already has a current labels file (unless ``--rewrite`` is given).

With ``--rewrite``, a current labels file is written again too, still only from
a current record. The labels writer keeps one detection per catalog star, so
this cleans labels that name the same star twice without a new astrometry run.

It never changes a stack, a full record or the database, and it asks no
catalog or network. A second run writes nothing new.

Check first, then run::

    .venv/bin/python -m astrometricslib.scripts.backfill_stack_labels --dry-run

    .venv/bin/python -m astrometricslib.scripts.backfill_stack_labels

To rewrite labels files that are already current (for example to remove
duplicate star ids)::

    .venv/bin/python -m astrometricslib.scripts.backfill_stack_labels --rewrite
"""

import argparse
import logging
import os
import sys
from collections import Counter
from collections.abc import Iterable

from astrometricslib import configure_logging
from astrometricslib.foundation.config import get_configuration
from astrometricslib.pipelines.astrometry.processing.stack_identification import (
    IDENTIFICATION_SIDECAR_SUFFIX,
    _save_labels,
    labels_are_current,
    read_stack_identification,
)
from astrometricslib.utilities.stack_labels import labels_path_for, read_labels_record

logger = logging.getLogger(__name__)

# Outcomes counted in the summary.
WRITTEN = "written"
WOULD_WRITE = "would write"
SKIP_NO_STACK = "skipped: the stack file is missing"
SKIP_STALE = "skipped: the identification is out of date or unreadable"
SKIP_CURRENT = "skipped: the labels file is already current"
FAILED = "failed: the labels file could not be written"


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser, with the folder and mode options.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--folder",
        action="append",
        metavar="FOLDER",
        help="A folder to search instead of the configured ones. May be given more than once.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="List what would be written and write nothing."
    )
    parser.add_argument(
        "--rewrite",
        action="store_true",
        help="Write the labels file again even when it is current (still only from a current record).",
    )
    return parser


def default_folders() -> list[str]:
    """List the folders that can hold stacks, from the configuration.

    Returns
    -------
    folders : `list` [`str`]
        The ``lights`` folder under the stacks path, then the one under the
        frames path, each only if it exists and only once.
    """
    configuration = get_configuration()
    folders: list[str] = []
    seen: set[str] = set()
    for root in (configuration.get_stacks_path(), configuration.get_frames_path()):
        lights = os.path.join(str(root), "lights")
        real = os.path.realpath(lights)
        if os.path.isdir(lights) and real not in seen:
            seen.add(real)
            folders.append(lights)
    return folders


def find_identification_files(folders: Iterable[str]) -> list[str]:
    """Find every saved identification record under some folders.

    Parameters
    ----------
    folders : `iterable` [`str`]
        The folders to walk.

    Returns
    -------
    paths : `list` [`str`]
        The ``*_identification.json`` files, sorted, each listed once.
    """
    found: set[str] = set()
    for folder in folders:
        for directory, _, names in os.walk(folder):
            found.update(
                os.path.join(directory, name)
                for name in names
                if name.endswith(IDENTIFICATION_SIDECAR_SUFFIX)
            )
    return sorted(found)


def stack_path_for(identification_path: str) -> str:
    """Give the stack file an identification record belongs to.

    Parameters
    ----------
    identification_path : `str`
        The ``<stack>_identification.json`` file.

    Returns
    -------
    stack_path : `str`
        ``<stack>.fits``, in the same folder. It may not exist.
    """
    return identification_path.removesuffix(IDENTIFICATION_SIDECAR_SUFFIX) + ".fits"


def backfill_one(identification_path: str, dry_run: bool, rewrite: bool = False) -> str:
    """Write the labels file for one saved identification, if it needs one.

    Parameters
    ----------
    identification_path : `str`
        The ``<stack>_identification.json`` file.
    dry_run : `bool`
        If `True`, decide but write nothing.
    rewrite : `bool`, optional
        If `True`, write the file even when the labels are current.

    Returns
    -------
    outcome : `str`
        One of the module's outcome texts: `WRITTEN`, `WOULD_WRITE`,
        `SKIP_NO_STACK`, `SKIP_STALE`, `SKIP_CURRENT` or `FAILED`.
    """
    stack_path = stack_path_for(identification_path)
    if not os.path.isfile(stack_path):
        return SKIP_NO_STACK
    identification = read_stack_identification(stack_path)
    if identification is None:
        return SKIP_STALE
    if not rewrite and labels_are_current(stack_path):
        return SKIP_CURRENT
    if dry_run:
        return WOULD_WRITE
    _save_labels(stack_path, identification)
    # The save logs a failure and carries on, so check that the file is there.
    return WRITTEN if read_labels_record(stack_path) is not None else FAILED


def backfill_labels(folders: Iterable[str], dry_run: bool, rewrite: bool = False) -> Counter[str]:
    """Backfill the labels file of every stack under some folders.

    Parameters
    ----------
    folders : `iterable` [`str`]
        The folders to walk.
    dry_run : `bool`
        If `True`, write nothing and report what would be written.
    rewrite : `bool`, optional
        If `True`, also rewrite labels files that are current.

    Returns
    -------
    counts : `collections.Counter` [`str`, `int`]
        How many records had each outcome.
    """
    counts: Counter[str] = Counter()
    for identification_path in find_identification_files(folders):
        outcome = backfill_one(identification_path, dry_run, rewrite)
        counts[outcome] += 1
        if outcome in (WRITTEN, WOULD_WRITE, FAILED):
            print(f"{outcome}: {labels_path_for(stack_path_for(identification_path))}")
    return counts


def main(argv: list[str] | None = None) -> int:
    """Run the backfill.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    exit_code : `int`
        0 if every file that needed writing was written (or would be), 1 if
        a write failed.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("backfill_stack_labels", level=logging.WARNING, log_dir="")
    folders = arguments.folder or default_folders()
    print("Searching: " + (", ".join(folders) if folders else "(no folders)"))
    counts = backfill_labels(folders, arguments.dry_run, arguments.rewrite)
    print("Summary:")
    for outcome in (WRITTEN, WOULD_WRITE, SKIP_NO_STACK, SKIP_STALE, SKIP_CURRENT, FAILED):
        if counts[outcome]:
            print(f"  {outcome}: {counts[outcome]}")
    if not counts:
        print("  no identification files found")
    return 1 if counts[FAILED] else 0


if __name__ == "__main__":
    sys.exit(main())
