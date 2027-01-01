"""Purpose: Name what is wrong with a stack, for the screen.

Description: A stacking run stores every check with its numbers in the quality
record, where a script or an agent reads them, and nothing here changes that.
The screen names only the few things that are wrong with a stack, each in a few
words. Calibration frames that are missing or only near are shown by the table
of exposure groups, not here. Every other check, and one that is not known,
stays in the record and the job log.
"""

import os
from collections.abc import Iterable
from typing import Any

from astrometricslib.parameters import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)

__all__ = ["CROP_WARNING_AREA_FRACTION", "stack_warning_names", "warnings_of_stack"]

CROP_WARNING_AREA_FRACTION = TunedParameter(
    name="stacking.crop_warning_area_fraction",
    default=0.05,
    unit="share of the picture's area",
    description="Share of the picture that cropping its edges must remove before the user is warned.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.MEASURED,
    measured_on=("the 47 cropped stacks of the library, 2026-12-30",),
)
"""Where a crop stops being routine.

Of 47 cropped stacks, 42 lost under 5% of the picture and 5 lost 8.6% to 24%,
with none between 4.6% and 8.6%."""

_RAW_CLIPPED = "stacking.gate_raw_frame_clipping"
_DARK_CLIPPED = "stacking.gate_dark_zero_pixel_fraction"
_BIAS_CLIPPED = "stacking.gate_bias_zero_pixel_fraction"
_TOO_BRIGHT = "stacking.gate_brightest_star_clipping"

#: The name of each check that needs no number, by metric name.
_NAMES: dict[str, str] = {
    "stacking.gate_dark_light_leak": "Light in the darks",
    "stacking.gate_dark_level": "Darks look wrong",
    "stacking.gate_dark_noise": "Darks look wrong",
    "stacking.gate_bias_level": "Bias looks wrong",
    "stacking.gate_bias_noise": "Bias looks wrong",
    "stacking.gate_calibration_frame_count": "Too few calibration frames",
    _TOO_BRIGHT: "Many stars too bright",
    "stacking.gate_stretched_stars": "Stars stretched",
    "stacking.gate_stack_sharpness": "Stars wide",
    "stacking.gate_frame_set_aside": "Many pictures of one night left out",
}

_Failed = dict[str, tuple[float | None, str]]
"""The number and the reason of each failed check, by metric name."""


def _cut_off(failed: _Failed) -> str:
    """Name the pictures and calibration frames that are cut off at zero.

    Returns
    -------
    name : `str`
        One name for all of them, such as "Darks and bias cut off at zero".
    """
    kinds = ((_RAW_CLIPPED, "pictures"), (_DARK_CLIPPED, "darks"), (_BIAS_CLIPPED, "bias"))
    named = [word for metric, word in kinds if metric in failed]
    listed = " and ".join([", ".join(named[:-1]), named[-1]] if len(named) > 1 else named)
    return f"{listed[0].upper()}{listed[1:]} cut off at zero"


def _names_of(metric: str, value: float | None, reason: str, failed: _Failed) -> list[str]:
    """Name what one failed check found wrong.

    Parameters
    ----------
    metric : `str`
        The check.
    value : `float` or `None`
        Its number.
    reason : `str`
        Its own words, which say the direction of a fault.
    failed : `dict`
        Every failed check, so that one thing is named once.

    Returns
    -------
    names : `list` [`str`]
        Empty for a check that only the record and the job log keep.
    """
    if metric in (_RAW_CLIPPED, _DARK_CLIPPED, _BIAS_CLIPPED):
        return [_cut_off(failed)]
    if metric == "stacking.gate_flat_level":
        if "bright" in reason:
            return ["Flats too bright"]
        return ["Flats too dim"] if "faint" in reason else []
    if metric == _TOO_BRIGHT and "spectrum" in reason:
        return ["Spectrum too bright"]
    if metric == "stacking.notice_stack_cropped":
        limit = float(resolve_parameter(CROP_WARNING_AREA_FRACTION).value)
        return ["Edges cut off"] if value is not None and value >= limit else []
    return [_NAMES[metric]] if metric in _NAMES else []


def stack_warning_names(checks: Iterable[tuple[str, float | None, str]]) -> list[str]:
    """Name what the failed checks of one stack found wrong.

    Parameters
    ----------
    checks : `Iterable` [`tuple`]
        For each check that failed: its metric name, its number (or `None`)
        and its reason.

    Returns
    -------
    names : `list` [`str`]
        One short name for each thing that is wrong, in the order of the
        checks, each named once.
    """
    listed = list(checks)
    failed: _Failed = {metric: (value, reason) for metric, value, reason in listed}
    names: list[str] = []
    for metric, value, reason in listed:
        names.extend(name for name in _names_of(metric, value, reason, failed) if name not in names)
    return names


#: The checks that are about a stack. A job of spectra also runs astrometry and
#: spectroscopy, whose checks are not warnings of the stack.
_STACK_CHECK_PREFIXES = ("stacking.", "frame.")


def warnings_of_stack(astrometrics: Any, target: Any, stack: Any, job: Any | None) -> list[str]:
    """Name what is wrong with one stack.

    The checks are those of the job that made the stack. When there is no
    such job, or it has none that failed, they are the stored ones of the
    stack file.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The stack's target.
    stack : `Stack`
        The stack.
    job : `JobSummary` or `None`
        The job that made it, or `None` when it is no longer kept.

    Returns
    -------
    names : `list` [`str`]
        As `stack_warning_names` gives them.
    """
    checks = []
    if job is not None:
        checks = [
            (check.name, check.value, check.reason or "")
            for check in astrometrics.jobs.get_checks(job)
            if check.outcome == "failed" and check.name.startswith(_STACK_CHECK_PREFIXES)
        ]
    if not checks:
        subject_id = f"{target.id}/{os.path.basename(stack.stacked_image)}"
        checks = [
            (row.metric, row.value, row.reason or "")
            for row in astrometrics.quality.records.query(target=target, level="stack").items
            if row.subject.subject_id == subject_id
            and row.check_outcome == "failed"
            and row.metric.startswith(_STACK_CHECK_PREFIXES)
        ]
    return stack_warning_names(checks)
