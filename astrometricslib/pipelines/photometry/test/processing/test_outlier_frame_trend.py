"""Purpose: Test the photometry frame-outlier rule against slow drifts.

Description: A frame is rejected when its ensemble level is an outlier both
against the whole night's median and against the median of its neighbors in
time. These tests give the rule synthetic nights whose truth is known. A slow
drift of the level (a drift out of focus) must keep every frame, a sudden dip
(a cloud) must be rejected, and a night whose level is constant must be
judged as before.
"""

from datetime import datetime, timedelta

import numpy as np
from astropy.stats import sigma_clip

from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    VariabilityAnalyzer,
    clipped_against_local_trend,
)

FRAME_COUNT = 120
NOISE_FRACTION = 0.002


def _night(shape: np.ndarray, seed: int = 5) -> dict[datetime, float]:
    """Build the ensemble levels of a night from a noise-free shape.

    Parameters
    ----------
    shape : `numpy.ndarray`
        The level of each frame before noise, in ADU per second.
    seed : `int`, optional
        Seed of the noise.

    Returns
    -------
    levels : `dict` [`datetime.datetime`, `float`]
        The level of each frame, keyed by its start time (one frame a minute).
    """
    noise = np.random.default_rng(seed).normal(0.0, NOISE_FRACTION, len(shape))
    start = datetime(2026, 11, 5, 4, 0, 0)
    return {
        start + timedelta(minutes=index): float(level * (1.0 + n))
        for index, (level, n) in enumerate(zip(shape, noise, strict=True))
    }


def _drifting_shape() -> np.ndarray:
    """Build a level that falls 7 percent over about 50 frames and stays down.

    The first frames sit far from the night's median level, so the
    whole-night clip alone rejects them, as it did for M 31 on 2026-11-05.

    Returns
    -------
    shape : `numpy.ndarray`
        The level of each frame, in ADU per second.
    """
    frames = np.arange(FRAME_COUNT)
    return 930.0 + 70.0 / (1.0 + np.exp((frames - 35.0) / 10.0))


def _rejected_indices(levels: dict[datetime, float]) -> list[int]:
    """Run the frame-outlier rule and list the frames it rejects.

    Parameters
    ----------
    levels : `dict` [`datetime.datetime`, `float`]
        The ensemble level of each frame.

    Returns
    -------
    rejected : `list` [`int`]
        The indices, in time order, of the rejected frames.
    """
    analyzer = VariabilityAnalyzer()
    kept = analyzer._reject_outlier_frames(levels)
    return [index for index, stamp in enumerate(sorted(levels)) if stamp not in kept]


def test_a_slow_drift_of_the_level_keeps_every_frame() -> None:
    """A level that falls 7 percent over about 50 frames loses no frame."""
    levels = _night(_drifting_shape())
    whole_night = sigma_clip(
        np.array([levels[stamp] for stamp in sorted(levels)]),
        sigma=3.0,
        maxiters=3,
        cenfunc="median",
        stdfunc="mad_std",
    ).mask
    assert whole_night.sum() > 0
    assert _rejected_indices(levels) == []


def test_a_sudden_dip_in_a_drifting_night_is_rejected() -> None:
    """A 9 percent dip of three frames in a drifting night is rejected."""
    shape = _drifting_shape()
    shape[90:93] *= 0.91
    assert _rejected_indices(_night(shape)) == [90, 91, 92]


def test_a_constant_level_is_judged_as_before() -> None:
    """A constant level gives the same rejections as the whole-night clip.

    The reference is the clip the rule used before the neighbor test was
    added: 3 sigma about the median, with the median absolute deviation.
    """
    shape = np.full(FRAME_COUNT, 1000.0)
    shape[40] *= 0.9
    shape[77] *= 1.08
    levels = _night(shape, seed=3)
    clipped = sigma_clip(
        np.array([levels[stamp] for stamp in sorted(levels)]),
        sigma=3.0,
        maxiters=3,
        cenfunc="median",
        stdfunc="mad_std",
    ).mask
    assert _rejected_indices(levels) == np.flatnonzero(clipped).tolist()
    assert {40, 77} <= set(_rejected_indices(levels))


def test_the_neighbor_clip_flags_a_jump_on_a_ramp() -> None:
    """On a ramp with a one-frame jump, the neighbor clip flags the jump."""
    ramp = np.linspace(1000.0, 900.0, 80) * (1.0 + np.random.default_rng(1).normal(0.0, NOISE_FRACTION, 80))
    ramp[40] *= 0.9
    flagged = np.flatnonzero(clipped_against_local_trend(ramp, 31))
    assert 40 in flagged
    assert len(flagged) <= 8
