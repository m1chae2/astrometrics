"""Purpose: Tests for judging whether one sky band holds light that is not sky.

Description: The two sky bands beside a spectrum are compared per sample. When
one is higher by more than the noise allows, light from another source is in
it and only the other band is used. These tests put a bright dot, a tall
wing-heavy streak, in one band of a synthetic line of pixels. The dot's own
scatter is large, which hid it from the old noise rule (a floor taken from the
scatter of both bands pooled). With the camera noise model the dot is caught.
They also check that two clean bands still give their mean, and how often
clean noise is called contaminated.
"""

import numpy as np

from astrometricslib.pipelines.spectroscopy.pre_processing.intensity_variance import PixelNoiseModel
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    SKY_MODE_BOTH_BANDS,
    SKY_MODE_LOWER_BAND_CONTAMINATED,
    SKY_MODE_UPPER_BAND_CONTAMINATED,
    measure_sky,
)

SKY_LEVEL = 150.0
READ_NOISE = 5.0
LINE_LENGTH = 96
CENTER = 48.0
HALF_WIDTH = 6.0


def _noise_model() -> PixelNoiseModel:
    """Build a camera model of gain 1 and five electrons of read noise.

    Returns
    -------
    model : `PixelNoiseModel`
        The camera noise, matching the lines made below.
    """
    return PixelNoiseModel(read_noise_e=READ_NOISE, read_noise_is_assumed=False)


def _sky_line(rng: np.random.Generator) -> np.ndarray:
    """Make one line of pixels with only sky noise.

    Parameters
    ----------
    rng : `numpy.random.Generator`
        The random numbers.

    Returns
    -------
    line : `numpy.ndarray`
        Photon and read noise around the sky level.
    """
    return rng.poisson(SKY_LEVEL, size=LINE_LENGTH).astype(float) + rng.normal(0.0, READ_NOISE, LINE_LENGTH)


def _add_dot_to_upper_band(line: np.ndarray) -> np.ndarray:
    """Add a wing-heavy dot that fills the upper sky band.

    The band starts 12 pixels past the center (box 6 plus gap 6), is 10 pixels
    wide and holds a dot that is a few counts at its edge and thousands at its
    middle, as a bright zero order does.

    Parameters
    ----------
    line : `numpy.ndarray`
        A line of sky pixels.

    Returns
    -------
    spoiled : `numpy.ndarray`
        A copy with the dot added.
    """
    spoiled = line.copy()
    positions = np.arange(LINE_LENGTH)
    spoiled += 3000.0 * np.exp(-0.5 * ((positions - (CENTER + 16.0)) / 1.5) ** 2)
    spoiled += 60.0 * np.exp(-np.abs(positions - (CENTER + 16.0)) / 4.0)
    return spoiled


def test_a_dot_that_fills_a_band_makes_the_band_contaminated() -> None:
    """The band with the dot is dropped, and the sky is the clean band's."""
    rng = np.random.default_rng(11)
    levels = []
    for _ in range(200):
        sky = measure_sky(_add_dot_to_upper_band(_sky_line(rng)), CENTER, HALF_WIDTH, _noise_model())
        if sky.mode == SKY_MODE_UPPER_BAND_CONTAMINATED:
            levels.append(sky.level_per_pixel)
    assert len(levels) >= 195
    # One band of 10 pixels gives a median good to about 5 counts.
    assert abs(float(np.mean(levels)) - SKY_LEVEL) < 2.0
    assert max(levels) < SKY_LEVEL + 20.0


def test_the_dot_in_the_lower_band_is_found_the_same_way() -> None:
    """Mirroring the line puts the dot in the lower band, and it is flagged."""
    rng = np.random.default_rng(12)
    line = _add_dot_to_upper_band(_sky_line(rng))[::-1].copy()
    sky = measure_sky(line, CENTER - 1.0, HALF_WIDTH, _noise_model())
    assert sky.mode == SKY_MODE_LOWER_BAND_CONTAMINATED


def test_two_clean_bands_still_give_their_mean_and_rarely_a_false_alarm() -> None:
    """Clean noise is called contaminated in only a few percent of lines."""
    rng = np.random.default_rng(13)
    modes = [measure_sky(_sky_line(rng), CENTER, HALF_WIDTH, _noise_model()).mode for _ in range(2000)]
    assert modes.count(SKY_MODE_BOTH_BANDS) / len(modes) > 0.95
    both = [measure_sky(_sky_line(rng), CENTER, HALF_WIDTH, _noise_model()) for _ in range(200)]
    levels = [sky.level_per_pixel for sky in both if sky.mode == SKY_MODE_BOTH_BANDS]
    assert abs(float(np.mean(levels)) - SKY_LEVEL) < 1.0


def test_without_a_noise_model_the_pooled_scatter_still_sets_the_floor() -> None:
    """With no camera model, the old pooled floor is used and nothing fails."""
    rng = np.random.default_rng(14)
    sky = measure_sky(_sky_line(rng), CENTER, HALF_WIDTH)
    assert sky.mode in (
        SKY_MODE_BOTH_BANDS,
        SKY_MODE_UPPER_BAND_CONTAMINATED,
        SKY_MODE_LOWER_BAND_CONTAMINATED,
    )
    assert abs(sky.level_per_pixel - SKY_LEVEL) < 15.0
