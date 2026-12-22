"""Batch processing script that cycles through all targets in the catalog.

Performs reindexing on all targets to ensure file pointers are up to
date.

It drops the records of frames whose files are gone, so attach the frames
drive first. It changes nothing unless it is run with ``--apply``.
"""

import argparse
import logging
import sqlite3
import sys

from astrometricslib import Astrometrics, configure_logging
from astrometricslib.exceptions import FITS_READ_ERRORS, AstrometricsError


def run_batch_processing() -> None:
    """Reindex every target in the catalog, tolerating per-target errors.

    Initializes `Astrometrics`, retrieves all targets, and calls
    `Target.reindex_frames` on each in turn, saving progress after
    every successful reindex.

    Notes
    -----
    Exceptions raised while processing an individual target are caught
    and recorded rather than propagated, so that a single failing
    target does not halt the batch run.
    """
    # Configure logging to output Siril stacking details to stdout
    configure_logging("reindex_all_targets", level=logging.INFO, log_dir="", console_stream=sys.stdout)

    print("Initializing Astrometrics...")
    astrometrics = Astrometrics()

    targets = astrometrics.targets.query(include_empty=True).items
    if not targets:
        print("No targets found in the database catalog.")
        return

    print(f"Found {len(targets)} targets in the catalog.")

    success_count = 0
    failed_targets = []

    for target in targets:
        try:
            print("\n==========================================")
            print(f"REINDEXING TARGET: {target.id}")
            print("==========================================")
            astrometrics.targets.frames.scan(target, prune_missing=True)
            success_count += 1
        except (AstrometricsError, sqlite3.Error, *FITS_READ_ERRORS) as err:
            print(f"\n[ERROR] Failed to process target '{target.id}': {err}")
            failed_targets.append((target.id, str(err)))
            # Continue to next target

    print("\n==========================================")
    print("BATCH PROCESSING RUN COMPLETE")
    print(f"Successful targets: {success_count}")
    print(f"Failed targets: {len(failed_targets)}")
    if failed_targets:
        print("\nFailed Targets Summary:")
        for name, reason in failed_targets:
            print(f"  - {name}: {reason}")
    print("==========================================")


def main() -> None:
    """Reindex only when the user asks for it with ``--apply``."""
    parser = argparse.ArgumentParser(description="Read the frame folders of every target again.")
    parser.add_argument(
        "--apply", action="store_true", help="make the change; attach the frames drive before you use it"
    )
    if not parser.parse_args().apply:
        print(
            "Nothing was changed. With --apply, this drops the records of every frame whose file is missing. "
            "Attach the frames drive first."
        )
        return
    run_batch_processing()


if __name__ == "__main__":
    main()
