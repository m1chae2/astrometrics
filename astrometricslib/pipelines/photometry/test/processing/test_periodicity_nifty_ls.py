"""Purpose: Check the batched nifty-ls Lomb-Scargle search against astropy.

Description: `lomb_scargle_search` finds the strongest peak of every shuffled
version of a light curve. With the optional ``nifty-ls`` package it does this
for a batch of shuffles in one call; without it, astropy does it one shuffle at
a time. The astropy path is the reference. These tests run both paths on light
curves shaped like the pipeline's (several nights, gaps, per-point errors, a
thinned two-stage grid, with and without a planted cycle) and require the same
verdicts, periods, false-alarm probabilities and shuffle counts, and powers
within 1e-6.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.processing import periodicity_search as search_module
from astrometricslib.pipelines.photometry.processing.periodicity_search import lomb_scargle_search

pytestmark = pytest.mark.skipif(not search_module.HAS_NIFTY_LS, reason="nifty-ls is not installed")


def _multi_night_light_curve(
    seed: int, nights: int, per_night: int, cycle_days: float | None, amplitude: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a light curve with nights, gaps, noise, errors and an outlier.

    Returns
    -------
    light_curve : `tuple` [`numpy.ndarray`, `numpy.ndarray`, `numpy.ndarray`]
        Times in days, brightness near 1, and a 1-sigma error per point.
    """
    rng = np.random.default_rng(seed)
    night_starts = np.cumsum(rng.integers(1, 4, size=nights)).astype(float)
    times = np.concatenate([start + np.sort(rng.uniform(0.0, 0.25, per_night)) for start in night_starts])
    errors = rng.uniform(0.004, 0.012, times.size)
    flux = 1.0 + rng.normal(0.0, 1.0, times.size) * errors
    if cycle_days is not None:
        flux = flux + amplitude * np.sin(2.0 * np.pi * times / cycle_days + 0.7)
    flux[rng.integers(0, flux.size)] += 0.05  # one bad point
    return times, flux, errors


CASES = [
    # (seed, nights, points per night, cycle in days, amplitude)
    (1, 3, 20, None, 0.0),
    (2, 3, 20, 0.11, 0.03),
    (3, 6, 12, 1.7, 0.02),
    (4, 2, 9, None, 0.0),
    (5, 8, 30, 3.3, 0.015),
    (6, 5, 25, None, 0.0),
]


@pytest.mark.parametrize("stop_above", [search_module.FALSE_ALARM_FOR_POSSIBLE, None])
@pytest.mark.parametrize("use_errors", [True, False])
@pytest.mark.parametrize("thinned", [False, True])
@pytest.mark.parametrize("seed, nights, per_night, cycle_days, amplitude", CASES)
def test_batched_search_matches_astropy(
    monkeypatch: pytest.MonkeyPatch,
    seed: int,
    nights: int,
    per_night: int,
    cycle_days: float | None,
    amplitude: float,
    thinned: bool,
    use_errors: bool,
    stop_above: float | None,
) -> None:
    """Verify the nifty-ls path and the astropy path give the same result.

    The fields compared are the verdict, the period, the false-alarm
    probability, the shuffle count, the cycles seen and the note (exactly), and
    the power (to 1e-6). A thinned grid (cap lowered to 300 points) makes the
    second stage run, and `stop_above=None` runs every planned shuffle.
    """
    if thinned:
        monkeypatch.setattr(search_module, "_MAXIMUM_SEARCH_GRID_POINTS", 300)
    times, flux, errors = _multi_night_light_curve(seed, nights, per_night, cycle_days, amplitude)
    given_errors = errors if use_errors else None

    monkeypatch.setattr(search_module, "HAS_NIFTY_LS", False)
    reference = lomb_scargle_search(
        times, flux, flux_errors=given_errors, stop_above=stop_above, shuffle_count=100
    )
    monkeypatch.setattr(search_module, "HAS_NIFTY_LS", True)
    batched = lomb_scargle_search(
        times, flux, flux_errors=given_errors, stop_above=stop_above, shuffle_count=100
    )

    assert batched.verdict == reference.verdict
    assert batched.best_period_days == reference.best_period_days
    assert batched.false_alarm_probability == reference.false_alarm_probability
    assert batched.shuffle_count == reference.shuffle_count
    assert batched.cycles_observed == reference.cycles_observed
    assert batched.notes == reference.notes
    assert batched.power == pytest.approx(reference.power, abs=1e-6)


def test_batched_search_matches_astropy_with_unsorted_times_and_missing_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify unsorted times and non-finite points do not split the paths.

    nifty-ls assumes sorted times unless told otherwise, and the search drops
    non-finite points before it starts, so both are checked together.
    """
    times, flux, errors = _multi_night_light_curve(11, 4, 15, 0.9, 0.02)
    order = np.random.default_rng(0).permutation(times.size)
    times, flux, errors = times[order], flux[order], errors[order]
    flux[3] = np.nan
    times[10] = np.inf

    monkeypatch.setattr(search_module, "HAS_NIFTY_LS", False)
    reference = lomb_scargle_search(times, flux, flux_errors=errors, shuffle_count=60, stop_above=None)
    monkeypatch.setattr(search_module, "HAS_NIFTY_LS", True)
    batched = lomb_scargle_search(times, flux, flux_errors=errors, shuffle_count=60, stop_above=None)

    assert batched.verdict == reference.verdict
    assert batched.best_period_days == reference.best_period_days
    assert batched.false_alarm_probability == reference.false_alarm_probability
    assert batched.shuffle_count == reference.shuffle_count
