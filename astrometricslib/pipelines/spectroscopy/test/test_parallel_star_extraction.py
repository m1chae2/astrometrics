"""Purpose: Unit tests for the speed-ups of the spectroscopy star loop (#234).

Applies to the spectral extraction pipeline.

Description: Each speed-up must leave every result as it was. These tests
check that the readings made by a pool of worker processes equal the readings
made in one process, in the same order; that the spectra the pool's workers
correct and analyze equal the ones made in one process; that the image-wide
saturation levels
are found once and give the old answer; that a sky level found for one box is
reused only for a box that would give the same sky; that reading the tuned
values once for the feature controls changes no number; and that the faster
blur of the reference spectra, the deepest-dip check of all references at
once, the running median of the aperture widths and the tuned values held
for one star give the numbers they gave before.
"""

import warnings
from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.shared.quality import saturation
from astrometricslib.pipelines.spectroscopy import pipeline as pipeline_module
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline, SpectrumSource
from astrometricslib.pipelines.spectroscopy.pre_processing import held_parameter_values, spectrum_extractor
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    ResolutionProfile,
    blur_to_resolution_profile,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.pipelines.spectroscopy.processing import spectral_classifier
from astrometricslib.pipelines.spectroscopy.processing import spectral_feature_detector as detector
from astrometricslib.pipelines.spectroscopy.processing.spectral_classifier import (
    GIANT_REFERENCE_SPECTRAL_TYPES,
    REFERENCE_SPECTRAL_TYPES,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import NAMED_FEATURES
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
                # A sample under another star's dot is NaN, and NaN is not
                # equal to itself, so the values are compared as arrays.
                np.testing.assert_equal(pooled_result[key], value, err_msg=key)


def _placements(positions: list[tuple[float, float]]) -> list[SpectralPlacement]:
    """Make one placed dot per star position.

    Parameters
    ----------
    positions : `list` [`tuple` [`float`, `float`]]
        The zero order of each star.

    Returns
    -------
    placements : `list` [`SpectralPlacement`]
        New dots, named ``STAR_0``, ``STAR_1`` and so on.
    """
    return [
        SpectralPlacement(star_id=f"STAR_{index}", x=x, y=y, position_source="placed")
        for index, (x, y) in enumerate(positions)
    ]


@pytest.mark.spawns_processes
def test_a_pool_analyzes_the_spectra_as_one_process_does(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the records the workers make equal the one-process ones."""
    positions = [(100.0, 60.0), (230.0, 80.0), (350.0, 70.0), (470.0, 90.0)]
    image = _ArrayImage(_image_with_trails(_build_pipeline(), positions))
    runs = {}
    for worker_count in (1, 2):
        pipeline = _build_pipeline()
        pipeline.spectrum_source = SpectrumSource("target", "setup", "", "job")
        monkeypatch.setattr(
            pipeline, "_extraction_worker_count", lambda _stars, _angle, count=worker_count: count
        )
        results = pipeline.process_image(image, target_stars=_placements(positions), auto_detect_angle=False)
        runs[worker_count] = (results, pipeline.last_run_records, pipeline.last_run_below_feature_limit_count)

    (serial, serial_records, serial_dropped), (pooled, pooled_records, pooled_dropped) = runs[1], runs[2]
    assert serial_dropped == pooled_dropped
    assert len(serial) == len(pooled) > 0
    for serial_result, pooled_result in zip(serial, pooled, strict=True):
        assert serial_result.keys() == pooled_result.keys()
        assert serial_result["spectrum"].model_dump() == pooled_result["spectrum"].model_dump()
    assert [repr(record) for record in serial_records] == [repr(record) for record in pooled_records]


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


def _profile(seed: int) -> ResolutionProfile:
    """Make a random resolution profile across the spectrum.

    Parameters
    ----------
    seed : `int`
        The random seed.

    Returns
    -------
    profile : `ResolutionProfile`
        Five widths between 30 and 160 Angstroms.
    """
    rng = np.random.default_rng(seed)
    return ResolutionProfile(np.sort(rng.uniform(3600.0, 9000.0, 5)), rng.uniform(30.0, 160.0, 5))


def test_blurring_rows_together_gives_each_row_as_blurred_alone() -> None:
    """Verify the batch blur is bit for bit each spectrum's blur alone."""
    wavelength = np.arange(3000.0, 10000.01, 5.0)
    rows = np.random.default_rng(2).random((6, wavelength.size))
    for profile in (_profile(3), ResolutionProfile(np.array([4000.0, 8000.0]), np.array([55.0, 55.0]))):
        together = blur_to_resolution_profile(wavelength, rows, profile)
        for row, blurred in zip(rows, together, strict=True):
            assert np.array_equal(blurred, blur_to_resolution_profile(wavelength, row, profile))


def test_the_references_blurred_to_a_profile_are_kept_and_unchanged() -> None:
    """Verify the kept blurred references equal a fresh blur of each one."""
    profile = _profile(4)
    first = spectral_classifier._get_profile_blurred_templates(profile)
    same_numbers = ResolutionProfile(
        profile.wavelength_angstrom.copy(), profile.resolution_element_angstrom.copy()
    )

    assert spectral_classifier._get_profile_blurred_templates(same_numbers) is first
    for spectral_type, (wavelength, flux) in spectral_classifier._get_reference_templates().items():
        assert np.array_equal(first[spectral_type][1], blur_to_resolution_profile(wavelength, flux, profile))
        assert np.array_equal(
            spectral_classifier.blurred_reference_spectrum(spectral_type, 70.0, profile)[1],
            first[spectral_type][1],
        )


@pytest.mark.parametrize("profile_seed", [None, 5, 6])
def test_the_deepest_template_dips_equal_the_dips_measured_one_template_at_a_time(
    profile_seed: int | None,
) -> None:
    """Verify measuring all references at once gives the one-by-one depths."""
    profile = None if profile_seed is None else _profile(profile_seed)
    resolution, tolerance = 61.3, 27.0
    settings = detector._dip_settings()
    expected: dict[str, float] = {}
    for spectral_type in (*REFERENCE_SPECTRAL_TYPES, *GIANT_REFERENCE_SPECTRAL_TYPES):
        wavelength, smoothed = spectral_classifier.blurred_reference_spectrum(
            spectral_type, resolution, profile
        )
        for feature in NAMED_FEATURES:
            candidates = detector._candidate_dips(
                wavelength,
                smoothed,
                float(feature["wavelength_angstrom"]),
                float(feature["window_angstrom"]),
                resolution,
                tolerance,
                settings,
            )
            measurable = [candidate.depth for candidate in candidates if candidate.continuum_measurable]
            if measurable:
                name = str(feature["name"])
                expected[name] = max(expected.get(name, 0.0), max(measurable))
    detector._deepest_template_depth_cache.clear()

    assert list(detector.deepest_template_depths(resolution, profile, tolerance).items()) == list(
        expected.items()
    )


def test_the_aperture_widths_are_smoothed_as_one_window_at_a_time() -> None:
    """Verify the all-at-once running median is one `nanmedian` per window."""
    rng = np.random.default_rng(8)
    widths = rng.uniform(1.0, 3.0, 900)
    widths[rng.random(900) < 0.3] = 0.0  # failed fits
    widths[200:300] = np.nan  # a long gap, longer than the window
    widths[5] = np.inf
    half_window = spectrum_extractor.APERTURE_SIGMA_SMOOTHING_STEPS.default // 2
    values = np.where(widths > 0, widths, np.nan)
    expected = np.full(values.size, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        for index in range(values.size):
            window = values[max(0, index - half_window) : index + half_window + 1]
            if np.isfinite(window).any():
                expected[index] = np.nanmedian(window)

    assert np.array_equal(spectrum_extractor.smooth_aperture_sigmas(widths), expected, equal_nan=True)
    assert spectrum_extractor.smooth_aperture_sigmas([]).size == 0


def test_a_held_value_is_read_once_inside_the_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a tuned value is read once in a block, each time outside it."""
    reads = []

    def counting_resolve(parameter: object) -> SimpleNamespace:
        """Count the reads and give a value.

        Parameters
        ----------
        parameter : `object`
            The parameter read.

        Returns
        -------
        resolved : `SimpleNamespace`
            A stand-in with ``value`` set to the read count.
        """
        reads.append(parameter)
        return SimpleNamespace(value=len(reads))

    monkeypatch.setattr(held_parameter_values, "resolve", counting_resolve)
    parameter = spectrum_extractor.APERTURE_SIGMA_SMOOTHING_STEPS

    with held_parameter_values.hold_parameter_values():
        assert [held_parameter_values.held_value(parameter) for _ in range(3)] == [1, 1, 1]
    assert held_parameter_values.held_value(parameter) == 2
    assert held_parameter_values.held_value(parameter) == 3
