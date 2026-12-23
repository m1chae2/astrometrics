"""Purpose: Read which frames a stack holds, and what more exposure would do.

Description: Tonight's ranking, the target report and the Integration Goal all
start here. `read_stack_frames` lists the frames of each stack from the stored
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
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import FilterType, PlannedExposures, Target
from astrometricslib.reports import QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.efficiency import SKY_RATE_METRIC

FRAMES_STACKED_METRIC = "stacking.frames_stacked_count"
"""Every stacking run stores this row, so the newest one names the run that
made the stack."""

FRAME_WEIGHT_METRIC = "stacking.frame_weight"
"""A run stores one such row for each frame it stacked."""

NOISE_RATIO_METRIC = "stacking.measured_to_predicted_noise_ratio"
"""The stack's measured noise over the noise its frames predict."""

POINT_SOURCE_DEPTH_METRIC = "stacking.point_source_depth_5sigma_mag"
"""The faintest star the stack shows at 5 sigma, in magnitudes."""

SURFACE_BRIGHTNESS_LIMIT_METRIC = "stacking.surface_brightness_limit_3sigma_10arcsec_mag_per_arcsec2"
"""The faintest surface brightness the stack shows at 3 sigma."""

NORMALIZED_NOISE_METRIC = "stacking.empty_aperture_noise_normalized"
"""The stack's noise as a fraction of the reference stars' brightness."""

PINNED_STACK_METRICS = {
    NORMALIZED_NOISE_METRIC: 3,
    POINT_SOURCE_DEPTH_METRIC: 1,
    SURFACE_BRIGHTNESS_LIMIT_METRIC: 1,
}
"""The definition version each goal metric is pinned to. A row of another
version means something else and is not used."""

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
    measured_over_predicted : `float` or `None`
        The measured noise over the predicted noise. ``None`` when either is
        not known.
    noise_ratio_of_doubling : `float`
        The noise after as much exposure again, over the noise now.
    more_time_helps : `bool` or `None`
        Whether that is a useful cut. ``None`` when the noise floor is not
        known.
    frame_ids : `tuple` [`str`, ...]
        The stacked frames.
    evidence_row_id : `int` or `None`
        The stored row that says how noisy the stack is, or else how many
        frames it holds.
    """

    model_config = ConfigDict(frozen=True)

    stack_subject_id: str
    configuration_id: str | None = None
    filter: FilterType | None = None
    exposure_s: float = Field(gt=0.0)
    usual_exposure_s: float = Field(gt=0.0)
    usual_sky_e_per_s_per_px: float | None = None
    measured_over_predicted: float | None = None
    noise_ratio_of_doubling: float = Field(gt=0.0, lt=1.0)
    more_time_helps: bool | None = None
    frame_ids: tuple[str, ...] = ()
    evidence_row_id: int | None = None

    @property
    def noise_cut_of_doubling(self) -> float:
        """Give the noise that as much exposure again would remove.

        Returns
        -------
        cut : `float`
            The cut, as a fraction of the noise now.
        """
        return 1.0 - self.noise_ratio_of_doubling

    @property
    def random_share(self) -> float:
        """Give the part of the noise that exposure lowers.

        Doubling the exposure halves that part (as a variance) and leaves the
        rest, so it is twice what doubling removes.

        Returns
        -------
        share : `float`
            The part, as a fraction of the noise variance now.
        """
        return 2.0 * (1.0 - self.noise_ratio_of_doubling**2)

    def noise_ratio_without(self, removed_exposure_s: float) -> float:
        """Give the noise after some frames are taken out, over the noise now.

        Parameters
        ----------
        removed_exposure_s : `float`
            The exposure taken out, in seconds.

        Returns
        -------
        ratio : `float`
            The ratio, 1 or more.
        """
        kept_s = self.exposure_s - removed_exposure_s
        return math.sqrt(1.0 + self.random_share * (self.exposure_s / kept_s - 1.0))

    def exposure_to_reach(self, noise_ratio: float) -> float | None:
        """Find the exposure to add, under the same sky, for a wanted noise.

        Parameters
        ----------
        noise_ratio : `float`
            The noise wanted over the noise now, from 0 to 1.

        Returns
        -------
        added_exposure_s : `float` or `None`
            The exposure, in seconds, or ``None`` when the noise that stays is
            louder than the noise wanted.
        """
        share = 1.0 - (1.0 - noise_ratio**2) / self.random_share
        return self.exposure_s * (1.0 / share - 1.0) if share > 0.0 else None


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


def read_stack_frames(
    astrometrics: Any, target: Target, rows: Iterable[QualityMeasurement]
) -> list[StackFrames]:
    """Read what each setup's stack of a target holds today.

    The frames come from the measurement rows of the run that made each stack,
    joined to the target's frames.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle, for the forecast.
    target : `Target`
        The target, with its stacks and frames.
    rows : `Iterable` [`QualityMeasurement`]
        The target's newest stack-level and frame-level rows.

    Returns
    -------
    stacks : `list` [`StackFrames`]
        One for each stack whose frames are known, in the target's order.
    """
    stack_rows: dict[str, dict[str, QualityMeasurement]] = defaultdict(dict)
    members_by_run: dict[str, list[str]] = defaultdict(list)
    sky_by_frame: dict[str, float] = {}
    for row in rows:
        if row.value is None or row.subject.variant is not None:
            continue
        if row.subject.level == SubjectLevel.STACK:
            stack_rows[row.subject.subject_id][row.metric] = row
        elif row.metric == FRAME_WEIGHT_METRIC:
            members_by_run[row.run_id].append(row.subject.subject_id)
        elif row.metric == SKY_RATE_METRIC:
            sky_by_frame[row.subject.subject_id] = row.value
    frames = {target._frame_subject_id(frame): frame for frame in target.frames}
    found = []
    for stack in target.stacks:
        # A stack's rows are filed under the same kind of name as a frame's.
        subject_id = target._frame_subject_id(stack.stacked_image)
        newest = stack_rows.get(subject_id, {}).get(FRAMES_STACKED_METRIC)
        if newest is None:
            continue
        # One run can stack several setups, so only this setup's frames count.
        members = [
            frame_id
            for frame_id in members_by_run[newest.run_id]
            if frame_id in frames and frames[frame_id].configuration_id == stack.configuration_id
        ]
        exposure_by_length: dict[float, float] = defaultdict(float)
        for frame_id in members:
            seconds = frames[frame_id].capture.exposure_s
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
        ratio = stack_rows[subject_id].get(NOISE_RATIO_METRIC)
        if ratio is not None and ratio.run_id != newest.run_id:
            ratio = None
        skies = [sky_by_frame[frame_id] for frame_id in members if frame_id in sky_by_frame]
        found.append(
            StackFrames(
                stack_subject_id=subject_id,
                configuration_id=stack.configuration_id,
                filter=stack.filter,
                exposure_s=exposure_s,
                usual_exposure_s=max(exposure_by_length, key=lambda length: exposure_by_length[length]),
                usual_sky_e_per_s_per_px=statistics.median(skies) if skies else None,
                measured_over_predicted=ratio.value if ratio else None,
                noise_ratio_of_doubling=doubled.noise_ratio,
                more_time_helps=doubled.more_time_helps,
                frame_ids=tuple(members),
                evidence_row_id=(ratio or newest).row_id,
            )
        )
    return found
