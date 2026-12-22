"""Purpose: Choose a target's frames, for ``targets.frames.query``.

Description: `query_frames` is the owner of ``TargetFrames.query``. It keeps
the frames of a target that pass every filter given: the observing night, a
time range, the filter and the observatory configuration. A filter that is
left out hides nothing, so spectral frames and frames with no start time are
listed too. The excluded frames are chosen with ``status="excluded"``: the
target's own frame list no longer holds them, so their records are read from
the target's `_excluded` folders.
"""

import os
from datetime import date
from typing import Any, Literal

from astrometricslib.foundation.arguments import TimeInput, check_choice, check_limit, to_epoch_seconds
from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared.target_frames import night_text

__all__ = ["FRAME_ORDERS", "FRAME_STATUSES", "query_frames"]

FRAME_STATUSES = ("included", "excluded")
"""The states a frame can be in, as `query_frames` filters them."""

FRAME_ORDERS = ("newest", "name")
"""The orders `query_frames` sorts by, besides oldest first."""


def query_frames(
    target: Target,
    config: Any,
    *,
    night: str | date | None = None,
    since: TimeInput | None = None,
    until: TimeInput | None = None,
    filter: FilterType | str | None = None,
    configuration: ObservatoryConfiguration | None = None,
    status: Literal["included", "excluded"] = "included",
    order_by: Literal["newest", "name"] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[FrameRecord]:
    """Pick a target's frames.

    Parameters
    ----------
    target : `Target`
        The target.
    config : `AppConfiguration`
        The settings: the frames folder and the camera profiles.
    night : `str` or `date`, optional
        Only frames of this observing night, ``YYYY-MM-DD``.
    since, until : `TimeInput`, optional
        Only frames that began in this time range (no zone means UTC).
    filter : `FilterType` or `str`, optional
        Only frames taken through this filter, ignoring case.
    configuration : `ObservatoryConfiguration`, optional
        Only frames taken with this equipment.
    status : `str`, optional
        ``"included"``, the frames the target uses, or ``"excluded"``.
    order_by : `str`, optional
        ``"newest"`` or ``"name"``. Left out, oldest first.
    limit : `int` or `None`, optional
        The most frames to return. `None` returns every match, and 0 none,
        only the ``total``.
    offset : `int`, optional
        How many matches to skip first.

    Returns
    -------
    frames : `Page` [`FrameRecord`]
        The matching frames. A frame with no start time comes last, and a
        night or a time range leaves it out.

    Notes
    -----
    Raises `InvalidArgumentError` if a time cannot be read, a choice is
    unknown, or ``limit`` or ``offset`` is out of range.
    """
    from astrometricslib.pipelines.shared.equipment import frame_matches
    from astrometricslib.pipelines.shared.quality.frame_selection import filter_matches
    from astrometricslib.pipelines.stacking.frame_status import list_set_aside_frames_with_reasons
    from astrometricslib.utilities.observing_night import observing_night_id

    check_choice("status", status, FRAME_STATUSES)
    if order_by is not None:
        check_choice("order_by", order_by, FRAME_ORDERS)
    check_limit(limit, 0, None)
    check_limit(offset, 0, None, name="offset", allow_none=False)
    earliest, latest = to_epoch_seconds(since, "since"), to_epoch_seconds(until, "until")
    wanted_night = night_text(night)
    timed_only = wanted_night is not None or earliest is not None or latest is not None

    def began(frame: FrameRecord) -> float | None:
        """Give the frame's start time in Unix seconds.

        Returns
        -------
        began : `float` or `None`
            The time, or `None` when the frame has none.
        """
        return frame.capture._started_unix

    def passes(frame: FrameRecord) -> bool:
        """Say whether the frame passes every filter.

        Returns
        -------
        passes : `bool`
            `True` when it does.
        """
        if filter is not None and not filter_matches(frame.capture.filter, filter):
            return False
        if timed_only:
            start = began(frame)
            if start is None or (earliest is not None and start < earliest):
                return False
            if latest is not None and start > latest:
                return False
            if wanted_night is not None and observing_night_id(start) != wanted_night:
                return False
        return configuration is None or frame_matches(frame, configuration, config)

    source = target.frames if status == "included" else list_set_aside_frames_with_reasons(target, config)
    frames = [frame for frame in source if passes(frame)]
    if order_by == "name":
        frames.sort(key=lambda frame: os.path.basename(frame.path).lower())
    else:
        sign = -1.0 if order_by == "newest" else 1.0
        frames.sort(key=lambda frame: (began(frame) is None, sign * (began(frame) or 0.0)))
    return Page.of(frames, offset=offset, limit=limit)
