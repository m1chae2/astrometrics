"""Unit tests for airmass detrending, BLS transit search, and periodograms."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.models.stellar_source import PhotometryResult, StellarObject
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import compute_frame_airmass
from astrometricslib.pipelines.photometry.processing.variability_analyzer import VariabilityAnalyzer


def test_compute_frame_airmass_direct_header() -> None:
    """Verify compute_frame_airmass extracts AIRMASS from FITS header."""
    header = fits.Header()
    header["AIRMASS"] = 1.35
    assert abs(compute_frame_airmass(header) - 1.35) < 1e-4


def test_compute_frame_airmass_from_altitude() -> None:
    """Verify compute_frame_airmass calculates airmass from altitude."""
    header = fits.Header()
    header["ALTITUDE"] = 60.0  # Zenith angle = 30 deg -> sec(30 deg) = 1.1547
    airmass = compute_frame_airmass(header)
    assert abs(airmass - 1.1547) < 0.01


def test_detrend_light_curves_airmass_does_not_fit_the_stars_own_flux() -> None:
    """Verify detrending does not remove a trend in a star's own flux.

    A star's flux that falls with airmass is left as it is. The ensemble
    division, not a fit to this star, removes what the whole field shares.
    A transit or half a pulsation cycle would be kept the same way.
    """
    analyzer = VariabilityAnalyzer()
    star = StellarObject(id="star_1")
    star.photometry = PhotometryResult()

    airmasses = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0]
    # Synthetic light curve with extinction slope
    fluxes_norm = [1.0 - 0.05 * (x - 1.0) for x in airmasses]

    star.photometry.fluxes_normalized = fluxes_norm
    star.photometry.airmasses = airmasses
    analyzer.stellar_objects = [star]

    analyzer.detrend_light_curves_airmass()

    assert star.photometry.fluxes_detrended == fluxes_norm


def test_bls_transit_search_synthetic_transit() -> None:
    """Verify BLS transit search identifies a periodic transit dip."""
    analyzer = VariabilityAnalyzer()
    star = StellarObject(id="exo_target")

    t0 = datetime(2026, 1, 1, 0, 0, 0)
    timestamps = [t0 + timedelta(minutes=15 * i) for i in range(20)]
    fluxes = [1.0] * 20
    # Insert 1.5% transit dip at frames 8, 9, 10
    fluxes[8] = 0.985
    fluxes[9] = 0.985
    fluxes[10] = 0.985

    star.photometry = PhotometryResult(
        timestamps=timestamps,
        fluxes=fluxes,
        fluxes_normalized=fluxes,
        fluxes_detrended=fluxes,
    )

    candidate = analyzer.run_bls_transit_search(star)
    assert candidate is not None
    assert candidate.transit_depth_mag > 0.0
    assert candidate.transit_snr > 0.0
    assert 0.0 < candidate.transit_confidence <= 1.0


def test_lomb_scargle_periodogram_periodic_signal() -> None:
    """Verify Lomb-Scargle periodogram recovers periodic variable signals."""
    analyzer = VariabilityAnalyzer()
    star = StellarObject(id="variable_target")

    t0 = datetime(2026, 1, 1, 0, 0, 0)
    timestamps = [t0 + timedelta(hours=i) for i in range(24)]
    # Sinusoidal variability with 6-hour period
    t_days = np.array([i / 24.0 for i in range(24)])
    fluxes = (1.0 + 0.1 * np.sin(2 * np.pi * t_days / 0.25)).tolist()

    star.photometry = PhotometryResult(
        timestamps=timestamps,
        fluxes=fluxes,
        fluxes_normalized=fluxes,
        fluxes_detrended=fluxes,
    )

    periodogram = analyzer.run_lomb_scargle_periodogram(star)
    assert periodogram is not None
    assert periodogram.best_period_days > 0.0
    assert periodogram.power > 0.0


def test_compute_frame_airmass_is_none_when_the_header_gives_nothing() -> None:
    """A frame with no airmass information gets `None`, not 1.0."""
    assert compute_frame_airmass(fits.Header()) is None


def test_ensemble_airmass_correction_skips_points_with_no_airmass() -> None:
    """A point with no airmass (NaN) is left uncorrected, not set to 1."""
    analyzer = VariabilityAnalyzer()
    count = 12
    airmasses = [1.0 + 0.1 * index for index in range(count)]
    airmasses[3] = float("nan")
    stars = []
    for index in range(5):
        star = StellarObject(id=f"star_{index}")
        star.photometry = PhotometryResult()
        star.photometry.fluxes_normalized = [1.0 - 0.02 * (a - 1.0) if a == a else 1.0 for a in airmasses]
        star.photometry.airmasses = list(airmasses)
        stars.append(star)
    analyzer.stellar_objects = stars
    analyzer.comparison_set = SimpleNamespace(star_ids=[star.id for star in stars])  # type: ignore[assignment]
    analyzer.ensemble_airmass_correction = True

    analyzer.detrend_light_curves_airmass()

    detrended = stars[0].photometry.fluxes_detrended
    assert len(detrended) == count
    assert detrended[3] == pytest.approx(1.0)
    assert all(value == value for value in detrended)
