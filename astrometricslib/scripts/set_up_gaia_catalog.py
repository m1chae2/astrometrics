r"""Set up the local Gaia DR3 star catalog: all stars brighter than G = 18.

The catalog is one file, ``gaia/gaia_dr3.db`` in the app's catalogs folder
(``~/.cache/astrometrics/catalogs`` on Linux,
``%LOCALAPPDATA%\astrometrics\Cache\catalogs`` on Windows). It holds the
stars north of declination -45 degrees, so that the pipelines and the
Planetarium can name them without the network.

It is built from STScI's public copy of Gaia on Amazon S3. No account is
needed. About 65 GB are downloaded and about 11 GB are kept, so give it an
evening. It may be stopped at any time (Ctrl+C) and started again: a source
file is stored whole or not at all, and stored files are not downloaded again.
The part that is downloaded can be used at once. The work runs at low
priority.

Reading the source files needs the package ``pyarrow``, which must not be in
the app's environment: with lazy imports on, ``pandas`` then fails to import
and the app does not start. So the download runs in a temporary environment of
its own. Reading the finished catalog needs no ``pyarrow``, and neither does
``--check``.

Run::

    build/linux/setup_offline_catalogs.sh --gaia
    build/linux/setup_offline_catalogs.sh --gaia --check

On Windows, in PowerShell::

    uv run --isolated --frozen --no-default-groups --with pyarrow==27.0.0 `
        python -m astrometricslib.scripts.set_up_gaia_catalog

``--check`` changes nothing and downloads nothing. It prints how far the
download has come and exits with 0 only when the catalog is complete.
``--workers`` sets how many source files are downloaded at the same time.
``--only 5/8283`` downloads one source file (a HEALPix level and pixel), to
try the script.
"""

import argparse
import importlib.util
import logging
import signal
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from astrometricslib._internal.drivers.local_catalogs import gaia_catalog, gaia_download
from astrometricslib.exceptions import ConflictError
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.logging import configure_logging
from astrometricslib.foundation.system import lower_process_priority

LOW_PRIORITY_NICENESS = 10
"""How much the script lowers its own priority."""

DECODE_THREADS = 2
"""The most processor threads ``pyarrow`` uses to unpack the columns."""

PYARROW_REQUIREMENT = "pyarrow==27.0.0"
"""The package the download adds to its own temporary environment."""


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="Report the state; change nothing.")
    parser.add_argument(
        "--workers",
        type=int,
        default=gaia_download.DEFAULT_WORKERS,
        help="Source files downloaded at the same time (default %(default)s).",
    )
    parser.add_argument(
        "--only",
        action="append",
        metavar="LEVEL/PIXEL",
        help="Download only this piece of sky (repeat for more). Default: all.",
    )
    parser.add_argument("--folder", help="The catalogs folder. Default: the app's catalogs folder.")
    return parser


def _duration(seconds: float) -> str:
    """Write a time as hours and minutes.

    Parameters
    ----------
    seconds : `float`
        The time.

    Returns
    -------
    text : `str`
        For example ``"2 h 5 min"``.
    """
    minutes = max(1, round(seconds / 60))
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _print_state(state: gaia_catalog.CatalogState | None) -> None:
    """Print how far the download has come.

    Parameters
    ----------
    state : `~gaia_catalog.CatalogState` or `None`
        The catalog, or `None` when there is none.
    """
    if state is None:
        print("Gaia catalog: not installed.")
        return
    print(f"Gaia catalog: {state.path}")
    print(f"  files:      {state.files_done:,} of {state.files_total:,}")
    print(f"  stars:      {state.stars:,}")
    print(f"  on disk:    {state.stored_bytes / 1e9:.2f} GB")
    print(f"  downloaded: {state.fetched_bytes / 1e9:.2f} GB")
    print(f"  state:      {'complete' if state.complete else 'not complete (run again to go on)'}")


def _print_file(outcome: gaia_download.FileOutcome) -> None:
    """Print one line for a source file.

    Parameters
    ----------
    outcome : `~gaia_download.FileOutcome`
        What became of it.
    """
    state = outcome.state
    label = outcome.name.removesuffix(".parquet")
    line = f"{datetime.now():%H:%M:%S} [{state.files_done:,}/{state.files_total:,} files] {label}: "
    if outcome.error:
        print(line + f"FAILED: {outcome.error}", flush=True)
        return
    line += (
        f"{outcome.stars:,} stars | {state.stars:,} stars in all | "
        f"{state.fetched_bytes / 1e9:.2f} of about {outcome.expected_fetched_bytes / 1e9:.0f} GB read | "
        f"{state.stored_bytes / 1e9:.2f} GB stored | {outcome.bytes_per_second / 1e6:.1f} MB/s"
    )
    if outcome.seconds_left is not None:
        line += f" | about {_duration(outcome.seconds_left)} left"
    print(line, flush=True)


def _interrupt(_signal_number: int, _frame: Any) -> None:
    """Treat a request to end as Ctrl+C, so the download ends cleanly.

    Raises
    ------
    KeyboardInterrupt
        Always.
    """
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None, fetch: gaia_download.Fetch | None = None) -> int:
    """Check or download the Gaia catalog.

    Parameters
    ----------
    argv : `~collections.abc.Sequence` [`str`], optional
        Command-line arguments. Default: ``sys.argv[1:]``.
    fetch : `~gaia_download.Fetch`, optional
        Reads from the copy. Default: the app's gateway. Tests pass a stand-in
        so that nothing touches the network.

    Returns
    -------
    exit_code : `int`
        0 when what was asked for is stored, 1 when the catalog is not ready
        (with ``--check``) or the download stopped early or lost a file, 2
        when it could not start, 130 when it was interrupted.
    """
    arguments = _build_argument_parser().parse_args(argv)
    if arguments.check:
        state = gaia_catalog.read_catalog_state(arguments.folder)
        _print_state(state)
        return 0 if state is not None and state.complete else 1
    if arguments.workers < 1:
        print("--workers must be 1 or more.", file=sys.stderr)
        return 2
    if importlib.util.find_spec("pyarrow") is None:
        print(
            "This download needs pyarrow, which the app's environment leaves out on purpose. Run "
            "build/linux/setup_offline_catalogs.sh --gaia, or: uv run --isolated --frozen "
            f"--no-default-groups --with {PYARROW_REQUIREMENT} python -m "
            "astrometricslib.scripts.set_up_gaia_catalog",
            file=sys.stderr,
        )
        return 2

    import pyarrow

    pyarrow.set_cpu_count(DECODE_THREADS)
    pyarrow.set_io_thread_count(DECODE_THREADS)
    configure_logging("set_up_gaia_catalog", level=logging.WARNING, log_dir="")
    lower_process_priority(LOW_PRIORITY_NICENESS)
    signal.signal(signal.SIGTERM, _interrupt)

    print("Downloading the Gaia catalog. Ctrl+C stops it; run the same command again to go on.", flush=True)
    try:
        summary = gaia_download.download_gaia_catalog(
            arguments.folder,
            workers=arguments.workers,
            only=arguments.only,
            on_file=_print_file,
            fetch=fetch,
        )
    except KeyboardInterrupt:
        print("\nStopped. Every finished file is kept; run the same command again to go on.")
        return 130
    except (ConflictError, ExternalServiceError, ValueError) as error:
        print(f"The download could not start: {error}", file=sys.stderr)
        return 2

    print(f"\nStored {summary.stored:,} files in {_duration(summary.seconds)}.")
    if summary.failed:
        print(f"{len(summary.failed)} file(s) could not be read; run again to fetch them.")
    if summary.stopped_reason:
        print(f"Stopped early: {summary.stopped_reason}")
    _print_state(summary.state)
    return 1 if summary.failed or summary.stopped_reason else 0


if __name__ == "__main__":
    sys.exit(main())
