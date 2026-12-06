"""Purpose: Leave out of photometry the frames the stack already set aside.

Description: A cloudy, trailed or off-field frame has stars that are missing,
smeared or in the wrong place. If it stays in a session, the comparison-star
choice sees stars that are missing from some frames and drops them. On M 27
on 2026-09-24, 24 of 33 frames were clouded, no star was present in every
frame, and the whole night was left without comparison stars.

Stacking's frame quality is the source of truth for which frames are bad:
the stack's set-aside check judged every frame from its stored measurements
and moved the ones it sets aside into an `_excluded` folder. Photometry
measures only the frames that remain. It does not measure the raw frames a
second time to judge them again (that took 16 s on M 27 and could disagree
with the stack). This module finds the frames an earlier stack moved into an
`_excluded` folder, using the same rule as the stacker. It moves no file.
Each skipped frame is logged with its reason, so the photometry job lists it
among its warnings (see `run_warnings`).
"""

import logging
import os
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

__all__ = ["SkippedFrame", "skip_set_aside_frames"]

logger = logging.getLogger(__name__)

ALREADY_SET_ASIDE_REASON = (
    "already set aside by the stack's cloud and target alignment check (in an _excluded folder)"
)
"""The reason given for a frame that is already in an `_excluded` folder."""

SkippedFrame = tuple[Any, str]
"""A skipped frame record and the plain-language reason it was skipped."""


def _night_of(frame: Any) -> str:
    """Name the UTC date a frame was taken, for grouping warnings.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame.

    Returns
    -------
    night : `str`
        ``YYYY-MM-DD``, or ``"unknown date"`` when the frame has no usable
        timestamp.
    """
    timestamp = getattr(frame, "timestamp", None)
    if isinstance(timestamp, datetime):
        return timestamp.astimezone(UTC).strftime("%Y-%m-%d")
    try:
        return datetime.fromtimestamp(float(timestamp), UTC).strftime("%Y-%m-%d")
    except TypeError, ValueError, OverflowError, OSError:
        return "unknown date"


def skip_set_aside_frames(
    target_id: str, frames: Sequence[Any], frames_path: str | Path
) -> tuple[list[Any], list[SkippedFrame]]:
    """Split frames into the ones photometry measures and the ones it skips.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    frames : `Sequence`
        The frames photometry would measure.
    frames_path : `str` or `Path`
        The library's frames folder, where the `_excluded` folders are found.

    Returns
    -------
    kept_frames : `list`
        The frames not set aside, in their order.
    skipped_frames : `list` [`SkippedFrame`]
        Each frame that is already in an `_excluded` folder, with its reason.
        One warning per night lists them, so the photometry job reports them.
        No frame is read to decide this.
    """
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
        find_frames_already_set_aside,
    )

    skipped = {
        frame.path: (frame, ALREADY_SET_ASIDE_REASON)
        for frame in find_frames_already_set_aside(target_id, frames, str(frames_path))
    }
    skipped_frames = [skipped[frame.path] for frame in frames if frame.path in skipped]
    kept_frames = [frame for frame in frames if frame.path not in skipped]
    _log_skipped_frames(target_id, skipped_frames, len(frames))
    return kept_frames, skipped_frames


def _log_skipped_frames(target_id: str, skipped_frames: Sequence[SkippedFrame], frame_count: int) -> None:
    """Log one warning for each night that lost frames, naming every frame.

    The warning is finished text with no arguments, so the run's warning
    collector keeps it whole and counts each night as its own warning.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    skipped_frames : `Sequence` [`SkippedFrame`]
        The skipped frames and reasons.
    frame_count : `int`
        How many frames were checked, for the sentence.
    """
    by_night: dict[str, list[SkippedFrame]] = defaultdict(list)
    for skipped in skipped_frames:
        by_night[_night_of(skipped[0])].append(skipped)
    for night, night_frames in sorted(by_night.items()):
        listing = "; ".join(f"{os.path.basename(frame.path)} ({reason})" for frame, reason in night_frames)
        text = (
            f"[{target_id}] Photometry skipped {len(night_frames)} frame(s) of the night {night} "
            f"({frame_count} frames checked in all) that the stack set aside: {listing}"
        )
        # Finished text with no arguments, so the collector keeps each
        # night's warning whole instead of merging the nights into one.
        logger.warning(text)
