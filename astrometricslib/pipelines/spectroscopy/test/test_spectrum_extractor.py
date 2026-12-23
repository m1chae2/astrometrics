"""Purpose: Unit tests for the spectrum extractor in the pipeline.

Description: Verifies the sub-pixel centroid of the zero order, the extraction
for both dispersion directions, and that samples off the image or outside the
camera's range are not used.
"""

from typing import Any

import numpy as np
import pytest

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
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
    def header(self) -> dict[str, Any]:
        """Image headers dict."""
        return self._header


def test_the_zero_order_centroid_is_found_between_pixels() -> None:
    """A star lighter to the right and below is centered between pixels."""
    data = np.ones((100, 100)) * 10.0
    data[50, 50] = 100.0
    data[50, 51] = 150.0  # shifted slightly to the right (x)
    data[51, 50] = 200.0  # shifted slightly down (y)

    anchor_x, anchor_y = SpectrumExtractor(radius=5)._compute_centroid_reference_point(
        data, (50.0, 50.0), "vertical"
    )

    assert 50.0 <= anchor_x <= 51.0
    assert 50.0 <= anchor_y <= 51.0


def test_pipeline_integration_asi533_vertical() -> None:
    """Verify the pipeline extraction with a ZWO ASI533MM Pro camera.

    The camera is configured with a vertical dispersion orientation.
    """
    # Configure mock ZWO ASI533MM Pro
    camera = CameraConfig(
        name="ZWO ASI533MM Pro",
        pixel_size_um=3.76,
        sensor_width_px=3008,
        sensor_height_px=3008,
        grating_distance_mm=11.83,
        sensor_min_wavelength=300.0,
        sensor_max_wavelength=1000.0,
    )

    config = SpectroscopyConfig(
        camera=camera,
        grating_lines_per_mm=200.0,
        grating_distance_mm=11.83,
        dispersion_orientation="vertical",
        dispersion_direction="positive",
        dispersion_start_px=380.0,
        extraction_radius=10,
        max_extraction_length_px=750.0,
    )

    pipeline = SpectroscopyPipeline(config=config)

    # Create mock 2D image data with a star and a vertical spectrum trace
    data = np.ones((1000, 500)) * 10.0
    # Star at (100, 100)
    data[100, 100] = 500.0
    # Vertical spectrum trace from y=480 to y=850 (roughly offset 380 to
    # 750) at x=100
    data[480:850, 95:106] = 100.0

    image = MockAstrometricsImage(data=data)

    # Run _process_single_star
    res = pipeline._process_single_star(image, (100.0, 100.0), auto_detect_angle=False)

    # Assertions
    assert "wavelengths" in res
    assert "intensities" in res
    # 750 - 380 = 370 samples were asked for, but the last ones fall past
    # the camera's 1000 nm limit, so they are dropped, not kept as zeros.
    assert len(res["wavelengths"]) == len(res["intensities"])
    assert max(res["wavelengths"]) <= 1000.0
    assert res["requested_wavelength_range_nm"][1] > 1000.0
    assert res["valid_fraction"] == pytest.approx(len(res["wavelengths"]) / 370)
    assert 0.0 < res["valid_fraction"] < 1.0

    # Wavelengths should start at ~599.6 nm for 380.0 pixel offset
    assert 599.0 <= res["wavelengths"][0] <= 600.0


def test_pipeline_integration_asi533_horizontal() -> None:
    """Verify the pipeline extraction with a ZWO ASI533MM Pro camera.

    The camera is configured with a horizontal dispersion orientation.
    """
    # Configure mock ZWO ASI533MM Pro
    camera = CameraConfig(
        name="ZWO ASI533MM Pro",
        pixel_size_um=3.76,
        sensor_width_px=3008,
        sensor_height_px=3008,
        grating_distance_mm=11.83,
        sensor_min_wavelength=300.0,
        sensor_max_wavelength=1000.0,
    )

    config = SpectroscopyConfig(
        camera=camera,
        grating_lines_per_mm=200.0,
        grating_distance_mm=11.83,
        dispersion_orientation="horizontal",
        dispersion_direction="positive",
        dispersion_start_px=380.0,
        extraction_radius=10,
        max_extraction_length_px=750.0,
    )

    pipeline = SpectroscopyPipeline(config=config)

    # Create mock 2D image data with a star and a horizontal spectrum trace
    data = np.ones((500, 1000)) * 10.0
    # Star at (100, 100)
    data[100, 100] = 500.0
    # Horizontal spectrum trace from x=480 to x=850 (roughly offset 380
    # to 750) at y=100
    data[95:106, 480:850] = 100.0

    image = MockAstrometricsImage(data=data)

    # Run _process_single_star
    res = pipeline._process_single_star(image, (100.0, 100.0), auto_detect_angle=False)

    # Assertions
    assert "wavelengths" in res
    assert "intensities" in res
    # 750 - 380 = 370 samples were asked for, but the last ones fall past
    # the camera's 1000 nm limit, so they are dropped, not kept as zeros.
    assert len(res["wavelengths"]) == len(res["intensities"])
    assert max(res["wavelengths"]) <= 1000.0
    assert res["requested_wavelength_range_nm"][1] > 1000.0
    assert res["valid_fraction"] == pytest.approx(len(res["wavelengths"]) / 370)
    assert 0.0 < res["valid_fraction"] < 1.0

    # Wavelengths should start at ~599.6 nm for 380.0 pixel offset
    assert 599.0 <= res["wavelengths"][0] <= 600.0


def test_the_extractor_marks_samples_off_the_image_as_not_measured() -> None:
    """Verify a line running off the picture gives NaN there, not zero."""
    image = MockAstrometricsImage(data=np.full((100, 100), 50.0))
    extractor = SpectrumExtractor(radius=2)

    profile, _, _ = extractor.extract_line_traced(
        image, (50.0, 80.0), np.array([0.0, 1.0]), 40, centerline_polynomial_degree=2
    )

    assert np.isfinite(profile[:20]).all()  # rows 80-99 are on the image
    assert np.isnan(profile[20:]).all()  # rows 100-119 are off it


def test_keep_usable_samples_drops_off_image_and_out_of_range_samples() -> None:
    """Verify NaN and out-of-range samples are dropped."""
    from astrometricslib.pipelines.spectroscopy.pipeline import keep_usable_samples

    wavelengths = np.array([290.0, 400.0, 500.0, 600.0, 1010.0])
    intensities = np.array([1.0, 2.0, np.nan, 4.0, 5.0])

    usable = keep_usable_samples(wavelengths, intensities, 300.0, 1000.0)

    assert usable.tolist() == [False, True, False, True, False]
