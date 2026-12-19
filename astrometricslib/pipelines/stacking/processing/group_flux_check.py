"""Choosing a group's normalization and checking that its stack kept the light.

Two safeguards for the group stacks of a target (see `exposure_groups`):

1. Before a group is stacked, `choose_group_normalization` looks at a few of
   its raw frames. Siril's ``addscale`` normalization multiplies each frame by
   a scale it takes from the frame's spread (a median absolute deviation, MAD).
   A frame that is mostly clipped at zero (a camera offset of 0 and a short
   exposure) has a spread that comes from how the frame was resampled to
   register it, not from the light. The scale then can be far from 1: on the
   Vega 0.25 s group it cut the trail from 6324 to 255 counts (-96%), and on
   the May 0.5 s group it multiplied the light by 1.78. For such a group
   ``add`` (a shift only) is used.
2. After a group is stacked, `measure_stack_flux_ratio` compares the light in
   the stack with the light in its own frames, and `judge_stack_flux_ratio`
   says whether the stack kept it. A stack is an average of its frames, so
   the bright-pixel flux of the stack should equal that of one frame. A group
   whose stack has less than half or more than twice that flux is left out;
   one that is off by a quarter to a half is kept with a warning.

The flux is the sum, over the pixels more than `FLUX_BRIGHT_PIXEL_ADU` above
the sky, of how far they are above the sky. The sky is the sigma-clipped
median (`astropy.stats.sigma_clipped_stats`). Only bright pixels count, so
the zero-clipped sky of a short exposure, a dark-subtraction offset, and
faint noise do not decide the ratio.
"""

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.stats import sigma_clipped_stats

from astrometricslib._internal.drivers.fits_access import read_data
from astrometricslib.foundation.constants import FULL_SCALE_COUNTS
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.stacking.processing.group_combination import frame_path

logger = logging.getLogger(__name__)

__all__ = [
    "FLUX_BRIGHT_PIXEL_ADU",
    "FLUX_FRAMES_SAMPLED",
    "STACK_FLUX_LEFT_OUT_RANGE",
    "STACK_FLUX_WARNING_RANGE",
    "TOO_EMPTY_TO_LINE_UP_ZERO_FRACTION",
    "ZERO_DOMINATED_FRAME_FRACTION",
    "StackFluxJudgement",
    "choose_group_normalization",
    "describe_flux_lost_group",
    "describe_flux_warning",
    "describe_group_too_empty_to_line_up",
    "judge_stack_flux_ratio",
    "measure_bright_flux",
    "measure_stack_flux_ratio",
]

# The measurements behind the three limits below, all on the library of
# 2026-12-18 (ASI533MM Pro, offset 0): the group stacks that lost their light
# read 0.02-0.07 of their frames' flux (Albireo L 0.25, 0.05 and 0.1 s), 0.03
# (Vega spectral 0.25 s) and 0.36-0.37 (Albireo spectral 0.05 and 0.1 s), and
# about 35 healthy group stacks read 0.6-1.4.
_FLUX_CHECK_MEASURED_ON = (
    "Vega spectral 0.05 s and 0.25 s groups",
    "Albireo L 0.05, 0.1 and 0.25 s groups",
    "Albireo spectral 0.05 and 0.1 s groups",
    "Alnath spectral 0.1 and 0.25 s groups",
)

# A frame whose pixels are mostly exactly zero has a median of 0, and the MAD
# Siril scales by is then set by the few pixels that are not zero (stars and
# the interpolation at their edges). More than half of the pixels at zero is
# the point where the median itself is zero, which is the definition used.
# Albireo's spectral groups read 0.87 (0.2 s) and 0.66 (0.5 s) zero pixels and
# lost or gained light; the 1 s group (0.28 zero) and the 10 s group (0) did
# not.
ZERO_DOMINATED_FRAME_FRACTION = TunedParameter(
    name="stacking.zero_dominated_frame_fraction",
    default=0.5,
    unit="fraction of pixels",
    description=(
        "Share of a frame's pixels at exactly zero above which the group is stacked with a shift-only "
        "normalization (the frame's median is zero)."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D70",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

# A spectral group whose frames are almost all zero cannot be lined up. On
# the library of 2026-12-18 the groups that failed standard, relaxed and
# phase-correlation registration (only the reference frame aligned, frame
# correlation about 0.03) had 94.3% (Vega 0.02 s), 94.4% (Albireo 0.02 s) and
# 93.4% (Albireo 0.05 s) of their pixels at zero. The groups that did line
# up had at most 93.1% (Vega 0.05 s, mean 92.9%), 91.8% (Alnath 0.1 s) and
# 91.7% (Albireo 0.1 s). Samples of six frames read the same to 0.1%. The
# limit lies between the two sets, only 0.3% from the nearest healthy group,
# so it is provisional: a group just above it is skipped, and the stack
# runner's check that fewer than two frames aligned stays as the backstop.
TOO_EMPTY_TO_LINE_UP_ZERO_FRACTION = TunedParameter(
    name="stacking.too_empty_to_line_up_zero_fraction",
    default=0.932,
    unit="fraction of pixels",
    description=(
        "Share of a spectral group's pixels at exactly zero above which the group is skipped before "
        "stacking, because too little of its frames is left to line them up."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D87",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

# The pixels more than this far above the sky count as light. A 0.05 s trail
# of a mag 4 star holds hundreds to thousands of counts per pixel; the read
# noise of the camera is a few counts, so 300 sits far above the noise and
# far below the trails that matter. The same value was used for the audit
# that found the lost groups.
FLUX_BRIGHT_PIXEL_ADU = TunedParameter(
    name="stacking.flux_bright_pixel_adu",
    default=300.0,
    unit="ADU",
    description="Height above the sky, in counts, above which a pixel counts as light in the flux check.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D71",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

# Frames read for the flux of a group. The audit used six; the flux of a
# frame varies by a few percent with guiding, far inside the 0.5-2 limits.
FLUX_FRAMES_SAMPLED = TunedParameter(
    name="stacking.flux_frames_sampled",
    default=6,
    unit="frames",
    description="Number of raw frames of a group read to measure the light its stack should keep.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

# A group whose stack reads outside this range of its frames' flux is left
# out. The lost groups read 0.02-0.37, and the healthy ones 0.6-1.4, so 0.5
# and 2 sit between them with the same margin a believable gain has (see
# `PLAUSIBLE_GAIN_RANGE`).
STACK_FLUX_LEFT_OUT_RANGE = TunedParameter(
    name="stacking.stack_flux_left_out_range",
    default=(0.5, 2.0),
    unit="ratio",
    description=(
        "Range (low, high) of the stack's flux over its frames' flux outside which the group is left out."
    ),
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D73",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

# A group whose stack reads outside this range, but inside the left-out
# range, is kept with a warning. The healthy groups read 0.6-1.4; the Vega
# 0.05 s group read 0.60 before the fix.
STACK_FLUX_WARNING_RANGE = TunedParameter(
    name="stacking.stack_flux_warning_range",
    default=(0.75, 1.5),
    unit="ratio",
    description=(
        "Range (low, high) of the stack's flux over its frames' flux outside which the kept group is "
        "warned about."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D74",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=_FLUX_CHECK_MEASURED_ON,
)

ADDSCALE_NORMALIZATION = "addscale"
ADD_NORMALIZATION = "add"


@dataclass(frozen=True)
class StackFluxJudgement:
    """What the flux check says about one group stack.

    Attributes
    ----------
    ratio : `float` or `None`
        The stack's bright-pixel flux over its frames', or `None` when the
        frames hold no measurable light.
    left_out : `bool`
        Whether the group should be left out.
    warning : `str` or `None`
        A sentence about a kept group whose ratio is outside the warning
        range, or `None`.
    """

    ratio: float | None
    left_out: bool
    warning: str | None


def choose_group_normalization(frames: list[Any]) -> tuple[str, float | None]:
    """Pick Siril's normalization for a group from its raw frames.

    Parameters
    ----------
    frames : `list`
        The group's frames, each with a ``path`` (or dictionary key
        ``"path"``).

    Returns
    -------
    normalization : `str`
        ``"add"`` for a group whose frames are mostly zero, ``"addscale"``
        otherwise (and when the frames cannot be read).
    zero_fraction : `float` or `None`
        The average share of pixels at exactly zero in the sampled frames,
        or `None` when no frame could be read.
    """
    sampled = resolve(FLUX_FRAMES_SAMPLED).value
    limit = resolve(ZERO_DOMINATED_FRAME_FRACTION).value
    fractions = []
    try:
        paths = [frame_path(frame) for frame in frames]
    except OSError as path_error:
        logger.warning("Could not choose the normalization from the frames: %s", path_error)
        return ADDSCALE_NORMALIZATION, None
    step = max(1, len(paths) // sampled)
    for path in paths[::step][:sampled]:
        try:
            data = read_data(path)
        except OSError as read_error:
            logger.warning("Could not read '%s' to choose the normalization: %s", path, read_error)
            continue
        if data is not None:
            fractions.append(float(np.mean(np.asarray(data) == 0)))
    if not fractions:
        return ADDSCALE_NORMALIZATION, None
    zero_fraction = float(np.mean(fractions))
    return (ADD_NORMALIZATION if zero_fraction > limit else ADDSCALE_NORMALIZATION), zero_fraction


def describe_group_too_empty_to_line_up(zero_fraction: float | None) -> str | None:
    """Say why a spectral group is skipped before stacking, if it should be.

    A spectral group whose frames are almost all clipped at zero has too
    little left in each frame to register against the others. Siril then
    fails with three star detection settings in turn, which costs three runs
    for no stack.

    Parameters
    ----------
    zero_fraction : `float` or `None`
        The average share of pixels at exactly zero in the group's sampled
        frames (see `choose_group_normalization`), or `None` when none could
        be read, which never skips a group.

    Returns
    -------
    reason : `str` or `None`
        A sentence that continues "the N s exposure group ...", or `None`
        when the group should be stacked.
    """
    if zero_fraction is None or zero_fraction <= resolve(TOO_EMPTY_TO_LINE_UP_ZERO_FRACTION).value:
        return None
    return (
        f"was skipped before stacking: {100 * zero_fraction:.1f}% of its pixels are clipped at zero, "
        "so too little of each frame is left to line the frames up (a longer exposure or a higher camera "
        "offset avoids this)"
    )


def measure_bright_flux(image: np.ndarray) -> float:
    """Add up the light in the bright pixels of an image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The pixels, in counts.

    Returns
    -------
    flux : `float`
        The sum, over the pixels more than `FLUX_BRIGHT_PIXEL_ADU` above the
        sigma-clipped median, of their height above it.
    """
    pixels = np.asarray(image, dtype=np.float64)
    if pixels.ndim == 3:
        pixels = pixels[0]
    _, sky, _ = sigma_clipped_stats(pixels, sigma=3.0, maxiters=3)
    height = pixels - float(sky)
    return float(height[height > resolve(FLUX_BRIGHT_PIXEL_ADU).value].sum())


def measure_stack_flux_ratio(frames: list[Any], stack_image: np.ndarray) -> float | None:
    """Compare the light in a group's stack with the light in its frames.

    Parameters
    ----------
    frames : `list`
        The group's frames, with a ``path`` each.
    stack_image : `numpy.ndarray`
        The group's stack in Siril's units (full scale is 1).

    Returns
    -------
    ratio : `float` or `None`
        The stack's bright-pixel flux over the mean of the sampled frames'.
        `None` when the frames hold no light above the limit.

    """
    sampled = resolve(FLUX_FRAMES_SAMPLED).value
    paths = [frame_path(frame) for frame in frames]
    step = max(1, len(paths) // sampled)
    fluxes = []
    for path in paths[::step][:sampled]:
        data = read_data(path)
        if data is not None:
            fluxes.append(measure_bright_flux(data))
    if not fluxes or float(np.mean(fluxes)) <= 0:
        return None
    stack_flux = measure_bright_flux(
        np.asarray(stack_image, dtype=np.float64) * resolve(FULL_SCALE_COUNTS).value
    )
    return stack_flux / float(np.mean(fluxes))


def _describe_brightness_change(ratio: float) -> str:
    """Say how much dimmer or brighter a stack is than its frames.

    Parameters
    ----------
    ratio : `float`
        The stack's flux over its frames'.

    Returns
    -------
    phrase : `str`
        For example ``"33 times dimmer than"``.
    """
    factor = 1.0 / ratio if ratio < 1.0 else ratio
    text = f"{factor:.0f}" if factor >= 10 else f"{factor:.1f}"
    return f"{text} times {'dimmer' if ratio < 1.0 else 'brighter'} than"


def describe_flux_lost_group(ratio: float) -> str:
    """Say in one sentence why a group was left out for its brightness.

    Parameters
    ----------
    ratio : `float`
        The stack's flux over its frames'.

    Returns
    -------
    reason : `str`
        A sentence that continues "the N s exposure group ...".
    """
    return (
        f"was left out: its stacked image is {_describe_brightness_change(ratio)} its own frames, "
        "so something went wrong while stacking it"
    )


def describe_flux_warning(ratio: float) -> str:
    """Say in one sentence that a kept group's stack differs from its frames.

    Parameters
    ----------
    ratio : `float`
        The stack's flux over its frames'.

    Returns
    -------
    sentence : `str`
        A sentence that continues "the N s exposure group ...".
    """
    return f"was kept, but its stacked image is {_describe_brightness_change(ratio)} its own frames"


def judge_stack_flux_ratio(ratio: float | None) -> StackFluxJudgement:
    """Say what to do with a group whose stack has this flux ratio.

    Parameters
    ----------
    ratio : `float` or `None`
        The stack's flux over its frames'. `None` is not judged.

    Returns
    -------
    judgement : `StackFluxJudgement`
        Left out when outside `STACK_FLUX_LEFT_OUT_RANGE`; a warning when
        outside `STACK_FLUX_WARNING_RANGE`.
    """
    if ratio is None:
        return StackFluxJudgement(None, False, None)
    out_low, out_high = resolve(STACK_FLUX_LEFT_OUT_RANGE).value
    warn_low, warn_high = resolve(STACK_FLUX_WARNING_RANGE).value
    if ratio < out_low or ratio > out_high:
        return StackFluxJudgement(ratio, True, None)
    if ratio < warn_low or ratio > warn_high:
        return StackFluxJudgement(ratio, False, describe_flux_warning(ratio))
    return StackFluxJudgement(ratio, False, None)
