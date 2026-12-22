"""Purpose: Tests that error bars hold the noise the camera model misses.

Description: The images here are made up, so their noise is known. The camera
model says one thing (a stack of frames that all count the same, each pixel on
its own) and the image does another (frames with unequal weights, blended by
the alignment). The error bars of single samples and of averages must match the
scatter that is really there.
"""

import numpy as np
import pytest
from scipy.ndimage import convolve1d

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.pipelines.spectroscopy.pre_processing.empty_sky_noise import add_empty_sky_noise
from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import (
    PixelNoiseModel,
    noise_covariance,
    resolution_element_signal_to_noise,
    variance_based_signal_to_noise,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import SpectrumExtractor
from astrometricslib.pipelines.spectroscopy.processing.equivalent_width import measure_equivalent_width
from astrometricslib.pipelines.spectroscopy.test.straight_box import read_straight_box

READ_NOISE = 10.0
SKY = 50.0
MODEL = PixelNoiseModel(
    gain_e_per_adu=1.0, read_noise_e=READ_NOISE, gain_is_assumed=False, read_noise_is_assumed=False
)
# The noise of one pixel as the camera model has it.
PIXEL_NOISE = np.sqrt(SKY + READ_NOISE**2)
TRAIL_COLUMNS = np.arange(60, 760, 50)
TRAIL_LENGTH = 600
TRAIL_LIGHT = 60.0


class _ArrayImage(AstrometricsImage):
    """An `AstrometricsImage` that wraps a NumPy array."""

    def __init__(self, data: np.ndarray) -> None:
        """Wrap `data` so the extractor can read it like a real image."""
        self._data = data

    @property
    def data(self) -> np.ndarray:
        """Give the wrapped array."""
        return self._data


def _sky(noise_factor: float, blend: float, seed: int = 3) -> np.ndarray:
    """Make an empty sky.

    Parameters
    ----------
    noise_factor : `float`
        The true noise over the camera model's.
    blend : `float`
        The share of each pixel's light spread to its two neighbors, in both
        directions, as aligning the frames does. The noise of a wide sum of
        pixels does not change.
    seed : `int`, optional
        The seed of the noise.

    Returns
    -------
    image : `numpy.ndarray`
        The made-up sky.
    """
    noise = np.random.default_rng(seed).normal(0.0, noise_factor * PIXEL_NOISE, (800, 800))
    kernel = [blend / 2.0, 1.0 - blend, blend / 2.0]
    return SKY + convolve1d(convolve1d(noise, kernel, axis=0), kernel, axis=1)


def _read_trails(image: np.ndarray, model: PixelNoiseModel) -> tuple[np.ndarray, np.ndarray]:
    """Read tilted faint trails of known light laid on an image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The empty sky.
    model : `PixelNoiseModel`
        The noise model of the extractor.

    Returns
    -------
    flux, errors : `numpy.ndarray`
        One row for each trail.
    """
    fluxes, errors = [], []
    direction = np.array([0.0, 0.997])
    for number, column in enumerate(TRAIL_COLUMNS):
        with_trail = image.copy()
        with_trail[:, column - 1 : column + 2] += TRAIL_LIGHT / 3.0
        extractor = SpectrumExtractor(radius=3, noise_model=model)
        start = (float(column), 100.0 + 0.05 * number)
        fluxes.append(read_straight_box(extractor, _ArrayImage(with_trail), start, direction, TRAIL_LENGTH))
        errors.append(np.sqrt(extractor.last_diagnostics.sample_variance))
    return np.array(fluxes), np.array(errors)


@pytest.mark.parametrize(("noise_factor", "blend"), [(1.0, 0.0), (1.8, 0.0), (2.5, 0.4)])
def test_error_bars_match_the_real_scatter_for_samples_and_averages(
    noise_factor: float, blend: float
) -> None:
    """The error of a sample, and of a mean of 3 or 8, is within 15%."""
    sky = _sky(noise_factor, blend)
    model = add_empty_sky_noise(MODEL, sky, is_horizontal=False)
    flux, errors = _read_trails(sky, model)

    residual = flux - TRAIL_LIGHT
    assert np.std(residual) / np.sqrt(np.mean(errors**2)) == pytest.approx(1.0, abs=0.15)
    for count in (3, 8):
        chunks = residual[:, : TRAIL_LENGTH // count * count].reshape(-1, count).mean(axis=1)
        covariance = noise_covariance(
            np.full(count, np.sqrt(np.mean(errors**2))), np.arange(count), model.sample_correlation
        )
        assert np.std(chunks) / np.sqrt(covariance.mean()) == pytest.approx(1.0, abs=0.15)


def test_the_camera_model_alone_is_too_small_on_a_noisy_blended_stack() -> None:
    """Without the measurement the error of a mean of 8 is far too small."""
    flux, errors = _read_trails(_sky(2.5, 0.4), MODEL)

    means = (flux - TRAIL_LIGHT)[:, :600].reshape(-1, 8).mean(axis=1)

    assert np.std(means) / np.sqrt(np.mean(errors**2) / 8.0) > 1.8


def test_the_brightness_does_not_depend_on_the_measured_noise() -> None:
    """The excess changes the error bars and not one bit of the light."""
    sky = _sky(2.5, 0.4)
    model = add_empty_sky_noise(MODEL, sky, is_horizontal=False)
    assert model.excess_variance > 0

    plain_flux, plain_errors = _read_trails(sky, MODEL)
    flux, errors = _read_trails(sky, model)

    assert flux.tobytes() == plain_flux.tobytes()
    assert np.median(errors) > 1.3 * np.median(plain_errors)


def test_a_quiet_image_gets_no_excess_below_zero() -> None:
    """Noise below the camera model leaves the model's own error bars."""
    model = add_empty_sky_noise(MODEL, _sky(0.7, 0.0), is_horizontal=False)

    assert model.excess_variance == pytest.approx(0.0, abs=1e-12)


def test_a_turned_image_gives_the_same_noise() -> None:
    """Spectra along rows or along columns are measured the same way."""
    sky = _sky(1.5, 0.5)
    # A map of the frames thrown away, different in every pixel.
    scale = np.random.default_rng(5).uniform(1.0, 1.4, sky.shape)
    vertical = add_empty_sky_noise(
        PixelNoiseModel(read_noise_e=READ_NOISE, variance_scale=scale), sky, is_horizontal=False
    )
    horizontal = add_empty_sky_noise(
        PixelNoiseModel(read_noise_e=READ_NOISE, variance_scale=scale.T), sky.T, is_horizontal=True
    )

    assert horizontal.excess_variance == pytest.approx(vertical.excess_variance)
    assert horizontal.row_correlation == pytest.approx(vertical.row_correlation)
    assert horizontal.variance_scale is not None and horizontal.variance_scale.shape == sky.T.shape


def test_bright_trails_do_not_count_as_sky_noise() -> None:
    """The strips keep clear of the light of stars."""
    sky = _sky(1.5, 0.0)
    crowded = sky.copy()
    crowded[:, ::120] += 5000.0

    plain = add_empty_sky_noise(MODEL, sky, is_horizontal=False)
    with_stars = add_empty_sky_noise(MODEL, crowded, is_horizontal=False)

    assert with_stars.excess_variance == pytest.approx(plain.excess_variance, rel=0.2)


def test_an_image_too_small_to_measure_keeps_the_camera_model() -> None:
    """Without empty strips nothing is added and nothing is claimed."""
    model = add_empty_sky_noise(MODEL, _sky(2.5, 0.4)[:150, :150], is_horizontal=False)

    assert model is MODEL
    assert model.sample_correlation == ()


def test_the_signal_to_noise_of_an_element_counts_the_shared_noise() -> None:
    """A mean of `n` samples uses the variance of the full covariance."""
    wavelength = np.arange(4000.0, 8000.0, 10.0)
    values, errors = np.full(wavelength.shape, 100.0), np.full(wavelength.shape, 10.0)
    correlation = (0.6, 0.2)
    # Three samples: 3 + 2 * (2 * 0.6 + 1 * 0.2) = 5.8 variances.
    expected = 300.0 / (10.0 * np.sqrt(5.8))

    sliding = resolution_element_signal_to_noise(
        wavelength, values, errors, 28.0, sample_correlation=correlation
    )
    binned = variance_based_signal_to_noise(wavelength, values, errors, 30.0, correlation)

    assert sliding[200] == pytest.approx(expected)
    assert binned == pytest.approx(expected)


def test_the_equivalent_width_error_matches_repeated_noise() -> None:
    """The error of a line's strength is right for noise that is shared."""
    wavelength = np.arange(6000.0, 7100.0, 11.0)
    kernel = np.array([0.25, 0.5, 0.25])
    correlation = (4.0 / 6.0, 1.0 / 6.0)
    rng = np.random.default_rng(8)
    errors = np.full(wavelength.shape, 2.0)
    widths, reported = [], []
    for _ in range(400):
        noise = np.convolve(rng.normal(size=wavelength.size + 2), kernel, mode="valid")
        spectrum = 100.0 + 2.0 * noise / np.sqrt(np.sum(kernel**2))
        result = measure_equivalent_width(
            wavelength, spectrum, errors, 6563.0, 45.0, 60.0, 200.0, 2, correlation
        )
        assert result is not None
        widths.append(result.equivalent_width_angstrom)
        reported.append(result.equivalent_width_error_angstrom)

    assert np.std(widths) / np.median(reported) == pytest.approx(1.0, abs=0.12)
