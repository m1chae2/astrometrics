"""Purpose: Read which frames a stack holds, and what more exposure would do.

Description: The suggestions start here. `stack_frame_ids` says which frames
of a target went into a stack. The science library says what more exposure
would do for that stack (`forecast_exposures`, which asks
``processing.stacking.check_frames``). No frame file is opened.

This library adds only what the science library does not know: how bright the
sky will be, and how long the exposures take by the clock.

Each setup is judged by its own stack. A target photographed with two cameras
has two stacks and two answers.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from astrometricslib import FilterType, PlannedExposures, Stack, Target
from wayfindinglib.analytics.result_quality.frame_observations import FrameObservation

BEST_CASE_TEXT = "This is the best case: it is not known whether the noise still falls with more exposure."
"""Said beside every forecast number of a stack whose noise floor (the noise
that stays, however long the exposure) is not known."""

CHECK_CALIBRATION_TEXT = "Check the flats and darks."
"""The advice for a stack whose noise barely falls with more exposure."""


@dataclass(frozen=True)
class StackFrames:
    """What one stack holds today.

    Parameters
    ----------
    stack : `Stack`
        The stack.
    exposure_s : `float`
        The total exposure of the stacked frames, in seconds.
    usual_exposure_s : `float`
        The frame length that holds most of that exposure, in seconds.
    more_time_helps : `bool` or `None`
        Whether as much exposure again would cut the noise usefully. ``None``
        when the noise floor is not known.
    frames : `tuple` [`FrameObservation`, ...]
        The stacked frames that were measured.
    """

    stack: Stack
    exposure_s: float
    usual_exposure_s: float
    more_time_helps: bool | None
    frames: tuple[FrameObservation, ...]


def forecast_exposures(
    astrometrics: Any,
    target: Target,
    count: int,
    exposure_s: float,
    *,
    configuration_id: str | None,
    filter_name: FilterType | None,
    sky_rate_e_per_s_per_px: float | None = None,
) -> Any:
    """Ask the science library what more exposures would do for a stack.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    target : `Target`
        The target.
    count : `int`
        How many exposures.
    exposure_s : `float`
        The length of one, in seconds.
    configuration_id : `str` or `None`
        The setup of the stack.
    filter_name : `FilterType` or `None`
        The filter of the stack.
    sky_rate_e_per_s_per_px : `float`, optional
        The sky expected. The sky of the stack's own frames when omitted.

    Returns
    -------
    forecast : `StackForecast` or `None`
        The forecast. ``None`` when there is no such stack.
    """
    planned = PlannedExposures(
        count=count,
        exposure_s=exposure_s,
        sky_rate_e_per_s_per_px=sky_rate_e_per_s_per_px,
        configuration_id=configuration_id,
        filter=filter_name,
    )
    return astrometrics.processing.stacking.check_frames(target, planned=planned).forecast


def stack_frame_ids(target: Target, stack: Stack) -> frozenset[str]:
    """List the frames of a target that went into a stack.

    They are the frames of the stack's setup and filter that were taken
    before the stack was made. The stacker may have left a few of them out
    without setting them aside.

    Parameters
    ----------
    target : `Target`
        The target.
    stack : `Stack`
        One of its stacks.

    Returns
    -------
    frame_ids : `frozenset` [`str`]
        Their ids.
    """
    made_at = stack.created_at
    return frozenset(
        target._frame_subject_id(frame)
        for frame in target.frames
        if frame.configuration_id == stack.configuration_id
        and stack.filter in (None, frame.capture.filter)
        and (made_at is None or frame.capture.started_at is None or frame.capture.started_at <= made_at)
    )


def read_stack_frames(
    astrometrics: Any,
    target: Target,
    observations: Sequence[FrameObservation],
    configuration_id: str | None = None,
) -> list[StackFrames]:
    """Read what each stack of a target holds today.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle, for the forecast.
    target : `Target`
        The target, with its stacks and frames.
    observations : `~collections.abc.Sequence` [`FrameObservation`]
        The frames of the target.
    configuration_id : `str`, optional
        Only the stacks of this setup. Those of every setup when omitted.

    Returns
    -------
    stacks : `list` [`StackFrames`]
        One for each stack whose exposure is known and whose frames were
        measured, in the target's order.
    """
    found = []
    for stack in target.stacks:
        if configuration_id not in (None, stack.configuration_id):
            continue
        frame_ids = stack_frame_ids(target, stack)
        frames = tuple(
            observation
            for observation in observations
            if observation.is_measured and observation.frame_id in frame_ids
        )
        exposure_by_length: dict[float, float] = defaultdict(float)
        for observation in frames:
            seconds = observation.capture_setting.exposure_s
            if seconds:
                exposure_by_length[seconds] += seconds
        if not exposure_by_length:
            continue
        second_more = forecast_exposures(
            astrometrics,
            target,
            1,
            1.0,
            configuration_id=stack.configuration_id,
            filter_name=stack.filter,
        )
        if second_more is None:
            continue
        found.append(
            StackFrames(
                stack=stack,
                exposure_s=second_more.exposure_s - 1.0,
                usual_exposure_s=max(exposure_by_length, key=lambda length: exposure_by_length[length]),
                more_time_helps=second_more.more_time_helps,
                frames=frames,
            )
        )
    return found
