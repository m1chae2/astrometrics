"""Unit tests for the variability helpers of `VariabilityAnalyzer`.

Covers the ensemble and variability helpers that stay on
`VariabilityAnalyzer` and its module-level functions. Tests of the
per-frame helpers themselves (aperture flux, saturation flagging, centroid
re-location, frame offset) live in `test_frame_photometry.py`.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    _adaptive_cv_cutoff,
    _compute_star_coefficients_of_variation,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_state


def test_adaptive_cv_cutoff_matches_a_hand_computed_mad() -> None:
    """Pins the cutoff, now computed via `scipy.stats.median_abs_deviation`."""
    cv_list = [0.01, 0.02, 0.02, 0.03, 0.08]

    result = _adaptive_cv_cutoff(cv_list, mad_multiplier=3.0)

    median_cv = float(np.median(cv_list))
    hand_rolled_mad = float(np.median(np.abs(np.array(cv_list) - median_cv)))
    assert result.cutoff == pytest.approx(max(0.02, median_cv + 3.0 * max(1e-4, hand_rolled_mad)))
    assert result.median_cv == pytest.approx(median_cv)
    assert result.mad_cv == pytest.approx(hand_rolled_mad)


def test_the_variability_step_keeps_the_catalog_values_and_sets_the_scatter() -> None:
    """The scatter step sets the mean and the CV and leaves the catalog alone.

    Regression: an instrument magnitude from the star finder once replaced a
    star's catalog magnitude (BD+33 3249 showed -14.5 instead of its catalog
    value). The step must set only the mean flux and the coefficient of
    variation (standard deviation, with one degree of freedom removed, over
    the mean) and touch neither the star's catalog values nor its
    instrument magnitude.
    """
    catalog_values = object()
    catalog_star = make_state("cataloged", [1.0, 1.1, 0.9, 1.0])
    catalog_star.catalog = catalog_values
    unknown_star = make_state("unknown", [1.0, 1.1, 0.9, 1.0])

    cv_list = _compute_star_coefficients_of_variation([catalog_star, unknown_star])

    expected_cv = float(np.std([1.0, 1.1, 0.9, 1.0], ddof=1) / np.mean([1.0, 1.1, 0.9, 1.0]))
    assert cv_list == pytest.approx([expected_cv, expected_cv])
    assert catalog_star.mean_flux == pytest.approx(1.0)
    assert catalog_star.coefficient_of_variation == pytest.approx(expected_cv)
    assert catalog_star.catalog is catalog_values
    assert unknown_star.catalog is None
    assert catalog_star.instrumental_mag is None
    assert unknown_star.instrumental_mag is None
