"""Purpose: Unit tests for the speed-ups of the spectroscopy star loop (#234).

Applies to the spectral extraction pipeline.

Description: Each speed-up must leave every result as it was. These tests
check that the readings made by a pool of worker processes equal the readings
made in one process, in the same order; that the image-wide saturation levels
are found once and give the old answer; that a sky level found for one box is
reused only for a box that would give the same sky; and that reading the tuned
values once for the feature controls changes no number.
"""

import numpy as np
import pytest

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.shared.quality import saturation
from astrometricslib.pipelines.spectroscopy import pipeline as pipeline_module
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing import spectrum_extractor
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector as detector
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig


class _ArrayImage(AstrometricsImage):
    """An image that holds a given array, with no file behind it."""

    def __init__(self, data: np.ndarray, header: dict | None = None) -> None:
        """Keep the array as the image's pixels.

        Parameters
        ----------
        data : `numpy.ndarray`
            The pixels.
        header : `dict`, optional
            The header cards. Left out, the header is empty.
        """
        self._data = data
        self._header = header or {}
        self._wcs = None
        self.path = "synthetic.fits"

    @property
    def data(self) -> np.ndarray:
        """`numpy.ndarray`: The pixels."""
        return self._data

    @property
    def header(self) -> dict:
        """`dict`: The header cards."""
        return self._header


def _build_pipeline() -> SpectroscopyPipeline:
    """Build a pipeline for a synthetic camera.

    Returns
    -------
    pipeline : `SpectroscopyPipeline`
        A pipeline with a short, vertical-dispersion test setup.
    """
    config = SpectroscopyConfig(
        camera=CameraConfig(name="TestCam", pixel_size_um=5.0, sensor_width_px=600, sensor_height_px=600),
        grating_distance_mm=10.0,
        dispersion_start_px=20.0,
        extraction_radius=4,
        max_extraction_length_px=220.0,
    )
    return SpectroscopyPipeline(config=config)


def _image_with_trails(
    pipeline: SpectroscopyPipeline, star_positions: list[tuple[float, float]]
) -> np.ndarray:
    """Draw noise and one bright trail along the dispersion line of each star.

    Parameters
    ----------
    pipeline : `SpectroscopyPipeline`
        The pipeline, which knows the dispersion direction and length.
    star_positions : `list` [`tuple` [`float`, `float`]]
        The zero order of each star.

    Returns
    -------
    data : `numpy.ndarray`
        The image.
    """
    data = np.random.default_rng(7).normal(500.0, 5.0, (600, 600))
    vector = pipeline.instrument.get_dispersion_vector()
    perpendicular = np.array([-vector[1], vector[0]])
    rows, columns = np.mgrid[0:600, 0:600]
    for x_star, y_star in star_positions:
        for step in range(
            int(pipeline.instrument.zero_order_offset_px), int(pipeline.instrument.expected_length_px)
        ):
            x_center = x_star + step * vector[0]
            y_center = y_star + step * vector[1]
            across = (columns - x_center) * perpendicular[0] + (rows - y_center) * perpendicular[1]
            along = (columns - x_center) * vector[0] + (rows - y_center) * vector[1]
            data += 400.0 * np.exp(-0.5 * (across / 1.5) ** 2) * (np.abs(along) < 0.5)
    return data


@pytest.mark.spawns_processes
def test_a_pool_reads_the_same_spectra_as_one_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a pool gives the one-process readings, in the same order."""
    pipeline = _build_pipeline()
    positions = [(100.0, 60.0), (230.0, 80.0), (350.0, 70.0), (470.0, 90.0)]
    image = _ArrayImage(_image_with_trails(pipeline, positions))

    monkeypatch.setattr(pipeline, "_extraction_worker_count", lambda _star_count, _auto_detect: 1)
    serial = pipeline.process_image(image, target_stars=list(positions), auto_detect_angle=False)
    monkeypatch.setattr(pipeline, "_extraction_worker_count", lambda _star_count, _auto_detect: 2)
    pooled = pipeline.process_image(image, target_stars=list(positions), auto_detect_angle=False)

    assert len(serial) == len(pooled) == len(positions)
    for serial_result, pooled_result in zip(serial, pooled, strict=True):
        assert serial_result.keys() == pooled_result.keys()
        for key, value in serial_result.items():
            if key == "star_source":
                assert value == pooled_result[key]
            else:
                assert pooled_result[key] == value, key


def test_a_run_that_measures_the_tilt_per_star_stays_in_one_process() -> None:
    """Verify the pool is not used when each star sets the shared tilt."""
    pipeline = _build_pipeline()

    assert pipeline._extraction_worker_count(10, auto_detect_angle=True) == 1
    assert pipeline._extraction_worker_count(1, auto_detect_angle=False) == 1


def test_the_saturation_levels_are_found_once_per_image(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify many stars of one stack cost one plateau ceiling search."""
    data = np.random.default_rng(3).uniform(0.01, 0.03, (600, 600))
    data[300:310, 300:310] = 0.8
    data[200:210, 200:210] = 0.8
    image = _ArrayImage(data, {"BITPIX": -32})
    pipeline = _build_pipeline()
    calls = []
    original = saturation.find_saturation_plateau_ceiling

    def counting_search(stack: np.ndarray) -> float | None:
        """Count the searches and run the real one.

        Parameters
        ----------
        stack : `numpy.ndarray`
            The stack to search.

        Returns
        -------
        ceiling : `float` or `None`
            What the real search gives.
        """
        calls.append(1)
        return original(stack)

    monkeypatch.setattr(pipeline_module, "find_saturation_plateau_ceiling", counting_search)

    fractions = [
        pipeline._measure_zero_order_saturation(image, (x, y)) for x, y in [(305, 305), (205, 205)] * 3
    ]

    assert len(calls) == 1
    assert all(
        fraction
        == saturation.compute_stack_saturated_pixel_fraction(data, data[y - 4 : y + 5, x - 4 : x + 5])
        for fraction, (x, y) in zip(fractions, [(305, 305), (205, 205)] * 3, strict=True)
    )


def test_a_given_ceiling_gives_the_fraction_the_search_would() -> None:
    """Verify a ceiling passed in gives the fraction the search would."""
    data = np.random.default_rng(4).uniform(0.01, 0.03, (300, 300))
    data[100:110, 100:110] = 0.8
    region = data[95:115, 95:115]

    ceiling = saturation.find_saturation_plateau_ceiling(data)

    assert ceiling is not None
    assert saturation.compute_stack_saturated_pixel_fraction(
        data, region, ceiling
    ) == saturation.compute_stack_saturated_pixel_fraction(data, region)


def test_the_sky_of_a_line_is_measured_once_for_the_same_bands(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify one sky measurement serves lines with the same bands."""
    data = np.random.default_rng(5).normal(100.0, 3.0, (200, 200))
    extractor = SpectrumExtractor(radius=4)
    calls = []
    original = spectrum_extractor.measure_sky

    def counting_sky(*args: object) -> object:
        """Count the measurements and run the real one.

        Parameters
        ----------
        *args : `object`
            The arguments of `measure_sky`.

        Returns
        -------
        sky : `object`
            What the real `measure_sky` gives.
        """
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(spectrum_extractor, "measure_sky", counting_sky)

    line = data[:, 50]
    first = extractor._sky_beside_box(data, 50, line, 100.0, 4.2, True)
    again = extractor._sky_beside_box(data, 50, line, 100.3, 4.9, True)
    other_box = extractor._sky_beside_box(data, 50, line, 101.0, 4.2, True)
    other_line = extractor._sky_beside_box(data, 51, data[:, 51], 100.0, 4.2, True)

    assert again is first
    assert len(calls) == 3
    assert first == original(line, 100.0, 4.2)
    assert other_box == original(line, 101.0, 4.2)
    assert other_line == original(data[:, 51], 100.0, 4.2)


def test_the_feature_controls_do_not_change_when_the_settings_are_read_once() -> None:
    """Verify reading the settings once changes no dip measurement."""
    rng = np.random.default_rng(1)
    wavelength = np.arange(3800.0, 9000.0, 3.0)
    intensity = 1000.0 + rng.normal(0.0, 20.0, wavelength.size)
    settings = detector._dip_settings()

    for center in (4500.0, 6000.0, 7100.0):
        assert detector._measure_dip(wavelength, intensity, center, 20.0, 15.0) == detector._measure_dip(
            wavelength, intensity, center, 20.0, 15.0, settings
        )
    dips, bumps = detector._control_significances(wavelength, intensity, 20.0, 15.0)
    assert len(dips) == len(bumps) > 0
