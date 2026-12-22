r"""Set up the offline catalogs: Skiff, IAU names, VSX, OpenNGC, Stellarium and more.

Eight files in the app's catalogs folder (``~/.cache/astrometrics/catalogs``
on Linux, ``%LOCALAPPDATA%\astrometrics\Cache\catalogs`` on Windows) let the
pipelines name stars, give comparison spectral types and find known variable
stars with no network call:

- ``skiff/mktypes.dat``, the Skiff catalog of MK spectral types (VizieR B/mk,
  97 MB, pinned by size and SHA-256 checksum).
- ``iau/IAU-CSN.txt``, the IAU Working Group on Star Names list (about 70 kB).
- ``vsx/vsx_csv.dat``, the AAVSO variable star index (VizieR
  B/vsx, about 1 GB).
- ``openngc/NGC.csv`` and ``openngc/addendum.csv``, the OpenNGC list of
  galaxies and nebulae (about 4 MB, pinned by size).
- ``stellarium/catalog.txt``, Stellarium's list of deep-sky objects, for the
  shapes of nebulae (12 MB, pinned by size and checksum).
- ``hipparcos/hip_main.dat``, the Hipparcos main catalog (VizieR I/239,
  53 MB, pinned by size).
- ``bsc/catalog.gz``, the Bright Star Catalogue (VizieR V/50, 574 kB, kept
  compressed).

A file that is already there and good is kept: nothing is downloaded. A
download is checked before it is put in place, and one that fails is deleted.
After a file is set up, its compact search cache is built (a minute or so
for Skiff and VSX) so the first run does not wait. If a source cannot be
reached the others are still set up, and the script exits with 1.

Run::

    python -m astrometricslib.scripts.set_up_offline_catalogs --check
    python -m astrometricslib.scripts.set_up_offline_catalogs
    python -m astrometricslib.scripts.set_up_offline_catalogs --only vsx \
        --force

``--check`` changes nothing and downloads nothing. It prints the state of each
file and exits with 0 only when all of them are ready. ``--force`` downloads
the chosen files again even when they are good (for example to get a newer
VSX). ``--only`` limits the work to ``skiff``, ``iau``, ``vsx``, ``openngc``, ``openngc_addendum``,
``stellarium``, ``hipparcos`` or ``bsc``.
"""

import argparse
import sys
from collections.abc import Sequence

from astrometricslib._internal.drivers.local_catalogs.catalog_files import (
    CATALOG_FILES,
    Opener,
    check_catalog_file,
    set_up_catalogs,
)


class _ProgressPrinter:
    """Print a setup's progress in steps of ten percent."""

    def __init__(self) -> None:
        """Start before the first step."""
        self.last_message = ""
        self.last_step = -1

    def __call__(self, percent: int, message: str) -> None:
        """Print a line when the work reaches a new step or does something new.

        Parameters
        ----------
        percent : `int`
            How far the file is, out of 100.
        message : `str`
            What is being done.
        """
        step = percent // 10
        if message != self.last_message or step != self.last_step:
            self.last_message = message
            self.last_step = step
            print(f"{percent:3d}%  {message}", flush=True)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="Report the state of each file; change nothing.")
    parser.add_argument(
        "--force", action="store_true", help="Download the chosen files again even when they are good."
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=[catalog_file.key for catalog_file in CATALOG_FILES],
        help="Work on this catalog only (repeat for more). Default: all.",
    )
    parser.add_argument("--folder", help="The catalogs folder. Default: the app's catalogs folder.")
    return parser


def main(argv: Sequence[str] | None = None, opener: Opener | None = None) -> int:
    """Check or set up the offline catalogs.

    Parameters
    ----------
    argv : `~collections.abc.Sequence` [`str`], optional
        Command-line arguments. Default: ``sys.argv[1:]``.
    opener : `Opener`, optional
        Opens a download address. Default: the app's download gateway. Tests
        pass a stand-in so that nothing touches the network.

    Returns
    -------
    exit_code : `int`
        0 when every chosen catalog is ready, 1 when one is not (with
        ``--check``) or a setup failed.
    """
    arguments = _build_argument_parser().parse_args(argv)
    chosen = [
        catalog_file
        for catalog_file in CATALOG_FILES
        if not arguments.only or catalog_file.key in arguments.only
    ]
    if arguments.check:
        all_ready = True
        for catalog_file in chosen:
            status = check_catalog_file(catalog_file, arguments.folder)
            all_ready = all_ready and status.ready
            print(f"{catalog_file.label} ({catalog_file.approximate_size})")
            print(f"  file:  {status.path if status.present else 'not installed'}")
            print(f"  state: {'ready' if status.ready else status.problem}")
        return 0 if all_ready else 1
    failures = set_up_catalogs(chosen, arguments.folder, opener, _ProgressPrinter(), arguments.force)
    for key, message in failures.items():
        print(f"{key} setup failed: {message}", file=sys.stderr)
    if not failures:
        print("The offline catalogs are set up.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
