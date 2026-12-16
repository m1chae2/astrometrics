"""Purpose: Unit tests for the side-band continuum both detectors share.

Description: The feature detector measures a dip's depth against a polynomial
fitted to two bands beside the line, and the equivalent-width measurement
integrates the same dip against the same kind of continuum. Both call
`side_band_continuum`, so they cannot use different continuums for one line.
These tests check the helper against numpy and check that the two callers
agree on the continuum.
"""

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import measure_equivalent_width
from astrometricslib.pipelines.spectroscopy.processing.side_band_continuum import (
    evaluate_continuum,
    fit_continuums,
    has_both_sides,
    side_band_mask,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    CONTINUUM_POLYNOMIAL_DEGREE,
    _measure_dip,
    _shoulder_edges,
)


def test_batched_continuum_fit_matches_numpy_polyfit_and_polyval() -> None:
    """The batched continuum fit matches numpy, row by row."""
    generator = np.random.default_rng(3)
    offsets = np.sort(generator.uniform(-200.0, 200.0, (6, 40)), axis=1)
    values = 100.0 + 0.05 * offsets + generator.normal(0.0, 1.0, (6, 40))
    degree = resolve(CONTINUUM_POLYNOMIAL_DEGREE).value

    coefficients = fit_continuums(offsets, values, degree)
    curves = evaluate_continuum(coefficients, offsets)

    for row in range(offsets.shape[0]):
        expected = np.polyfit(offsets[row], values[row], degree)
        np.testing.assert_allclose(coefficients[row], expected, rtol=1e-10, atol=1e-12)
        np.testing.assert_allclose(curves[row], np.polyval(expected, offsets[row]), rtol=1e-12)


def test_the_side_bands_exclude_the_core_and_need_both_sides() -> None:
    """The bands lie between the edges and need both sides."""
    offsets = np.arange(-150.0, 151.0, 10.0)

    in_band = side_band_mask(offsets, 50.0, 100.0)

    assert not in_band[np.abs(offsets) <= 50.0].any()
    assert not in_band[np.abs(offsets) > 100.0].any()
    assert in_band[np.isclose(np.abs(offsets), 60.0)].all()
    assert bool(has_both_sides(offsets, in_band))
    assert not bool(has_both_sides(offsets, in_band & (offsets > 0)))


def test_the_detector_and_the_equivalent_width_use_one_continuum() -> None:
    """On a quadratic continuum with a dip, both measure the same deficit.

    The dip depth is a share of the mean continuum and the equivalent width
    integrates the same deficit, so a flat-bottomed dip of depth `d` and width
    `w` gives a depth near `d` and an equivalent width near `d * w`.
    """
    wavelength = np.arange(3800.0, 6000.0, 5.0)
    x = (wavelength - 4900.0) / 1000.0
    continuum = 1000.0 * (1.0 + 0.1 * x - 0.04 * x**2)
    intensity = continuum.copy()
    in_dip = np.abs(wavelength - 4861.0) <= 25.0
    intensity[in_dip] *= 0.8
    degree = resolve(CONTINUUM_POLYNOMIAL_DEGREE).value
    inner, outer = _shoulder_edges(25.0, 25.0)

    dip = _measure_dip(wavelength, intensity, 4861.0, 25.0, 25.0)
    width = measure_equivalent_width(
        wavelength, intensity, np.full_like(wavelength, 5.0), 4861.0, 16.0, inner, outer - inner, degree
    )

    assert dip is not None
    assert width is not None
    assert dip.depth == pytest.approx(0.2, abs=1e-6)
    assert width.equivalent_width_angstrom == pytest.approx(0.2 * 50.0, rel=0.05)
