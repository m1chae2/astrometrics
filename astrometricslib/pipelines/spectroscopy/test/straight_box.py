"""A straight reading box, for tests of the extractor's box and sky readings.

The extractor follows the trail with a box that it fits. A test that needs the
same known box at every step uses `read_straight_box`, which takes each reading
through the extractor's own `_measure_aperture_at_position`.
"""

import math
from typing import Any

import numpy as np

from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    _EMPTY_BAND_READING,
    ExtractionDiagnostics,
    SpectrumExtractor,
)


def read_straight_box(
    extractor: SpectrumExtractor,
    image: Any,
    start: tuple[float, float],
    vector: tuple[float, float] | np.ndarray,
    length: float,
) -> np.ndarray:
    """Read a box of fixed radius at every step along a straight line.

    Parameters
    ----------
    extractor : `SpectrumExtractor`
        The extractor to test. Its diagnostics are started again.
    image : `Any`
        The image, with its pixels in ``data``.
    start : `tuple` [`float`, `float`]
        Where the line starts, as ``(x, y)``.
    vector : `tuple` [`float`, `float`] or `numpy.ndarray`
        The step from one sample to the next, as ``(x, y)``.
    length : `float`
        How many steps to read.

    Returns
    -------
    profile : `numpy.ndarray`
        The box flux at each step, not a number for a step off the image.
    """
    extractor.last_diagnostics = ExtractionDiagnostics()
    rows, columns = image.data.shape
    is_horizontal = abs(vector[0]) > abs(vector[1])
    fluxes, variances = [], []
    for step in range(int(length)):
        x, y = start[0] + step * vector[0], start[1] + step * vector[1]
        if not (0 <= math.trunc(x) < columns and 0 <= math.trunc(y) < rows):
            extractor.last_diagnostics._sky_band_readings.append(_EMPTY_BAND_READING)
            fluxes.append(np.nan)
            variances.append(np.nan)
            continue
        along, across = (x, int(y)) if is_horizontal else (y, int(x))
        flux, variance = extractor._measure_aperture_at_position(
            image.data, along, across, extractor.radius, is_horizontal
        )
        fluxes.append(flux)
        variances.append(variance)
    extractor._store_sample_variance(variances)
    return np.array(fluxes)
