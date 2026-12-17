"""Purpose: Measure the width of every detected star in one pass.

Description: The star finder reports where each star is and how bright it is,
not how wide it is. The stack's ``detections`` table has a ``fwhm`` column, so
this module measures it. Each detection gets a small round window on a
segmentation image, and photutils `SourceCatalog` measures the full width at
half maximum (FWHM) of the Gaussian that has the same second moments as the
pixels in the window. One catalog call measures all the stars, so the cost is
small next to the star finder's own.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
from photutils.segmentation import SegmentationImage, SourceCatalog

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.utilities.exceptions import DATA_ERRORS

__all__ = ["measure_detection_widths"]

logger = logging.getLogger(__name__)

# The window around a star is a disk this many finder-kernel widths in radius.
# The star finder's kernel is matched to the star width (see
# `measure_blob_width_from_data`), so 1.5 kernel widths (3 sigma of a Gaussian
# star is 1.27 FWHM) holds about 99.7% of a star's light while keeping a
# neighbor's light mostly out. A design estimate, not tuned on real frames.
WINDOW_RADIUS_IN_KERNEL_WIDTHS = TunedParameter(
    name="astrometry.width_window_radius_in_kernel_widths",
    default=1.5,
    unit="× finder kernel width",
    description="Radius of the round window in which each detected star's width is measured.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The smallest window radius, in pixels, so a very narrow kernel still gives
# the moments enough pixels (a disk of radius 2 holds 13 pixels).
_MINIMUM_WINDOW_RADIUS_PX = 2.0


def measure_detection_widths(
    image: np.ndarray, sources: Sequence[dict[str, Any]], kernel_width_px: float
) -> np.ndarray:
    """Measure the FWHM of each detected star from its pixels.

    Parameters
    ----------
    image : `numpy.ndarray`
        The background-subtracted image the stars were found in.
    sources : `~collections.abc.Sequence` [`dict`]
        The detections, each with ``xcentroid`` and ``ycentroid`` (pixels,
        counted from 0) and ``flux``. Any order.
    kernel_width_px : `float`
        The finder's kernel width in pixels; it sets the window size.

    Returns
    -------
    widths : `numpy.ndarray`
        One FWHM in pixels for each detection, in the order given. NaN where
        the width could not be measured (the star is at the edge, or its
        window holds no light).
    """
    count = len(sources)
    widths = np.full(count, np.nan)
    if count == 0 or not isinstance(image, np.ndarray) or image.ndim != 2:
        return widths
    radius_in_kernel_widths = float(resolve(WINDOW_RADIUS_IN_KERNEL_WIDTHS).value)
    radius = max(_MINIMUM_WINDOW_RADIUS_PX, radius_in_kernel_widths * float(kernel_width_px))
    height, width = image.shape
    labels = np.zeros(image.shape, dtype=np.int32)
    reach = math.ceil(radius)
    order = sorted(
        range(count), key=lambda index: float(sources[index].get("flux") or 0.0)
    )  # faint first, so a bright star's window wins where two overlap
    painted: dict[int, int] = {}
    for index in order:
        x = sources[index].get("xcentroid", sources[index].get("x_centroid"))
        y = sources[index].get("ycentroid", sources[index].get("y_centroid"))
        if x is None or y is None or not (math.isfinite(float(x)) and math.isfinite(float(y))):
            continue
        column, row = float(x), float(y)
        x_low, x_high = max(0, int(column) - reach), min(width, int(column) + reach + 1)
        y_low, y_high = max(0, int(row) - reach), min(height, int(row) + reach + 1)
        if x_low >= x_high or y_low >= y_high:
            continue
        yy, xx = np.ogrid[y_low:y_high, x_low:x_high]
        disk = (xx - column) ** 2 + (yy - row) ** 2 <= radius**2
        label = len(painted) + 1
        labels[y_low:y_high, x_low:x_high][disk] = label
        painted[label] = index
    if not painted:
        return widths
    try:
        catalog = SourceCatalog(np.asarray(image, dtype=float), SegmentationImage(labels))
        measured = np.asarray(catalog.fwhm.value, dtype=float)
        measured_labels = np.asarray(catalog.labels)
    except DATA_ERRORS as measuring_error:
        logger.debug("Could not measure the star widths: %s", measuring_error)
        return widths
    for label, value in zip(measured_labels.tolist(), measured.tolist(), strict=True):
        if math.isfinite(value) and value > 0.0:
            widths[painted[label]] = value
    return widths
