"""Purpose: Summaries of a night or a target, computed when read.

Description: Combines the per-frame results of `efficiency` into the
shapes the reports show: the loss account, the summary of each capture
setting, and the summary of a night or a whole target. Nothing here is
stored; the target report and the night view call these functions each
time they are read. The stored rows hold no night or target level.

The loss account keeps two parts apart: the frames the stacker set aside
(their whole exposure time is lost) and the efficiency deficit of the kept
frames (captured minus effective time, split by cause). The causes add up
exactly to the deficit, because the split shares each frame's loss by the
logarithms of its factors. Whatever the factors cannot explain is listed as
"cause unknown" only where the efficiency is measured independently, from
the stack's measured noise against the noise expected for its frames.
Otherwise it is "not measured".
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from astrometricslib import CaptureSetting
from wayfindinglib.analytics.result_quality.efficiency import (
    CAUSE_UNKNOWN,
    TRANSPARENCY_NOT_INCLUDED_REASON,
    EfficiencyAssessment,
    FrameIssue,
    FrameObservation,
    assess_efficiency,
    split_kept_frame_deficit,
)
from wayfindinglib.analytics.result_quality.stack_frames import CHECK_CALIBRATION_TEXT
from wayfindinglib.models.quality.capture_summary import CaptureSettingSummary
from wayfindinglib.models.quality.efficiency import (
    EfficiencyReference,
    LossAccount,
    LossShare,
    ScienceGoal,
)

_MODEL_CONFIG = ConfigDict(populate_by_name=True, alias_generator=to_camel)

ReferenceProvider = Callable[[CaptureSetting], EfficiencyReference | None]
"""A function that gives the reference for a capture setting, or ``None`` when
there is none."""


class SetAsideInput(BaseModel):
    """A frame the stacker set aside, for the loss account.

    Parameters
    ----------
    frame_id : `str`
        The frame.
    exposure_s : `float`
        Its exposure time, in seconds.
    reason : `str`
        Why it was set aside (``clouded``, ``trailed`` or the stacker's own
        words).
    capture_setting : `CaptureSetting`
        Its capture setting.
    night_id : `str` or `None`
        Its observing night.
    """

    model_config = _MODEL_CONFIG

    frame_id: str
    exposure_s: float = Field(ge=0.0)
    reason: str
    capture_setting: CaptureSetting
    night_id: str | None = None


class LossAccountResult(BaseModel):
    """A loss account with the frames that could not be assessed.

    Parameters
    ----------
    account : `LossAccount`
        The account.
    frames_without_efficiency : `list` [`FrameIssue`]
        Kept frames that no factor could be found for. Their time is in
        neither part of the account.
    notes : `list` [`str`]
        Plain remarks (assumed fields, mixed regimes).
    """

    model_config = _MODEL_CONFIG

    account: LossAccount
    frames_without_efficiency: list[FrameIssue] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _unknown_part(
    effective_by_factors: float, noise_over_predicted: float | None
) -> tuple[float | None, str]:
    """Find the part of the efficiency that no listed cause explains.

    Effective time scales as 1 / variance. If the stack's noise is `r` times
    the noise its frames explain, its effective time is the factors' effective
    time divided by ``r^2``, so the unexplained part is ``E (1 - 1 / r^2)``.

    Parameters
    ----------
    effective_by_factors : `float`
        Effective time from the factors, in seconds.
    noise_over_predicted : `float` or `None`
        The stack's measured noise over the noise its frames explain.

    Returns
    -------
    seconds, reason : `tuple` [`float` or `None`, `str`]
        The unexplained seconds (``None`` means "not measured") and the
        reason.
    """
    if noise_over_predicted is None:
        return None, "Not measured: no stack noise was measured against the noise its frames explain."
    if noise_over_predicted <= 1.0:
        return 0.0, "The stack is no noisier than its frames' sky and read noise explain."
    if effective_by_factors <= 0.0:
        return None, "Not measured: no frame has the values its efficiency needs."
    return (
        effective_by_factors * (1.0 - 1.0 / noise_over_predicted**2),
        f"The stack is {noise_over_predicted:.2f} times as noisy as its frames' sky and read noise explain. "
        f"{CHECK_CALIBRATION_TEXT}",
    )


def _set_aside_shares(set_aside: Iterable[SetAsideInput]) -> tuple[float, list[LossShare]]:
    """Total the set-aside time and split it by reason.

    Parameters
    ----------
    set_aside : `Iterable` [`SetAsideInput`]
        The frames set aside.

    Returns
    -------
    total, shares : `tuple` [`float`, `list` [`LossShare`]]
        Seconds in all and by reason. More exposure time replaces them, so
        each share is recoverable with time.
    """
    by_reason: dict[str, float] = {}
    for frame in set_aside:
        by_reason[frame.reason] = by_reason.get(frame.reason, 0.0) + frame.exposure_s
    shares = [
        LossShare(cause=reason, seconds=seconds, recoverableWithTime=True, modelDerived=False)
        for reason, seconds in sorted(by_reason.items(), key=lambda item: -item[1])
    ]
    return sum(by_reason.values()), shares


def loss_account(
    observations: Sequence[FrameObservation],
    set_aside: Sequence[SetAsideInput],
    goal: ScienceGoal,
    reference_for: ReferenceProvider,
    *,
    noise_over_predicted: float | None = None,
    moonless_sky_rate_by_frame: Mapping[str, float] | None = None,
) -> LossAccountResult | None:
    """Build the loss account of a set of frames.

    Frames in `observations` that carry a ``set_aside_reason`` are counted
    with the frames in `set_aside`, so either way of passing them works.

    Parameters
    ----------
    observations : `Sequence` [`FrameObservation`]
        The frames (kept, and optionally set aside).
    set_aside : `Sequence` [`SetAsideInput`]
        More set-aside frames, from the stacker's exclusion records.
    goal : `ScienceGoal`
        The science goal.
    reference_for : `ReferenceProvider`
        Gives the reference for a frame's capture setting. A setting with no
        reference (``None``) is skipped and named in the notes.
    noise_over_predicted : `float`, optional
        The stack's measured noise over the predicted noise. Without it
        the "cause unknown" part is "not measured".
    moonless_sky_rate_by_frame : `Mapping` [`str`, `float`], optional
        The sky model's no-Moon sky rate for each frame. With it the sky
        loss is split into the Moon's part (model-derived) and the rest.

    Returns
    -------
    result : `LossAccountResult` or `None`
        The account, or ``None`` when no setting had a reference.
    """
    groups: dict[CaptureSetting, list[FrameObservation]] = {}
    for observation in observations:
        groups.setdefault(observation.capture_setting, []).append(observation)
    frame_results = []
    issues: list[FrameIssue] = []
    notes: list[str] = []
    reference_names: list[str] = []
    set_aside_inputs = list(set_aside)
    sky_rates: dict[str, float] = {}
    any_reference = False
    for setting, group in groups.items():
        reference = reference_for(setting)
        for observation in group:
            if observation.set_aside_reason is not None:
                set_aside_inputs.append(
                    SetAsideInput(
                        frame_id=observation.frame_id,
                        exposure_s=observation.effective_exposure_seconds or 0.0,
                        reason=observation.set_aside_reason,
                        capture_setting=setting,
                        night_id=observation.night_id,
                    )
                )
            elif observation.sky_rate_e_per_s_per_px is not None:
                sky_rates[observation.frame_id] = observation.sky_rate_e_per_s_per_px
        if reference is None:
            notes.append(
                f"No reference for the setting {setting.camera} {setting.filter_name}; "
                "its frames are left out."
            )
            continue
        any_reference = True
        if reference.name not in reference_names:
            reference_names.append(reference.name)
        assessment = assess_efficiency(group, goal, reference)
        frame_results.extend(assessment.frame_results)
        issues.extend(assessment.frames_without_efficiency)
        notes.extend(assessment.notes)
    if not any_reference:
        return None
    set_aside_total, set_aside_shares = _set_aside_shares(set_aside_inputs)
    deficit = split_kept_frame_deficit(
        frame_results,
        moonless_sky_rate_by_frame=moonless_sky_rate_by_frame,
        sky_rate_by_frame=sky_rates,
    )
    effective = sum(item.exposure_s * (item.eta or 0.0) for item in frame_results)
    unknown_seconds, unknown_reason = _unknown_part(effective, noise_over_predicted)
    account = LossAccount(
        goal=goal,
        referenceName="; ".join(reference_names),
        setAsideS=set_aside_total,
        setAside=set_aside_shares,
        keptFrameDeficit=deficit,
        causeUnknownS=unknown_seconds,
        causeUnknownReason=unknown_reason,
        transparencyIncluded=False,
        transparencyReason=TRANSPARENCY_NOT_INCLUDED_REASON,
    )
    return LossAccountResult(account=account, frames_without_efficiency=issues, notes=sorted(set(notes)))


def capture_setting_summaries(
    observations: Sequence[FrameObservation],
    goal: ScienceGoal,
    reference_for: ReferenceProvider,
    *,
    weight_effective_seconds_by_setting: Mapping[CaptureSetting, float] | None = None,
    set_aside: Sequence[SetAsideInput] = (),
    noise_over_predicted_by_setting: Mapping[CaptureSetting, float] | None = None,
) -> list[CaptureSettingSummary]:
    """Summarize what was taken with each capture setting.

    Frames taken are the kept frames plus the frames set aside (whether they
    are marked on the observation or passed in `set_aside`). Captured
    seconds count all of them.

    Parameters
    ----------
    observations : `Sequence` [`FrameObservation`]
        The frames.
    goal : `ScienceGoal`
        The science goal.
    reference_for : `ReferenceProvider`
        Gives the reference for a capture setting.
    weight_effective_seconds_by_setting : `Mapping`, optional
        The stacker's weighted effective time of each setting's stack. A
        setting without one gets ``None``.
    set_aside : `Sequence` [`SetAsideInput`], optional
        Frames set aside that are not in `observations`.
    noise_over_predicted_by_setting : `Mapping`, optional
        The measured noise over the predicted noise of each setting's stack.

    Returns
    -------
    summaries : `list` [`CaptureSettingSummary`]
        One per setting, in the order the settings first appear.
    """
    kept: dict[CaptureSetting, list[FrameObservation]] = {}
    aside: dict[CaptureSetting, list[SetAsideInput]] = {}
    for observation in observations:
        kept.setdefault(observation.capture_setting, []).append(observation)
        if observation.set_aside_reason is not None:
            aside.setdefault(observation.capture_setting, [])
    for frame in set_aside:
        aside.setdefault(frame.capture_setting, []).append(frame)
        kept.setdefault(frame.capture_setting, [])
    summaries: list[CaptureSettingSummary] = []
    for setting, group in kept.items():
        extra = aside.get(setting, [])
        marked = [o for o in group if o.set_aside_reason is not None]
        kept_group = [o for o in group if o.set_aside_reason is None]
        nights = {o.night_id for o in group if o.night_id} | {f.night_id for f in extra if f.night_id}
        captured = sum(o.effective_exposure_seconds or 0.0 for o in group) + sum(f.exposure_s for f in extra)
        reference = reference_for(setting)
        efficiency_effective = None
        account = None
        if reference is not None:
            assessment: EfficiencyAssessment = assess_efficiency(kept_group, goal, reference)
            efficiency_effective = assessment.result.efficiency_effective_s
            result = loss_account(
                group,
                extra,
                goal,
                lambda _setting, reference=reference: reference,
                noise_over_predicted=(noise_over_predicted_by_setting or {}).get(setting),
            )
            account = result.account if result else None
        summaries.append(
            CaptureSettingSummary(
                captureSetting=setting,
                framesTaken=len(group) + len(extra),
                nights=len(nights),
                framesSetAside=len(marked) + len(extra),
                capturedS=captured,
                weightEffectiveS=(weight_effective_seconds_by_setting or {}).get(setting),
                efficiencyEffectiveS=efficiency_effective,
                lossAccount=account,
            )
        )
    return summaries


__all__ = [
    "CAUSE_UNKNOWN",
    "LossAccountResult",
    "ReferenceProvider",
    "SetAsideInput",
    "capture_setting_summaries",
    "loss_account",
]
