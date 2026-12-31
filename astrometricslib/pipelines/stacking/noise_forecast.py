"""Purpose: Say how much more exposure would improve a stack, with one rule.

Description: `forecast_exposures` is the owner of the ``forecast`` that
`processing.stacking.check_frames` gives for planned exposures, and
`predict_signal_to_noise` the owner of
`processing.stacking.predict_signal_to_noise`, which gives the same rule as a
curve: how clear faint stars are at other total exposures. A stack's noise has
two parts. The random part falls as exposure is added, with the
square root of the total. The other part, the floor, is the same in every
frame and stays. With variances relative to today's random part::

    new = added exposure * usual sky / planned sky
    share = exposure now / (exposure now + new)
    floor = (measured noise / predicted noise)^2 - 1, never below 0
    noise after / noise now = sqrt((share + floor) / (1 + floor))

With no floor and the same sky, four times the exposure halves the noise.

**When is more time worth it?** `hour_still_helps` owns the rule: while one
more hour of exposure makes faint stars at least `WORTH_IT_HOUR_GAIN` clearer,
that is, the noise before the hour over the noise after it is at least that
much above 1. The forecast's ``more_time_helps`` asks it for the stack after
the planned exposures. Planning and the app find how much more time is worth
it by asking for more and more planned exposures until the answer is no.

The measured noise over the predicted noise is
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
stack, so callers ask about frames of the stack's usual length.
"""

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.enums import FilterType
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

__all__ = [
    "WORTH_IT_HOUR_GAIN",
    "forecast_exposures",
    "hour_still_helps",
    "noise_ratio_after",
    "predict_signal_to_noise",
]

WORTH_IT_HOUR_GAIN = TunedParameter(
    name="stacking.worth_it_gain_per_hour",
    default=0.05,
    unit="fraction",
    description=(
        "More time is worth taking while one more hour of exposure makes faint stars at least this much "
        "clearer."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D30",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)
"""More time is worth taking while one more hour of exposure raises the
signal-to-noise ratio of faint stars by at least 5%. Below that the gain is
hard to see in a picture. With no leftover noise this point is reached at about
10 hours in total. Design estimate.

It replaced a rule about doubling the exposure (at least 10% less noise), which
said "enough" only when the measured noise was more than 1.62 times the
predicted noise, however long the stack already was.

The noise floor under the forecast was checked in October 2026 against stacks
of two halves of the frames, on 11 ZWO stacks. Subtracting the halves leaves
only the random noise, so it needs no camera model. In 9 stacks the two floors
agreed within 16 percent. They did not for NGC 1893 (measured over random noise
1.33 from the halves, 2.03 from the stored ratio) and NGC 2903 (0.84 and
1.40)."""

HOUR_S = 3600.0
"""The "one more hour" of the rule, in seconds of exposure."""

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
        The exposure to add, in seconds. Below 0 (and above ``-exposure_s``)
        it is taken away, for a stack of fewer frames.
    noise_over_predicted : `float` or `None`, optional
        The stack's measured noise over its predicted noise. ``None`` counts
        as no floor, which is the best case.
    usual_over_planned_sky : `float`, optional
        The sky rate of the frames in the stack over the sky rate expected
        for the new ones. Below 1 when the new sky is brighter.

    Returns
    -------
    ratio : `float`
        The ratio. Up to 1 when exposure is added, above 1 when it is taken
        away.
    """
    share = exposure_s / (exposure_s + added_exposure_s * usual_over_planned_sky)
    floor = max(0.0, (noise_over_predicted or 0.0) ** 2 - 1.0)
    return math.sqrt((share + floor) / (1.0 + floor))


def hour_still_helps(
    exposure_s: float,
    added_exposure_s: float,
    *,
    noise_over_predicted: float | None = None,
    usual_over_planned_sky: float = 1.0,
) -> bool:
    """Say whether one more hour, after more exposure, is still worth it.

    Parameters
    ----------
    exposure_s : `float`
        The exposure the stack has now, in seconds. Above 0.
    added_exposure_s : `float`
        The exposure added before that hour, in seconds. 0 asks about today.
    noise_over_predicted : `float` or `None`, optional
        The stack's measured noise over its predicted noise. ``None`` counts
        as no floor, which is the best case.
    usual_over_planned_sky : `float`, optional
        The sky rate of the frames in the stack over the sky rate expected
        for the new ones.

    Returns
    -------
    helps : `bool`
        `True` when the hour makes faint stars at least `WORTH_IT_HOUR_GAIN`
        clearer.
    """
    before, after = (
        noise_ratio_after(
            exposure_s,
            added,
            noise_over_predicted=noise_over_predicted,
            usual_over_planned_sky=usual_over_planned_sky,
        )
        for added in (added_exposure_s, added_exposure_s + HOUR_S)
    )
    return before / after - 1.0 >= resolve(WORTH_IT_HOUR_GAIN).value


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
    found = _deepest_stack(target, planned.configuration_id, planned.filter, config)
    if found is None:
        return None
    stack, frames = found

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
    added_s = planned.count * planned.exposure_s
    more_time_helps: bool | None = hour_still_helps(
        frames.exposure_s,
        added_s,
        noise_over_predicted=quality.noise_over_predicted,
        usual_over_planned_sky=sky_ratio,
    )
    if quality.noise_over_predicted is None:
        notes.append(BEST_CASE_NOTE)
        # With no floor the hour can only help less, so "no" is certain.
        more_time_helps = None if more_time_helps else False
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


def predict_signal_to_noise(
    target: Target,
    exposures_s: Sequence[float],
    config: AppConfiguration,
    *,
    configuration_id: str | None = None,
    filter: FilterType | None = None,
) -> list[float] | None:
    """Predict how clear faint stars are at other total exposures.

    The sky of the stack's own frames is used for every exposure, so the curve
    is smooth. A real night may be darker or brighter.

    Parameters
    ----------
    target : `Target`
        The target.
    exposures_s : `~collections.abc.Sequence` [`float`]
        Total exposures, in seconds, each above 0. Fewer or more than the
        stack has.
    config : `AppConfiguration`
        The settings, which say where the measurements are stored.
    configuration_id : `str` or `None`, optional
        The equipment setup of the stack. ``None`` takes the setup of the stack
        with the most exposure.
    filter : `FilterType` or `None`, optional
        The filter of the stack. ``None`` takes the filter of that stack.

    Returns
    -------
    ratios : `list` [`float`] or `None`
        For each exposure, the signal-to-noise ratio of a faint star over its
        ratio in today's stack. ``None`` when the target has no such stack, or
        the exposure of the stack is not known.
    """
    found = _deepest_stack(target, configuration_id, filter, config)
    if found is None:
        return None
    stack, frames = found
    return [
        1.0
        / noise_ratio_after(
            frames.exposure_s,
            exposure_s - frames.exposure_s,
            noise_over_predicted=stack.quality.noise_over_predicted,
        )
        for exposure_s in exposures_s
    ]


def _deepest_stack(
    target: Target, configuration_id: str | None, filter_type: FilterType | None, config: AppConfiguration
) -> tuple[Stack, _StackFrames] | None:
    """Find the stack a forecast is about.

    Parameters
    ----------
    target : `Target`
        The target.
    configuration_id : `str` or `None`
        Only stacks of this setup. ``None`` takes any.
    filter_type : `FilterType` or `None`
        Only stacks of this filter. ``None`` takes any.
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    found : `tuple` [`Stack`, `_StackFrames`] or `None`
        The one with the most exposure, or ``None`` when there is none with a
        known exposure.
    """
    stacks = [
        stack
        for stack in target.stacks
        if configuration_id in (None, stack.configuration_id) and filter_type in (None, stack.filter)
    ]
    if not stacks:
        return None
    contents = _read_stack_frames(target, stacks, config)
    if not contents:
        return None
    return max(contents, key=lambda entry: entry[1].exposure_s)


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
