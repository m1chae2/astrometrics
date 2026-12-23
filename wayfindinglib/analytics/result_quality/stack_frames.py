"""Purpose: Read which frames a stack holds, and what more exposure would do.

Description: The suggestions start here.
`read_stack_frames` lists the frames of each stack from the stored
measurement rows of the run that made it. The science library then says what
more exposure would do for that stack (`forecast_exposures`, which asks
``processing.stacking.check_frames``). No frame file is opened.

This library adds only what the science library does not know: how bright the
sky will be, and how long the exposures take by the clock.

Each setup is judged by its own stack. A target photographed with two cameras
has two stacks and two answers.
"""

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import FilterType, PlannedExposures, Target
from astrometricslib.reports import QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.frame_observations import SKY_RATE_METRIC

FRAMES_STACKED_METRIC = "stacking.frames_stacked_count"
"""Every stacking run stores this row, so the newest one names the run that
made the stack."""

FRAME_WEIGHT_METRIC = "stacking.frame_weight"
"""A run stores one such row for each frame it stacked."""

BEST_CASE_TEXT = "This is the best case: it is not known whether the noise still falls with more exposure."
"""Said beside every forecast number of a stack whose noise floor (the noise
that stays, however long the exposure) is not known."""

CHECK_CALIBRATION_TEXT = "Check the flats and darks."
"""The advice for a stack whose noise barely falls with more exposure."""


class StackFrames(BaseModel):
    """What one setup's stack holds today, and what as much again would do.

    Parameters
    ----------
    stack_subject_id : `str`
        The stack's id in the measurement store.
    configuration_id : `str` or `None`
        The setup the stack was made with.
    filter : `FilterType` or `None`
        The filter of its frames.
    exposure_s : `float`
        The total exposure of the stacked frames, in seconds.
    usual_exposure_s : `float`
        The frame length that holds most of that exposure, in seconds.
    usual_sky_e_per_s_per_px : `float` or `None`
        The median sky rate of the stacked frames. ``None`` when it was not
        measured.
    noise_ratio_of_doubling : `float`
        The noise after as much exposure again, over the noise now.
    more_time_helps : `bool` or `None`
        Whether that is a useful cut. ``None`` when the noise floor is not
        known.
    frame_ids : `tuple` [`str`, ...]
        The stacked frames.
    made_at : `datetime.datetime` or `None`
        When the run that made the stack stored its measurements.
    """

    model_config = ConfigDict(frozen=True)

    stack_subject_id: str
    configuration_id: str | None = None
    filter: FilterType | None = None
    exposure_s: float = Field(gt=0.0)
    usual_exposure_s: float = Field(gt=0.0)
    usual_sky_e_per_s_per_px: float | None = None
    noise_ratio_of_doubling: float = Field(gt=0.0, lt=1.0)
    more_time_helps: bool | None = None
    frame_ids: tuple[str, ...] = ()
    made_at: datetime | None = None

    @property
    def noise_cut_of_doubling(self) -> float:
        """Give the noise that as much exposure again would remove.

        Returns
        -------
        cut : `float`
            The cut, as a fraction of the noise now.
        """
        return 1.0 - self.noise_ratio_of_doubling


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


@dataclass(frozen=True)
class StackMembers:
    """The frames of one stack.

    Parameters
    ----------
    stack : `Stack`
        The stack.
    subject_id : `str`
        The stack's id in the measurement store.
    made_at : `datetime.datetime`
        When the run that made the stack stored its measurements.
    frame_ids : `tuple` [`str`, ...]
        The stacked frames.
    """

    stack: Any
    subject_id: str
    made_at: datetime
    frame_ids: tuple[str, ...]


def stack_members(target: Target, rows: Iterable[QualityMeasurement]) -> list[StackMembers]:
    """List the frames of each stack of a target.

    They come from the measurement rows of the run that made the stack.

    Parameters
    ----------
    target : `Target`
        The target, with its stacks and frames.
    rows : `Iterable` [`QualityMeasurement`]
        The target's newest stack-level and frame-level rows.

    Returns
    -------
    members : `list` [`StackMembers`]
        One for each stack whose run is known, in the target's order.
    """
    newest_by_stack: dict[str, QualityMeasurement] = {}
    frames_by_run: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if row.value is None or row.subject.variant is not None:
            continue
        if row.metric == FRAMES_STACKED_METRIC and row.subject.level == SubjectLevel.STACK:
            newest_by_stack[row.subject.subject_id] = row
        elif row.metric == FRAME_WEIGHT_METRIC:
            frames_by_run[row.run_id].append(row.subject.subject_id)
    setup_by_frame = {target._frame_subject_id(frame): frame.configuration_id for frame in target.frames}
    found = []
    for stack in target.stacks:
        # A stack's rows are filed under the same kind of name as a frame's.
        subject_id = target._frame_subject_id(stack.stacked_image)
        newest = newest_by_stack.get(subject_id)
        if newest is None:
            continue
        # One run can stack several setups, so only this setup's frames count.
        frame_ids = tuple(
            frame_id
            for frame_id in frames_by_run[newest.run_id]
            if frame_id in setup_by_frame and setup_by_frame[frame_id] == stack.configuration_id
        )
        found.append(StackMembers(stack, subject_id, newest.measured_at, frame_ids))
    return found


def read_stack_frames(
    astrometrics: Any, target: Target, rows: Sequence[QualityMeasurement]
) -> list[StackFrames]:
    """Read what each setup's stack of a target holds today.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle, for the forecast.
    target : `Target`
        The target, with its stacks and frames.
    rows : `Sequence` [`QualityMeasurement`]
        The target's newest stack-level and frame-level rows.

    Returns
    -------
    stacks : `list` [`StackFrames`]
        One for each stack whose frames are known, in the target's order.
    """
    sky_by_frame = {
        row.subject.subject_id: row.value
        for row in rows
        if row.metric == SKY_RATE_METRIC and row.value is not None and row.subject.variant is None
    }
    seconds_by_frame = {target._frame_subject_id(frame): frame.capture.exposure_s for frame in target.frames}
    found = []
    for members in stack_members(target, rows):
        stack = members.stack
        exposure_by_length: dict[float, float] = defaultdict(float)
        for frame_id in members.frame_ids:
            seconds = seconds_by_frame[frame_id]
            if seconds:
                exposure_by_length[float(seconds)] += float(seconds)
        if not exposure_by_length:
            continue
        exposure_s = math.fsum(exposure_by_length.values())
        doubled = forecast_exposures(
            astrometrics,
            target,
            1,
            exposure_s,
            configuration_id=stack.configuration_id,
            filter_name=stack.filter,
        )
        if doubled is None:
            continue
        skies = [sky_by_frame[frame_id] for frame_id in members.frame_ids if frame_id in sky_by_frame]
        found.append(
            StackFrames(
                stack_subject_id=members.subject_id,
                configuration_id=stack.configuration_id,
                filter=stack.filter,
                exposure_s=exposure_s,
                usual_exposure_s=max(exposure_by_length, key=lambda length: exposure_by_length[length]),
                usual_sky_e_per_s_per_px=statistics.median(skies) if skies else None,
                noise_ratio_of_doubling=doubled.noise_ratio,
                more_time_helps=doubled.more_time_helps,
                frame_ids=members.frame_ids,
                made_at=members.made_at,
            )
        )
    return found
