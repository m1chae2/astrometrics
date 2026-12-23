"""Tools for measuring image quality.

This module contains functions to measure how good an image is: how bright
its sky is and how many pixels are completely white (saturated). These help
the program decide which images to keep and which ones to throw away.
"""

import logging

import numpy as np

from astrometricslib._internal.drivers.fits_access import (
    FITS_READ_ERRORS,
    collapse_to_2d,
    read_data,
    read_header_and_data,
)
from astrometricslib.pipelines.shared.quality.background_measurement import (
    is_color_mosaic,
    measure_background_of_pixels,
)
from astrometricslib.pipelines.shared.quality.saturation import (
    compute_saturated_pixel_fraction,
    compute_stack_saturated_pixel_fraction,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)


def measure_frame_input_quality(
    path: str,
    *,
    saturation_threshold_adu: float,
) -> dict[str, float | None]:
    """Measure the basic quality of an image before trying to stack it.

    This checks the background noise level and how much of the image is
    saturated (completely white).

    Parameters
    ----------
    path : `str`
        The file path to the image.
    saturation_threshold_adu : `float`
        A pixel at or above this value counts as saturated. Take it from
        the camera's profile.

    Returns
    -------
    metrics : `dict`
        A dictionary with the measurements. Any measurement that
        failed will be None.
    """
    metrics: dict[str, float | None] = {
        "background_level": None,
        "saturated_pixel_fraction": None,
    }

    try:
        header, raw_data = read_header_and_data(path)
        if raw_data is None:
            return metrics
        color_mosaic = is_color_mosaic(header, raw_data)
        data = np.asarray(raw_data, dtype=float)
    except FITS_READ_ERRORS as read_error:
        logger.debug("Could not read %s for input-quality measurement: %s", path, read_error)
        return metrics

    # Matches the mono-flattening the existing per-frame measurements use,
    # so a value measured here is comparable with one measured there.
    data = collapse_to_2d(data)

    try:
        # The same estimator as `measure_frame_background_level`
        # (`BACKGROUND_LEVEL_METHOD`), so a level measured here and one
        # measured by the stacking check can be compared.
        metrics["background_level"] = measure_background_of_pixels(data, color_mosaic)
    except DATA_ERRORS as background_error:
        logger.debug("Background measurement failed for %s: %s", path, background_error)

    try:
        metrics["saturated_pixel_fraction"] = compute_saturated_pixel_fraction(data, saturation_threshold_adu)
    except DATA_ERRORS as saturation_error:
        logger.debug("Saturation measurement failed for %s: %s", path, saturation_error)

    return metrics


def measure_saturated_pixel_fraction(path: str) -> float | None:
    """Calculate what fraction of a stacked image is saturated.

    Siril writes stacks as 32-bit floats scaled so the brightest pixel is
    1.0, so a raw-frame ADU level (such as 65000) can never be reached.
    A stack is instead saturated where its pixels pile up at a ceiling; see
    `compute_stack_saturated_pixel_fraction`. For a raw frame, use the camera
    profile's `saturation_threshold_adu`.

    Parameters
    ----------
    path : `str`
        The file path to the stacked image.

    Returns
    -------
    fraction : `float` or `None`
        The fraction (between 0.0 and 1.0) of saturated pixels.
    """
    data = read_data(path, first_hdu_only=True)
    if data is None:
        return None
    return compute_stack_saturated_pixel_fraction(np.asarray(data, dtype=float))
