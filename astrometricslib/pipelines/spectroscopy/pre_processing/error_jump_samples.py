"""Finds the samples of a spectrum whose error bar jumps above its neighbors.

Each sample of a spectrum comes with an error bar: the noise of the box light
plus the noise of the sky level taken off it (see `intensity_variance`). Along
a clean trail the error bar changes slowly, because the light and the sky
change slowly. When something spoils the sky reading at a few samples, such as
another star's dot in a sky strip, the error bar there leaps. Real case (the
Alcor spectral stack, Gaia DR3 1563566664968677120): at one sample the error
was 20 times the error of the samples around it, and the brightness there
swung far below zero.

A bar is judged against the median error of the samples around it, over a few
resolution elements (a resolution element is the smallest stretch of the
spectrum that holds separate information). A sample is a jump when its error
is more than `ERROR_JUMP_FACTOR` times that median.

A bright star's real features raise the error too, because noise grows with
the light: the photon noise of a signal grows as its square root. A strong
emission line, ten times the light around it, has about three times the error.
So the error ratio is first divided by the square root of the light ratio
(only when the sample is brighter than its neighbors; a dip never lowers the
limit). A real feature then stays near 1, and a spoiled sample, whose light is
not higher, keeps its full ratio.

This module changes no pixel and no brightness. The caller blanks the samples
(see `SpectroscopyPipeline._mask_error_jumps`).
"""

import math
import warnings

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value

# A sample is a jump when its error is more than this many times the median
# error of the samples around it, after the light scaling in the module
# docstring. Measured 2026-12-19 on the spectra of Mirfak, Alhena, Albireo A,
# Vega, Sirius, Arcturus, Deneb and Alcor read after the other fixes: the
# largest ratio of any sample to its neighbors' median was 1.1 to 1.7, and no
# sample reached 2. The sample spoiled by a dot in a sky strip (Alcor, before
# the other fixes) was 20.6 times, and a second one 3.5 times. 4 sits at more
# than twice the largest clean ratio and well below the spoiled one. Eight
# stars is a small sample, and none had a strong emission line, so partly
# measured.
ERROR_JUMP_FACTOR = TunedParameter(
    name="spectroscopy.error_jump_factor",
    default=4.0,
    unit="× local median error",
    description="A sample whose error is more than this many times its neighbors' median error is blanked.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D45",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Mirfak", "Alhena", "Albireo", "Vega", "Sirius", "Arcturus", "Deneb", "Alcor"),
)

# How many resolution elements the median of the neighbors' errors covers.
# Five elements hold enough samples (11 on the Alcor stack) that a short
# spoiled stretch cannot move the median, and still follow how the error
# really changes along the spectrum, which it does over many elements.
ERROR_JUMP_WINDOW_ELEMENTS = TunedParameter(
    name="spectroscopy.error_jump_window_elements",
    default=5,
    unit="resolution elements",
    description="How many resolution elements the median of the neighbors' errors covers.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D45",
)

# The fewest samples in the window (odd). With fewer, a median is not steady.
_MINIMUM_WINDOW_SAMPLES = 5


def _running_median(values: np.ndarray, window_samples: int) -> np.ndarray:
    """Take the median of the finite values around each sample.

    Parameters
    ----------
    values : `numpy.ndarray`
        One value per sample, NaN where there is none.
    window_samples : `int`
        The window length, in samples (odd).

    Returns
    -------
    medians : `numpy.ndarray`
        The median of the window centered on each sample, NaN where the
        window holds no finite value.
    """
    half = window_samples // 2
    padded = np.pad(values, half, constant_values=np.nan)
    with warnings.catch_warnings():
        # A window with no finite value gives NaN, which the caller skips.
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(sliding_window_view(padded, window_samples), axis=1)


def window_length_samples(sample_spacing_angstrom: float, resolution_element_angstrom: float) -> int:
    """Give the number of samples in the window.

    Parameters
    ----------
    sample_spacing_angstrom : `float`
        The median wavelength step between samples.
    resolution_element_angstrom : `float`
        The resolution element of the spectrum.

    Returns
    -------
    window_samples : `int`
        `ERROR_JUMP_WINDOW_ELEMENTS` resolution elements, at least five
        samples, made odd.
    """
    if not (sample_spacing_angstrom > 0 and math.isfinite(resolution_element_angstrom)):
        return _MINIMUM_WINDOW_SAMPLES
    length = math.ceil(
        float(held_value(ERROR_JUMP_WINDOW_ELEMENTS)) * resolution_element_angstrom / sample_spacing_angstrom
    )
    return max(length, _MINIMUM_WINDOW_SAMPLES) | 1


def find_error_jumps(intensities: np.ndarray, errors: np.ndarray, window_samples: int) -> np.ndarray:
    """Find the samples whose error bar jumps above their neighbors'.

    Parameters
    ----------
    intensities : `numpy.ndarray`
        The brightness of each sample, NaN where it is blank.
    errors : `numpy.ndarray`
        The error of each sample, NaN where it is blank.
    window_samples : `int`
        The length of the window of neighbors, in samples (see
        `window_length_samples`).

    Returns
    -------
    is_jump : `numpy.ndarray`
        Boolean, one value for each sample: `True` where the error is more
        than `ERROR_JUMP_FACTOR` times the neighbors' median error, after the
        scaling for brighter samples in the module docstring.
    """
    errors = np.asarray(errors, dtype=float)
    intensities = np.asarray(intensities, dtype=float)
    median_error = _running_median(errors, window_samples)
    median_intensity = _running_median(intensities, window_samples)
    with np.errstate(divide="ignore", invalid="ignore"):
        error_ratio = errors / median_error
        light_ratio = np.where(median_intensity > 0, intensities / median_intensity, 1.0)
    expected_ratio = np.sqrt(np.clip(light_ratio, 1.0, None))
    is_jump = (error_ratio / expected_ratio) > float(held_value(ERROR_JUMP_FACTOR))
    return np.where(np.isfinite(error_ratio), is_jump, False)
