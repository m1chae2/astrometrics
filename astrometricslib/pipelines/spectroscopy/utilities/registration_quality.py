"""Checking the alignment quality of spectroscopy images.

When we stack regular images, we can check how sharp they are (the FWHM).
But spectroscopy images are mostly stretched-out streaks of light, so that
doesn't work. Instead, we check the single round dot (the 'zero-order star')
that creates each streak. This module checks if that star jumps around or
fades out, which means the software might be confused and ruining the stack.

Siril's per-frame "rmse" column is really the frame's sky background level,
not a registration error, so this check no longer tests it. Sky changes are
caught by the set-aside check's cloud check and the background-homogeneity
check.
"""

import itertools
import math
from typing import Any

import numpy as np
from astropy.stats import sigma_clip

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

MIN_MATCHED_STAR_PAIRS = TunedParameter(
    name="spectroscopy.min_matched_star_pairs",
    default=10,
    unit="count",
    description="The fewest matched star pairs a registration needs to be judged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-29",
)
ZERO_ORDER_POSITION_JUMP_OUTLIER_SIGMA = TunedParameter(
    name="spectroscopy.zero_order_position_jump_outlier_sigma",
    default=3.0,
    unit="sigma",
    description="A zero-order position jump beyond this many sigma is an outlier.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-29",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13",),
)
ZERO_ORDER_AMPLITUDE_OUTLIER_SIGMA = TunedParameter(
    name="spectroscopy.zero_order_amplitude_outlier_sigma",
    default=2.5,
    unit="sigma",
    description="A zero-order amplitude beyond this many sigma is an outlier.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-29",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13",),
)

# astropy.stats.sigma_clip has no "unbounded" sigma_upper/sigma_lower
# sentinel; a very large finite bound achieves the same "don't clip on
# this side" effect for the one-sided (low_is_bad) case below.
_UNBOUNDED_SIGMA = 1e300


def flag_outliers(values: list[float | None], sigma_threshold: float, low_is_bad: bool = False) -> list[bool]:
    """Find values that are weirdly different from the rest.

    This function calculates the average and then flags any numbers that
    are too far away from that average (measured in standard deviations),
    via a single-pass `astropy.stats.sigma_clip`.

    Parameters
    ----------
    values : `list` of `float` or `None`
        The list of numbers to check. Empty (None) values are ignored.
    sigma_threshold : `float`
        How many standard deviations away a number has to be to get flagged.
    low_is_bad : `bool`, optional
        If True, only flag numbers that are unusually small (like a fading
        star).
        If False, flag numbers that are unusually small or large.

    Returns
    -------
    flags : `list` of `bool`
        A list of True/False flags. True means the number was weird.
    """
    data = np.ma.masked_invalid(np.array([np.nan if v is None else v for v in values], dtype=float))
    if data.count() < 2:
        return [False] * len(values)

    if low_is_bad:
        clipped = sigma_clip(
            data,
            sigma_lower=sigma_threshold,
            sigma_upper=_UNBOUNDED_SIGMA,
            maxiters=1,
            cenfunc="mean",
            stdfunc="std",
            masked=True,
        )
    else:
        clipped = sigma_clip(
            data, sigma=sigma_threshold, maxiters=1, cenfunc="mean", stdfunc="std", masked=True
        )

    # Missing (None) values are already masked going in; only report
    # newly-masked entries as flagged outliers.
    already_missing = np.ma.getmaskarray(data)
    outlier_mask = np.ma.getmaskarray(clipped) & ~already_missing
    return outlier_mask.tolist()


def evaluate_spectral_registration_quality(
    frame_paths: list[str],
    seq_frames: list[dict[str, float]],
    zero_order_stars: list[dict[str, float] | None],
) -> list[dict[str, Any]]:
    """Check each image frame for problems aligning the spectrum.

    Parameters
    ----------
    frame_paths : `list` of `str`
        The file locations for the images being checked.
    seq_frames : `list` of `dict`
        Alignment stats from Siril (only 'star_count' is used; the sky
        background level it also holds is not checked here, because it
        says nothing about alignment).
    zero_order_stars : `list` of `dict` or `None`
        Details about the zero-order star in each frame (x/y position,
        brightness).
        Can be None if the software couldn't find the star.

    Returns
    -------
    flagged_frames : `list` of `dict`
        A list of frames with warnings. Each item has a 'path' and a 'reason'.

    Notes
    -----
    The three input lists must match up perfectly (e.g., the first item in
    each list describes the first image frame).
    """
    min_matched_star_pairs = resolve(MIN_MATCHED_STAR_PAIRS).value
    n = len(frame_paths)
    if len(seq_frames) != n or len(zero_order_stars) != n:
        return []

    nb_stars = [f.get("star_count") for f in seq_frames]
    peak_to_background_ratios = [s["peak_to_background_ratio"] if s else None for s in zero_order_stars]

    position_jumps: list[float | None] = [None]
    for prev, curr in itertools.pairwise(zero_order_stars):
        if prev is None or curr is None:
            position_jumps.append(None)
        else:
            position_jumps.append(math.hypot(curr["x"] - prev["x"], curr["y"] - prev["y"]))

    low_star_count_flags = [count is not None and count < min_matched_star_pairs for count in nb_stars]
    dim_zero_order_flags = flag_outliers(
        peak_to_background_ratios, resolve(ZERO_ORDER_AMPLITUDE_OUTLIER_SIGMA).value, low_is_bad=True
    )
    position_jump_flags = flag_outliers(position_jumps, resolve(ZERO_ORDER_POSITION_JUMP_OUTLIER_SIGMA).value)

    flagged_frames = []
    for i, path in enumerate(frame_paths):
        reasons = []
        if low_star_count_flags[i]:
            reasons.append(f"low matched star count ({nb_stars[i]})")
        if dim_zero_order_flags[i]:
            reasons.append("dim zero-order star")
        if position_jump_flags[i]:
            reasons.append("zero-order star position jump")
        if reasons:
            flagged_frames.append({"path": path, "reason": "; ".join(reasons)})

    return flagged_frames
