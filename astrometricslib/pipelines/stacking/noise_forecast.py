"""Purpose: Say how much more exposure would improve a stack, with one rule.

Description: `forecast_exposures` is the owner of the ``forecast`` that
`processing.stacking.check_frames` gives for planned exposures. A stack's
noise has two parts. The random part falls as exposure is added, with the
square root of the total. The other part, the floor, is the same in every
frame and stays. With variances relative to today's random part::

    new = added exposure * usual sky / planned sky
    share = exposure now / (exposure now + new)
    floor = (measured noise / predicted noise)^2 - 1, never below 0
    noise after / noise now = sqrt((share + floor) / (1 + floor))

With no floor and the same sky, four times the exposure halves the noise. The
measured noise over the predicted noise is
``stack.quality.noise_over_predicted``, so nothing is measured here and no
frame file is opened. When that value is
missing the floor is not known. It then counts as 0, which is the best case,
and the forecast's notes say so.

Each setup and filter is judged by its own stack. A target photographed with
two cameras has two stacks and two answers.

What the rule leaves out: the weights of the stacker, the read noise of a new
exposure length, and the error of the stored ratio.

On 2026-12-25 the forecast was checked on real stacks of NGC 7331 and M 81:
it was within 5 points of the measured gain in 13 of 19 cases, typically 5 % of
the noise off. It was poor for exposures of another length than those of the
stack, so a caller shows a range, and none for another length.
"""

import math
import statistics
from dataclasses import dataclass

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.processing_results import PlannedExposures, StackForecast
from astrometricslib.models.quality.measurement import QualityMeasurement, SubjectLevel
from astrometricslib.models.target import Stack, Target
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.metrics import FRAME_SKY_RATE_E_PER_S_PER_PX
from astrometricslib.pipelines.shared.quality.stored_measurements import query_measurements
from astrometricslib.pipelines.stacking.metrics import STACKING_FRAME_WEIGHT, STACKING_FRAMES_STACKED
from astrometricslib.utilities.frame_identity import frame_subject_id

__all__ = ["MINIMUM_GAIN_FRACTION", "forecast_exposures", "noise_ratio_after"]

MINIMUM_GAIN_FRACTION = TunedParameter(
    name="stacking.minimum_gain_fraction",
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
    status=EvidenceStatus.DESIGN_ESTIMATE,
)
"""More time is said to barely help when doubling the exposure is predicted to
cut the noise by less than this fraction. The ideal gain from doubling is 29
percent, and 10 percent is about a third of that. It is the same as a measured
noise 1.62 times the predicted noise. Design estimate.

The floor under it was checked in October 2026 against stacks of two halves of
the frames, on 11 ZWO stacks. Subtracting the halves leaves only the random
noise, so it needs no camera model. In 9 stacks the two floors agreed within 16
percent. They did not for NGC 1893 (measured over random noise 1.33 from the
halves, 2.03 from the stored ratio) and NGC 2903 (0.84 and 1.40)."""

BEST_CASE_NOTE = "This is the best case: it is not known whether the noise still falls with more exposure."
"""Said when the noise floor of the stack is not known."""


@dataclass(frozen=True)
class _StackFrames:
    """What the frames of a stack add up to.

    Parameters
    ----------
    exposure_s : `float`
        Their total exposure, in seconds.
    frame_ids : `frozenset` [`str`]
        Their ids in the measurement store. Empty when they are not known.
    """

    exposure_s: float
    frame_ids: frozenset[str] = frozenset()


def noise_ratio_after(
    exposure_s: float,
    added_exposure_s: float,
    *,
    noise_over_predicted: float | None = None,
    usual_over_planned_sky: float = 1.0,
) -> float:
    """Give the noise after more exposure, over the noise now.

    Parameters
    ----------
    exposure_s : `float`
        The exposure the stack has now, in seconds. Above 0.
    added_exposure_s : `float`
        The exposure to add, in seconds.
    noise_over_predicted : `float` or `None`, optional
        The stack's measured noise over its predicted noise. ``None`` counts
        as no floor, which is the best case.
    usual_over_planned_sky : `float`, optional
        The sky rate of the frames in the stack over the sky rate expected
        for the new ones. Below 1 when the new sky is brighter.

    Returns
    -------
    ratio : `float`
        The ratio, from 0 to 1.
    """
    share = exposure_s / (exposure_s + added_exposure_s * usual_over_planned_sky)
    floor = max(0.0, (noise_over_predicted or 0.0) ** 2 - 1.0)
    return math.sqrt((share + floor) / (1.0 + floor))


def forecast_exposures(
    target: Target, planned: PlannedExposures, config: AppConfiguration
) -> StackForecast | None:
    """Say what planned exposures would do for the stack they would go into.

    Parameters
    ----------
    target : `Target`
        The target.
    planned : `PlannedExposures`
        The exposures.
    config : `AppConfiguration`
        The settings, which say where the measurements are stored.

    Returns
    -------
    forecast : `StackForecast` or `None`
        The forecast. ``None`` when the target has no stack of that setup and
        filter, or the exposure of the stack is not known.
    """
    stacks = [
        stack
        for stack in target.stacks
        if planned.configuration_id in (None, stack.configuration_id)
        and planned.filter in (None, stack.filter)
    ]
    if not stacks:
        return None
    contents = _read_stack_frames(target, stacks, config)
    if not contents:
        return None
    stack, frames = max(contents, key=lambda entry: entry[1].exposure_s)

    quality = stack.quality
    notes = []
    sky_ratio = 1.0
    if planned.sky_rate_e_per_s_per_px is None:
        notes.append("The new frames are given the sky of the frames in the stack.")
    else:
        usual_sky = _usual_sky_rate(target, frames.frame_ids, config)
        if usual_sky:
            sky_ratio = usual_sky / planned.sky_rate_e_per_s_per_px
        else:
            notes.append(
                "The sky of the frames in the stack is not known, so the new frames are given the same sky."
            )
    more_time_helps = None
    if quality.noise_over_predicted is None:
        notes.append(BEST_CASE_NOTE)
    else:
        after_doubling = noise_ratio_after(
            frames.exposure_s, frames.exposure_s, noise_over_predicted=quality.noise_over_predicted
        )
        more_time_helps = 1.0 - after_doubling >= resolve(MINIMUM_GAIN_FRACTION).value

    added_s = planned.count * planned.exposure_s
    ratio = noise_ratio_after(
        frames.exposure_s,
        added_s,
        noise_over_predicted=quality.noise_over_predicted,
        usual_over_planned_sky=sky_ratio,
    )
    depth = quality.limiting_magnitude
    return StackForecast(
        exposure_s=frames.exposure_s + added_s,
        noise_ratio=ratio,
        noise_fraction=None if quality.noise_fraction is None else quality.noise_fraction * ratio,
        limiting_magnitude=None if depth is None else depth - 2.5 * math.log10(ratio),
        more_time_helps=more_time_helps,
        notes=notes,
    )


def _read_stack_frames(
    target: Target, stacks: list[Stack], config: AppConfiguration
) -> list[tuple[Stack, _StackFrames]]:
    """Add up the exposure of the frames in each stack.

    The run that made a stack stored one weight for each frame it stacked, so
    those are the frames counted. A stack without them has the exposure its
    own summary gives.

    Parameters
    ----------
    target : `Target`
        The target.
    stacks : `list` [`Stack`]
        Stacks of the target.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    contents : `list` [`tuple` [`Stack`, `_StackFrames`]]
        The stacks whose exposure is known.
    """
    run_by_stack = {
        row.subject.subject_id: row.run_id
        for row in _stored_rows(target, STACKING_FRAMES_STACKED, SubjectLevel.STACK, config)
    }
    frames_by_run: dict[str, set[str]] = {}
    for row in _stored_rows(target, STACKING_FRAME_WEIGHT, SubjectLevel.FRAME, config):
        frames_by_run.setdefault(row.run_id, set()).add(row.subject.subject_id)
    frames = {frame_subject_id(frame.path, target.id): frame for frame in target.frames}
    contents = []
    for stack in stacks:
        run_id = run_by_stack.get(frame_subject_id(stack.stacked_image, target.id))
        # One run can stack several setups, so only this setup's frames count.
        members = {
            frame_id: frames[frame_id].capture.exposure_s or 0.0
            for frame_id in frames_by_run.get(run_id or "", ())
            if frame_id in frames and frames[frame_id].configuration_id == stack.configuration_id
        }
        exposure_s = math.fsum(members.values()) or stack.exposure_s
        if exposure_s:
            contents.append((stack, _StackFrames(exposure_s, frozenset(members))))
    return contents


def _usual_sky_rate(target: Target, frame_ids: frozenset[str], config: AppConfiguration) -> float | None:
    """Give the middle sky rate of some frames.

    Parameters
    ----------
    target : `Target`
        The target.
    frame_ids : `frozenset` [`str`]
        The frames.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    sky_rate : `float` or `None`
        The median, in electrons per second per pixel. ``None`` when no frame
        has one.
    """
    # A color frame has one row for each channel. One of them stands for it.
    rate_by_frame = {
        row.subject.subject_id: row.value
        for row in _stored_rows(target, FRAME_SKY_RATE_E_PER_S_PER_PX, SubjectLevel.FRAME, config)
        if row.value is not None and row.subject.subject_id in frame_ids
    }
    return statistics.median(rate_by_frame.values()) if rate_by_frame else None


def _stored_rows(
    target: Target, metric: str, level: SubjectLevel, config: AppConfiguration
) -> list[QualityMeasurement]:
    """Read the newest rows of one metric that hold a value.

    Parameters
    ----------
    target : `Target`
        The target.
    metric : `str`
        The metric.
    level : `SubjectLevel`
        What the rows are about.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        The rows.
    """
    found = query_measurements(config, metric=metric, level=level.value, target=target, library_only=True)
    return [row for row in found if row.value is not None]
