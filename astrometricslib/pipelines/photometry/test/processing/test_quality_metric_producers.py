"""Tests for the two headline quality metrics.

Verifies that `catalog_match_separation_rms_arcsec` and
`light_curve_scatter_rms_mag` are correctly calculated and assigned.
These metrics are essential for reporting the quality of the
astrometry solve and the photometry light curves.
"""

import math

import numpy as np
import pytest

from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.photometry.processing.variability_analyzer import (
    median_light_curve_scatter_mag,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_curve, make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState


def _star(
    fluxes: list[float], normalized: list[float] | None = None, detrended: list[float] | None = None
) -> StarRunState:
    """Build a star whose light curve carries the given series.

    Parameters
    ----------
    fluxes : `list` [`float`]
        The raw flux of each point.
    normalized : `list` [`float`], optional
        The normalized flux of each point. By default there is none (NaN).
    detrended : `list` [`float`], optional
        The detrended flux of each point. By default there is none (NaN).

    Returns
    -------
    state : `StarRunState`
        The star.
    """
    count = len(fluxes)
    curve = make_curve(
        normalized if normalized is not None else [np.nan] * count,
        flux=fluxes,
        detrended=False,
    )
    if detrended is not None:
        curve.detrended = np.asarray(detrended, dtype=float)
    return make_state("star", curve=curve)


def test_a_perfectly_flat_star_scatters_at_zero() -> None:
    """No variation means no scatter."""
    stars = [_star([100.0] * 8)]

    assert median_light_curve_scatter_mag(stars) == pytest.approx(0.0)


def test_scatter_is_reported_in_magnitudes() -> None:
    """A known fractional scatter must convert to the right magnitude.

    A series alternating +/-10% about its mean has a fractional standard
    deviation whose magnitude equivalent is 2.5*log10(1 + sigma/mean).
    """
    fluxes = [110.0, 90.0] * 6
    stars = [_star(fluxes)]

    expected_fraction = pytest.approx(0.1, rel=0.05)
    result = median_light_curve_scatter_mag(stars)

    assert result is not None
    recovered_fraction = 10 ** (result / 2.5) - 1.0
    assert recovered_fraction == expected_fraction


def test_the_median_resists_a_few_real_variables() -> None:
    """One genuine variable must not stand in for the field's precision."""
    steady = [_star([100.0, 101.0] * 5) for _ in range(9)]
    variable = _star([50.0, 150.0] * 5)

    assert median_light_curve_scatter_mag([*steady, variable]) < 0.1


def test_detrended_fluxes_are_preferred() -> None:
    """Detrending is the last correction, so it is the truest series."""
    star = _star(
        [50.0, 150.0] * 5,
        normalized=[80.0, 120.0] * 5,
        detrended=[100.0, 100.0] * 5,
    )

    assert median_light_curve_scatter_mag([star]) == pytest.approx(0.0)


def test_a_star_with_too_few_points_is_skipped() -> None:
    """Two points cannot describe a scatter."""
    assert median_light_curve_scatter_mag([_star([100.0, 101.0])]) is None


def test_non_positive_fluxes_are_kept() -> None:
    """A faint star's measured value at or below zero stays in its scatter."""
    stars = [_star([100.0, 0.0, -5.0, 100.0, 100.0, 100.0])]

    scatter = median_light_curve_scatter_mag(stars)

    assert scatter is not None
    assert scatter > 0.0


def test_no_stars_yields_no_scatter() -> None:
    """An empty field is not an error."""
    assert median_light_curve_scatter_mag([]) is None


def _identifier_with_separations(separations: list[float]) -> StarIdentifier:
    """Build a StarIdentifier carrying known match separations.

    Returns
    -------
    identifier : `StarIdentifier`
        Instance with `catalog_match_separations_arcsec` populated and
        nothing else initialised.
    """
    identifier = object.__new__(StarIdentifier)
    identifier.catalog_match_separations_arcsec = list(separations)
    return identifier


def test_residual_rms_is_the_quadratic_mean() -> None:
    """RMS, not a plain average: large misses must dominate."""
    identifier = _identifier_with_separations([3.0, 4.0])

    assert identifier.get_catalog_match_separation_rms_arcsec() == pytest.approx(math.sqrt(12.5), rel=1e-3)


def test_a_tight_solution_reports_a_small_residual() -> None:
    """Sub-arcsecond separations mean a good WCS."""
    identifier = _identifier_with_separations([0.2, 0.25, 0.3, 0.18])

    residual = identifier.get_catalog_match_separation_rms_arcsec()

    assert residual is not None
    assert residual < 0.5


def test_no_catalog_matches_yields_no_residual() -> None:
    """A solve with nothing matched cannot report a residual."""
    assert _identifier_with_separations([]).get_catalog_match_separation_rms_arcsec() is None
