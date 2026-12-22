"""Purpose: Say how much more exposure would improve a stack, with one rule.

Description: Tonight's ranking, the target report and the Integration Goal all
use this rule. A stack's noise has two parts. The random part falls as exposure
is added, with the square root of the total. The other part, the floor, is the
same in every frame and stays. With variances relative to today's random
part::

    new = added exposure * usual sky / planned sky
    share = exposure now / (exposure now + new)
    floor = (measured noise / predicted noise)^2 - 1, never below 0
    noise after / noise now = sqrt((share + floor) / (1 + floor))

With no floor and the same sky, four times the exposure halves the noise.
Stacking stores the measured noise over the predicted noise, so nothing is
measured again here. When that value is missing the floor is not known. It then
counts as 0, which is the best case, and every text that shows the number says
so (`BEST_CASE_TEXT`).

Each setup is judged by its own stack. A target photographed with two cameras
has two stacks and two answers.

What the rule leaves out: the weights of the stacker, the read noise of a new
exposure length, and the error of the stored ratio.
"""

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import Target
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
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

MINIMUM_GAIN_FRACTION = TunedParameter(
    name="wayfinding.minimum_gain_fraction",
    default=0.1,
    unit="fraction",
    description=(
        "More time is said to barely help when doubling the exposure is predicted to cut the noise by "
        "less than this fraction."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D30",
)
"""More time is said to barely help when doubling the exposure is predicted to
cut the noise by less than this fraction. The ideal gain from doubling is 29
percent, and 10 percent is about a third of that. It is the same as a measured
noise 1.62 times the predicted noise. Design estimate."""

BEST_CASE_TEXT = "This is the best case: it is not known whether the noise still falls with more exposure."
"""Said beside every forecast number of a stack whose floor is not known."""

CHECK_CALIBRATION_TEXT = "Check the flats and darks."
"""The advice for a stack whose noise barely falls with more exposure."""


class StackDepth(BaseModel):
    """What one setup's stack holds today.

    Parameters
    ----------
    stack_subject_id : `str`
        The stack's id in the measurement store.
    configuration_id : `str` or `None`
        The setup the stack was made with.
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
    frame_ids : `tuple` [`str`, ...]
        The stacked frames.
    evidence_row_id : `int` or `None`
        The stored row that says how noisy the stack is, or else how many
        frames it holds.
    """

    model_config = ConfigDict(frozen=True)

    stack_subject_id: str
    configuration_id: str | None = None
    exposure_s: float = Field(gt=0.0)
    usual_exposure_s: float = Field(gt=0.0)
    usual_sky_e_per_s_per_px: float | None = None
    measured_over_predicted: float | None = None
    frame_ids: tuple[str, ...] = ()
    evidence_row_id: int | None = None

    @property
    def more_time_helps(self) -> bool | None:
        """Say whether twice the exposure would cut the noise usefully.

        Returns
        -------
        helps : `bool` or `None`
            Whether the cut is at least `MINIMUM_GAIN_FRACTION`. ``None`` when
            the floor is not known.
        """
        if self.measured_over_predicted is None:
            return None
        return self.noise_cut_of_doubling >= resolve_parameter(MINIMUM_GAIN_FRACTION).value

    @property
    def noise_cut_of_doubling(self) -> float:
        """Give the noise that as much exposure again would remove.

        Returns
        -------
        cut : `float`
            The cut, as a fraction of the noise now.
        """
        return 1.0 - noise_ratio_after(
            self.exposure_s, self.exposure_s, measured_over_predicted=self.measured_over_predicted
        )


def noise_ratio_after(
    exposure_s: float,
    added_exposure_s: float,
    *,
    measured_over_predicted: float | None = None,
    usual_over_planned_sky: float = 1.0,
) -> float:
    """Give the noise after more exposure, over the noise now.

    Parameters
    ----------
    exposure_s : `float`
        The exposure the stack has now, in seconds. Above 0.
    added_exposure_s : `float`
        The exposure to add, in seconds. Below 0 when frames are taken out.
    measured_over_predicted : `float` or `None`, optional
        The stack's measured noise over its predicted noise. ``None`` counts
        as no floor, which is the best case.
    usual_over_planned_sky : `float`, optional
        The sky rate of the frames in the stack over the sky rate expected
        for the new ones. Below 1 when the new sky is brighter.

    Returns
    -------
    ratio : `float`
        The ratio. Above 1 when frames are taken out.

    Raises
    ------
    ValueError
        If an exposure or the sky ratio is out of range.
    """
    afterwards = exposure_s + added_exposure_s * usual_over_planned_sky
    if not exposure_s > 0.0 or not afterwards > 0.0 or not usual_over_planned_sky > 0.0:
        raise ValueError("The exposure now, the exposure afterwards and the sky ratio must be above 0.")
    floor = noise_floor(measured_over_predicted)
    return math.sqrt((exposure_s / afterwards + floor) / (1.0 + floor))


def noise_floor(measured_over_predicted: float | None) -> float:
    """Give the noise that more exposure does not remove.

    Parameters
    ----------
    measured_over_predicted : `float` or `None`
        The stack's measured noise over its predicted noise.

    Returns
    -------
    floor : `float`
        The floor's variance over the random part's. 0 when the stack is no
        noisier than predicted, and when it is not known.
    """
    return max(0.0, (measured_over_predicted or 0.0) ** 2 - 1.0)


def exposure_to_reach(stack: StackDepth, noise_ratio: float) -> float | None:
    """Find the exposure to add, under the same sky, to reach a noise ratio.

    Parameters
    ----------
    stack : `StackDepth`
        The stack today.
    noise_ratio : `float`
        The noise wanted over the noise now, from 0 to 1.

    Returns
    -------
    added_exposure_s : `float` or `None`
        The exposure, in seconds, or ``None`` when the floor alone is louder
        than the noise wanted.
    """
    floor = noise_floor(stack.measured_over_predicted)
    share = noise_ratio**2 * (1.0 + floor) - floor
    return stack.exposure_s * (1.0 / share - 1.0) if share > 0.0 else None


def depth_of_frames(
    frames: Mapping[str, float | None], sky_by_frame: Mapping[str, float], **values: Any
) -> StackDepth | None:
    """Add up the frames of a stack.

    Parameters
    ----------
    frames : `Mapping` [`str`, `float` or `None`]
        The exposure of each frame, in seconds.
    sky_by_frame : `Mapping` [`str`, `float`]
        The sky rate of each frame that has one.
    **values
        The other fields of the `StackDepth`.

    Returns
    -------
    stack : `StackDepth` or `None`
        The stack, or ``None`` when no frame has an exposure.
    """
    exposure_by_length: dict[float, float] = defaultdict(float)
    for seconds in frames.values():
        if seconds:
            exposure_by_length[float(seconds)] += float(seconds)
    if not exposure_by_length:
        return None
    skies = [sky_by_frame[frame_id] for frame_id in frames if frame_id in sky_by_frame]
    return StackDepth(
        exposure_s=math.fsum(exposure_by_length.values()),
        usual_exposure_s=max(exposure_by_length, key=lambda length: exposure_by_length[length]),
        usual_sky_e_per_s_per_px=statistics.median(skies) if skies else None,
        frame_ids=tuple(frames),
        **values,
    )


def read_stack_depths(target: Target, rows: Iterable[QualityMeasurement]) -> list[StackDepth]:
    """Read what each setup's stack of a target holds today.

    The values come from the measurement rows of the run that made each stack,
    joined to the target's frames. The run summary kept with the stack holds
    neither the noise ratio nor the sky, and older stacks have none.

    Parameters
    ----------
    target : `Target`
        The target, with its stacks and frames.
    rows : `Iterable` [`QualityMeasurement`]
        The target's newest stack-level and frame-level rows.

    Returns
    -------
    stacks : `list` [`StackDepth`]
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
    depths = []
    for stack in target.stacks:
        # A stack's rows are filed under the same kind of name as a frame's.
        subject_id = target._frame_subject_id(stack.stacked_image)
        newest = stack_rows.get(subject_id, {}).get(FRAMES_STACKED_METRIC)
        if newest is None:
            continue
        # One run can stack several setups, so only this setup's frames count.
        members = {
            frame_id: frames[frame_id].capture.exposure_s
            for frame_id in members_by_run[newest.run_id]
            if frame_id in frames and frames[frame_id].configuration_id == stack.configuration_id
        }
        ratio = stack_rows[subject_id].get(NOISE_RATIO_METRIC)
        if ratio is not None and ratio.run_id != newest.run_id:
            ratio = None
        found = depth_of_frames(
            members,
            sky_by_frame,
            stack_subject_id=subject_id,
            configuration_id=stack.configuration_id,
            measured_over_predicted=ratio.value if ratio else None,
            evidence_row_id=(ratio or newest).row_id,
        )
        if found is not None:
            depths.append(found)
    return depths
