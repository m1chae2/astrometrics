"""Tests for working out a light curve's quality from its points."""

import numpy as np
import pytest

from astrometricslib.utilities.light_curve_quality import light_curve_quality, scatter_over_predicted


def test_the_scatter_is_divided_by_what_the_error_bars_predict() -> None:
    """The ratio is that of the variability indices' scatter and error."""
    from astrometricslib.pipelines.photometry.processing.variability_indices import extract_series
    from astrometricslib.pipelines.photometry.test.state_helpers import make_state

    rng = np.random.default_rng(3)
    values = rng.normal(1.0, 0.02, 40)
    state = make_state("S", values, normalized_err=np.full(40, 0.01))
    series = extract_series(state)
    assert series is not None and series.error_mag is not None

    ratio = scatter_over_predicted(state.curve.values(), state.curve.value_errors())

    assert ratio == pytest.approx(series.rms_mag / series.error_mag, rel=1e-12)
    assert ratio == pytest.approx(2.0, rel=0.3)


@pytest.mark.parametrize(
    ("values", "errors"),
    [
        ([1.0, 1.1, 0.9], [0.01] * 3),
        ([1.0] * 6, [0.01] * 5 + [np.nan]),
        ([-1.0] * 6, [0.01] * 6),
        ([np.nan] * 6, [0.01] * 6),
    ],
    ids=["too few points", "a missing error bar", "no brightness", "no value"],
)
def test_the_scatter_is_not_measured_without_usable_points(values: list[float], errors: list[float]) -> None:
    """The ratio is `None`, never a made-up number."""
    assert scatter_over_predicted(np.array(values), np.array(errors)) is None


def test_the_coverage_counts_every_session_and_the_scatter_the_largest_setup() -> None:
    """One night of 10 points and one lost to saturation cover 10 of 30."""
    small, large = np.array([1.0, 1.4] * 3), np.array([1.0, 1.02] * 5)

    quality = light_curve_quality(
        {"night-1": 10, "night-2": 0},
        7,
        {"night-1": 20, "night-2": 10, "night-3": 99},
        [("a", small, np.full(6, 0.01)), ("b", large, np.full(10, 0.01))],
    )

    assert quality.frame_coverage_fraction == pytest.approx(1 / 3)
    assert quality.saturated_points_removed == 7
    assert quality.scatter_over_predicted == scatter_over_predicted(large, np.full(10, 0.01))
    assert light_curve_quality({}, 0, {}, []).frame_coverage_fraction is None
