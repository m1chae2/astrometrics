r"""Move frames the stacking pipeline set aside back into their targets.

Before each stack, the pipeline moves frames with clouds or trailed stars
into a folder named `_excluded` next to them (see
`stacking/pre_processing/frame_set_aside.py`). Each such folder holds
`excluded_frames.json`, which says where every frame came from and what was
measured. This script lists those frames and, with ``--apply``, puts them
back with ``targets.frames.restore``. That includes frames a person excluded.

A restored frame joins the next stack and stays in it, even when it fails the
stacker's check. ``targets.frames.exclude`` takes it out again.

Check first, then apply::

    python -m astrometricslib.scripts.restore_excluded_frames

    python -m astrometricslib.scripts.restore_excluded_frames \
        --targets "M 52 - Bubble Nebula" --apply
"""

import argparse
import logging
import sys
from pathlib import Path

from astrometricslib import Astrometrics, configure_logging

logger = logging.getLogger(__name__)


def _build_argument_parser() -> argparse.ArgumentParser:
    """Construct the command-line parser for this script.

    Returns
    -------
    parser : `argparse.ArgumentParser`
        The parser, with ``--targets`` and ``--apply``.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--targets",
        nargs="+",
        default=None,
        help="Target ids to look at. Default: every target.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Move the frames back and save the targets. Without it, only list them.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """List, and optionally restore, the frames set aside for each target.

    Parameters
    ----------
    argv : `list` [`str`], optional
        Command-line arguments; default is the process's own.

    Returns
    -------
    exit_code : `int`
        0 on success.
    """
    arguments = _build_argument_parser().parse_args(argv)
    configure_logging("restore_excluded_frames", level=logging.INFO, log_dir="")

    astrometrics = Astrometrics()
    target_ids = arguments.targets or [target.id for target in astrometrics.targets.query().items]

    total = 0
    touched = 0
    for target_id in target_ids:
        target = astrometrics.targets.get(target_id)
        if target is None:
            logger.info("%s: no such target.", target_id)
            continue
        excluded = astrometrics.targets.frames.query(target, status="excluded")
        total += len(excluded)
        if excluded:
            logger.info("%s: %d frame(s) set aside", target_id, len(excluded))
        for frame in excluded:
            logger.info("    %s  %s: %s", Path(frame.path).name, frame.exclusion.kind, frame.exclusion.reason)
        if arguments.apply and excluded:
            restored = astrometrics.targets.frames.restore(excluded)
            logger.info("    restored %d frame(s)", len(restored))
            touched += bool(restored)

    if arguments.apply:
        logger.info("Restored frames for %d target(s).", touched)
    else:
        logger.info("%d frame(s) set aside in all. Nothing moved (use --apply to restore).", total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
