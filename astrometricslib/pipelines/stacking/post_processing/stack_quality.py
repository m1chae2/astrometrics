"""Rules for deciding if a stacked image is good enough.

This file contains the logic for checking the quality of the final image
after the stacking process is finished. It checks things like whether the
final image is blurrier than the original single frames, and whether too
many pixels had to be thrown out.
"""

import math
from collections.abc import Sequence

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

# From the original plan text. The ratio is the stack's FWHM divided by the
# FWHM its input frames predict (see `expected_stack_fwhm`), both measured
# with `measure_image_fwhm`. Re-measured on 2026-11-21 with the weighted
# prediction over every frame, on fifteen ASI533MM Pro stacks of the library
# copy: 0.76 (NGC 2244) to 1.13 (M 31, NGC 1893), so the flag does not fire
# on a normal stack (STK-25). The first check (plain RMS of at most 15
# frames, six stacks, 2026-10-03) gave 0.77 to 1.16. Against the median of
# the inputs those stacks ranged up to 1.34 (M 81), which is why the RMS is
# used. True-positive sensitivity -- whether 1.2x catches a *genuine*
# registration failure -- remains unvalidated: no real failed-registration
# session exists in the library to check against.
DEFAULT_FWHM_DEGRADATION_RATIO = TunedParameter(
    name="stacking.default_fwhm_degradation_ratio",
    default=1.2,
    unit="ratio",
    description="Ratio of a frame's star width to the stack's above which the width counts as degraded.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 52", "M 31", "NGC 7331", "M 57", "M 101", "M 42"),
)

# Validated against three real sessions (see stack_quality_validation_plan
# memory / logs/rejection_threshold_analysis_*.json): rejected_fraction never
# exceeded ~10% even on NGC 2403's cloud-affected 70f session at the loosest
# tested sigma. 15% has real headroom above normal sessions, but is also known
# to be a weaker signal than FWHM -- NGC 2403's problem was invisible in
# rejected_fraction and only showed up in FWHM.
DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD = TunedParameter(
    name="stacking.default_rejected_fraction_flag_threshold",
    default=0.15,
    unit="fraction",
    description="Share of rejected pixels above which a stack is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-24",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 81", "NGC 2403"),
)


def expected_stack_fwhm(input_fwhms: Sequence[float], weights: Sequence[float] | None = None) -> float | None:
    """Predict the star width of a stack from the widths of its input frames.

    A stack's star is the weighted average of the stars in its frames, after
    each frame is scaled to the same brightness. For round Gaussian stars of
    widths w1, w2, ... that average has a variance equal to the weighted mean
    of the individual variances, so its FWHM is the weighted root mean square
    (RMS) of the individual FWHMs: sqrt(sum(a_i w_i^2) / sum(a_i)), where a_i
    is frame i's weight in the stack. With equal weights this is the plain
    RMS. A set of frames from nights with different seeing therefore stacks
    wider than its median frame, and a check against the median would call
    that normal blur a failure. A stack weighted by star width counts its
    sharp frames more, so it is sharper than the plain RMS says.

    Parameters
    ----------
    input_fwhms : `Sequence` [`float`]
        The FWHM of each of the stack's input frames, in pixels.
    weights : `Sequence` [`float`], optional
        The weight each frame had in the stack, in any scale, in the order of
        `input_fwhms`. Equal weights when omitted.

    Returns
    -------
    expected : `float` or `None`
        The weighted RMS of the widths, or `None` for an empty list or when
        the weights add up to zero.

    Raises
    ------
    ValueError
        If `weights` is not the same length as `input_fwhms`.
    """
    if not input_fwhms:
        return None
    if weights is None:
        weights = [1.0] * len(input_fwhms)
    if len(weights) != len(input_fwhms):
        raise ValueError(f"{len(weights)} weights were given for {len(input_fwhms)} widths")
    total_weight = math.fsum(weights)
    if not total_weight > 0:
        return None
    weighted_squares = math.fsum(
        weight * width * width for weight, width in zip(weights, input_fwhms, strict=True)
    )
    return float((weighted_squares / total_weight) ** 0.5)


def is_stacked_fwhm_degraded(
    stacked_fwhm: float,
    expected_fwhm: float,
    degradation_ratio: float | None = None,
) -> bool:
    """Check if the final stacked image is blurrier than it should be.

    Normally, combining images makes the stars about as wide as the frames
    they came from (see `expected_stack_fwhm`). If the final image is
    significantly wider than that, it usually means the software failed to
    align the images correctly before adding them together.

    Parameters
    ----------
    stacked_fwhm : `float`
        The star width of the finished stack, in pixels.
    expected_fwhm : `float`
        The star width the stack should have, in pixels (see
        `expected_stack_fwhm`).
    degradation_ratio : `float`, optional
        How much wider than expected counts as degraded.
        If `None`, the value of `DEFAULT_FWHM_DEGRADATION_RATIO` is used.

    Returns
    -------
    is_degraded : `bool`
        True if the final image is much blurrier than expected.
    """
    if degradation_ratio is None:
        degradation_ratio = resolve(DEFAULT_FWHM_DEGRADATION_RATIO).value
    if expected_fwhm <= 0:
        return False
    return stacked_fwhm > expected_fwhm * degradation_ratio


def is_rejected_fraction_significant(
    rejected_fraction: float,
    flag_threshold: float | None = None,
) -> bool:
    """Check if too many pixels were thrown out during stacking.

    Returns
    -------
    is_significant : `bool`
        True if the percentage of rejected pixels is above the warning limit.
    """
    if flag_threshold is None:
        flag_threshold = resolve(DEFAULT_REJECTED_FRACTION_FLAG_THRESHOLD).value
    return rejected_fraction >= flag_threshold


# A stack whose pixels are mostly exactly zero has had more subtracted than the
# sky it held: on the Nikon D5300, 15 of the 59 library stacks were 98% to
# 100% zero (the dark master already holds the bias and Siril subtracted the
# bias again, measured 2026-09-21), while no other imaging stack had more than
# 39% zero pixels (Vega L, a bright star on a dark sky; the rest had 6% or
# fewer). 50% falls between the two groups. Spectral stacks have their own,
# much lower limit (below): the 93% once quoted here for Vega's spectral stack
# was a symptom (raw frames clipped at zero), not a normal sky.
DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD = TunedParameter(
    name="stacking.default_zero_fraction_flag_threshold",
    default=0.5,
    unit="fraction",
    description="Share of exactly zero pixels above which a stack is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-26",
    status=EvidenceStatus.MEASURED,
    measured_on=("59 library stacks", "17 spectral stacks"),
    allowed_range=(0.1, 0.95),
    # A sample is one stack of the camera.
    minimum_sample=10,
)

# The same test for spectral stacks. The stored zero pixel share of every
# spectral stack in the library under stacks/ (17 stacks, read 2026-10-12):
#   0% (13 stacks): Alcor, Navi, M 57, M 27, Albireo, Vega, Mirach, Mars,
#       Mirfak, Alhena, Aldebaran, Schedar, M 13
#   0.28%: Deneb;  0.4%: Arcturus (its raw frames are clipped, see below)
#   32%: Sirius  (the matched dark removed the sky; a known bad stack)
#   35%: Alnath  (every exposure group clipped at zero in the camera)
# Clean stacks stay at or under 0.4%; the two known-bad stacks start at 32%.
# 5% sits in that gap, more than ten times above the cleanest group's worst
# and six times below the lowest bad one. Vega and Albireo read 0% although
# their short raw frames are clipped, because the long groups fill in their
# faint pixels, so this limit does NOT detect clipped raw frames: the
# `raw_frame_clipping` gate does. Validated only on the ASI533MM Pro and the
# Nikon D5300 stacks of this library.
SPECTRAL_ZERO_FRACTION_FLAG_THRESHOLD = TunedParameter(
    name="stacking.spectral_zero_fraction_flag_threshold",
    default=0.05,
    unit="fraction",
    description="Share of exactly zero pixels above which a spectral stack is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-26",
    status=EvidenceStatus.MEASURED,
    measured_on=("59 library stacks", "17 spectral stacks"),
    allowed_range=(0.005, 0.5),
    # A sample is one stack of the camera.
    minimum_sample=10,
)

# Siril prints "many negative pixels (N%)" after subtracting the dark. In the
# blank D5300 runs N was 99 and 100; the ASI533 runs never printed it. 50% is
# a stack that is mostly over-subtracted.
DEFAULT_NEGATIVE_PIXEL_FLAG_PERCENT = TunedParameter(
    name="stacking.default_negative_pixel_flag_percent",
    default=50,
    unit="percent",
    description="Percent of negative pixels after dark subtraction above which a stack is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-26",
    allowed_range=(10, 95),
    # A sample is one stack of the camera.
    minimum_sample=10,
)


def zero_fraction_threshold(is_spectral: bool) -> float:
    """Choose the zero pixel limit that applies to a stack.

    Parameters
    ----------
    is_spectral : `bool`
        Whether the stack is spectral.

    Returns
    -------
    threshold : `float`
        `SPECTRAL_ZERO_FRACTION_FLAG_THRESHOLD` for a spectral stack,
        `DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD` for an image.
    """
    return (
        resolve(SPECTRAL_ZERO_FRACTION_FLAG_THRESHOLD).value
        if is_spectral
        else resolve(DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD).value
    )


def is_zero_fraction_significant(
    zero_fraction: float,
    flag_threshold: float | None = None,
) -> bool:
    """Check if a stacked image is mostly zeros.

    Returns
    -------
    is_significant : `bool`
        True if the share of exactly-zero pixels is at or above the limit.
    """
    if flag_threshold is None:
        flag_threshold = resolve(DEFAULT_ZERO_FRACTION_FLAG_THRESHOLD).value
    return zero_fraction >= flag_threshold


def is_negative_pixel_percent_significant(
    negative_percent: float,
    flag_threshold: float | None = None,
) -> bool:
    """Check if Siril reported most of a frame as negative after calibration.

    Returns
    -------
    is_significant : `bool`
        True if the reported percentage is at or above the limit.
    """
    if flag_threshold is None:
        flag_threshold = resolve(DEFAULT_NEGATIVE_PIXEL_FLAG_PERCENT).value
    return negative_percent >= flag_threshold
