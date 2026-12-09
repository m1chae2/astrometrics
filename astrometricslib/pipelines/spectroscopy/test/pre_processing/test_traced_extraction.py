"""Purpose: Unit tests for rung-3 traced spectral extraction.

Description: Verifies the per-position Gaussian cross-section fit and
trail-centerline polynomial smoothing on a synthetic tilted, width-varying
trace; the per-position fallback to fixed-box extraction on an unfittable
cross-section; that a column the fit rejects on a faint, off-nominal trail is
still read at the smoothed centerline with the median-width box and still
counts as not fitted (width 0); and that calibration is unaffected by the
extraction method, confirming the shape-agnostic calibration claim
empirically rather than just by reading the code.
"""

from typing import Any

import numpy as np
import pytest

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.spectroscopy.pre_processing.spectroscopy_instrument import (
    SpectroscopyInstrument,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_calibrator import SpectrumCalibrator
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig


class MockAstrometricsImage(AstrometricsImage):
    """Mock AstrometricsImage that accepts a direct array input."""

    def __init__(self, data: np.ndarray, header=None) -> None:  # ruff: ignore[missing-type-function-argument]
        """Initialize MockAstrometricsImage with given data and header."""
        self._data = data
        self._header = header or {}
        self._wcs = None

    @property
    def data(self) -> np.ndarray:
        """Image array data."""
        return self._data

    @property
    def header(self):  # ruff: ignore[missing-return-type-undocumented-public-function]
        """Image headers dict."""
        return self._header


def _build_tilted_width_varying_trace(
    width: int = 200, height: int = 100, tilt_slope: float = 0.05, background: float = 500.0
) -> tuple[np.ndarray, dict[str, Any]]:
    """Build a synthetic horizontal trace with a known tilt and width.

    Returns
    -------
    tuple[np.ndarray, dict]
        The trace image data and a mapping of x-position to the true
        Gaussian sigma injected at that column.
    """
    data = np.full((height, width), background)
    true_sigmas = {}
    for x in range(20, width - 20):
        y_center = 50 + tilt_slope * (x - 20)
        sigma = 1.5 + 0.01 * (x - 20)  # widens gradually along the trace
        true_sigmas[x] = sigma
        for dy in range(-15, 16):
            y = round(y_center) + dy
            if 0 <= y < height:
                data[y, x] += 4000 * np.exp(-0.5 * (dy / sigma) ** 2)
    return data, true_sigmas


def test_traced_extraction_centerline_tracks_known_tilt() -> None:
    """Verifies the fitted centerline follows a known linear tilt slope."""
    tilt_slope = 0.05
    data, _ = _build_tilted_width_varying_trace(tilt_slope=tilt_slope)
    image = MockAstrometricsImage(data=data)
    extractor = SpectrumExtractor(radius=15)

    _, centerline, _ = extractor.extract_line_traced(
        image, (20.0, 50.0), np.array([1.0, 0.0]), 160, centerline_polynomial_degree=2
    )

    measured_slope = (centerline[150] - centerline[10]) / 140
    assert abs(measured_slope - tilt_slope) < 0.01


def test_traced_extraction_width_matches_known_sigma() -> None:
    """Verify trail_width_px matches the injected Gaussian sigma."""
    data, true_sigmas = _build_tilted_width_varying_trace()
    image = MockAstrometricsImage(data=data)
    extractor = SpectrumExtractor(radius=15)

    _, _, widths = extractor.extract_line_traced(
        image, (20.0, 50.0), np.array([1.0, 0.0]), 160, centerline_polynomial_degree=2
    )

    for step in (20, 60, 100, 140):
        expected_sigma = true_sigmas[20 + step]
        assert abs(widths[step] - expected_sigma) < 0.3


def test_traced_extraction_falls_back_on_unfittable_cross_section() -> None:
    """Verify a flat, no-signal region falls back to fixed-box extraction."""
    data = np.full((100, 200), 500.0)  # entirely flat -- no trace at all
    image = MockAstrometricsImage(data=data)
    extractor = SpectrumExtractor(radius=10)

    profile, _centerline, widths = extractor.extract_line_traced(
        image, (20.0, 50.0), np.array([1.0, 0.0]), 50, centerline_polynomial_degree=2
    )

    assert len(profile) == 50
    # every step fell back
    assert all(width == pytest.approx(0.0) for width in widths)
    assert all(np.isfinite(profile))


def test_traced_extraction_reads_rejected_columns_on_the_centerline() -> None:
    """Verify rejected columns on a faint, off-line trail use the centerline.

    The trail sits 1.5 px from the nominal line and is faint, so the
    cross-section fit rejects about 40% of its columns. Those columns must be
    read at the smoothed centerline with the median-width box, not in a box
    the full search radius wide on the nominal line. The check is the error of
    the rejected columns against the true flux of a column: with the wide
    box it is about 270 ADU averaged over these seeds, with the fix about
    195 ADU (a 7-pixel box instead of 33 pixels of noise). The limit sits
    between them. A rejected column must still be recorded with width 0.
    """
    amplitude, sigma, offset, noise = 25.0, 1.2, 1.5, 25.0
    true_column_flux = amplitude * sigma * np.sqrt(2.0 * np.pi)
    height, length = 100, 220
    rows = np.arange(height)[:, None]
    errors = []
    for seed in range(6):
        rng = np.random.default_rng(seed)
        centers = 50.0 + offset + 0.004 * (np.arange(260)[None, :] - 20)
        data = 500.0 + amplitude * np.exp(-0.5 * ((rows - centers) / sigma) ** 2)
        data = data + rng.normal(0.0, noise, data.shape)
        extractor = SpectrumExtractor(radius=16)
        profile, _centerline, widths = extractor.extract_line_traced(
            MockAstrometricsImage(data=data), (20.0, 50.0), np.array([1.0, 0.0]), length, 2
        )
        widths = np.asarray(widths)
        rejected = widths <= 0.0
        assert 0.25 < rejected.mean() < 0.6  # most of the point: many rejected, some fitted
        assert np.all(widths[~rejected] > 0.0)
        errors.append(np.sqrt(np.mean((profile[rejected] - true_column_flux) ** 2)))
    assert np.mean(errors) < 235.0


def test_calibration_shape_unaffected_by_extraction_method() -> None:
    """Verify wavelengths/intensities shape matches for fixed vs traced."""
    data, _ = _build_tilted_width_varying_trace(tilt_slope=0.0)
    image = MockAstrometricsImage(data=data)
    extractor = SpectrumExtractor(radius=15)

    config = SpectroscopyConfig(
        camera=CameraConfig(name="TestCam", pixel_size_um=5.0, sensor_width_px=2000, sensor_height_px=2000),
        grating_distance_mm=10.0,
    )
    instrument = SpectroscopyInstrument(config)
    calibrator = SpectrumCalibrator(instrument)

    fixed_profile = extractor.extract_line(image, (20.0, 50.0), np.array([1.0, 0.0]), 160)
    traced_profile, _, _ = extractor.extract_line_traced(
        image, (20.0, 50.0), np.array([1.0, 0.0]), 160, centerline_polynomial_degree=2
    )

    fixed_wavelengths, fixed_intensities = calibrator.calibrate(fixed_profile, 0.0)
    traced_wavelengths, traced_intensities = calibrator.calibrate(traced_profile, 0.0)

    assert fixed_wavelengths.shape == traced_wavelengths.shape
    assert fixed_intensities.shape == traced_intensities.shape
    assert len(traced_wavelengths) == 160
