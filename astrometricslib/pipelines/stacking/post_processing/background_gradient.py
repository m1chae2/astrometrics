"""Measures the level and tilt of a stack's sky background.

The stack's own sky gives the measurement. `sky_plane` cuts the stack into a
grid of bin medians and keeps the bins that are robustly sky (it drops the
bins a bright object or a nebula lifts). This module describes those sky bins
with their level and the tilt of a fitted plane. It does not judge a stack.
`sky_plane` uses the tilt to decide between a fitted plane and GraXpert.

The steps are these.

1. The stack is cut into a grid of 64 by 64 bins and each bin is replaced by
   the median of its pixels. Everything below works on the 64 by 64 map, so
   the numbers do not depend on the stack's size. A color stack's planes are
   averaged first. A bin that is not sky is empty (not a number).
2. The sky level is the median of the sky bins, in the stack's own units. The
   tilt is a fraction of it, so stacks of different depth can be compared.
3. A plane (a flat, tilted sheet) is fitted to the map. Its tilt is the
   change across the frame.

The 64 by 64 map is also saved as a small FITS file next to the stack's
preview files (`background_sky_map_path_for`). A later night of the same field
has the same array coordinates, so the maps can be compared pixel by pixel.
The header keyword ``BGLEVEL`` is the sky level.

A stack that was not measured gets a reason.
"""

import logging
import math
from dataclasses import dataclass, field

import numpy as np
from astropy.io import fits

from astrometricslib._internal.drivers.fits_access import write_library_image
from astrometricslib.pipelines.shared.binned_sky_plane import (
    block_medians,
    even_block_edges,
    least_squares_fit,
)

logger = logging.getLogger(__name__)

__all__ = [
    "BACKGROUND_BIN_COUNT",
    "BackgroundGradient",
    "BackgroundGradientOutcome",
    "crop_cards_of",
    "measure_sky_background",
    "not_measured_outcome",
    "write_binned_sky",
]

# The sky is cut into this many bins along each side before it is measured.
# 64 is the grid of the M 52 trial (2026-11-22, on GraXpert's smooth
# model): fine enough
# that a bowl or tilt spans many bins, coarse enough that the median of each
# bin (over about 2,000 to 8,000 pixels of a typical stack) is smooth, because
# a sky is smooth on that scale. Not tuned on other stacks.
BACKGROUND_BIN_COUNT = 64

# At least this share of the 64 by 64 bins must hold finite numbers (a stack
# with large empty borders has bins of not-a-number values, and the sky bins
# of a stack with a big nebula are only some of them). Below it the fits
# would describe a corner of the frame, not the frame. 0.3 matches
# `sky_plane.MINIMUM_SKY_BIN_SHARE`, the least share of the measurable bins
# the sky selection keeps, so every stack the selection accepts is measured.
# It was 0.5 until 2026-11-28, which left seven library stacks with 43 to 49%
# sky bins not measured; not tuned.
MINIMUM_FINITE_BIN_FRACTION = 0.3


@dataclass(frozen=True)
class BackgroundGradient:
    """The numbers that describe one stack's sky background.

    Attributes
    ----------
    level : `float`
        The median of the sky bins, in the stack's own units.
    tilt_fraction : `float`
        How much the fitted plane changes across the frame, as a fraction of
        the level: the length of the vector made of its change across the full
        width and across the full height.
    """

    level: float
    tilt_fraction: float


@dataclass(frozen=True)
class BackgroundGradientOutcome:
    """What the background measurement of one stack gave.

    Attributes
    ----------
    gradient : `BackgroundGradient` or `None`
        The numbers, or `None` when the stack was not measured.
    reason : `str`
        Why it was not measured; empty when it was.
    binned_sky : `numpy.ndarray` or `None`
        The 64 by 64 map of sky bins the numbers came from (not a number
        where a bin is not sky), for the side file.
    crop_cards : `dict` [`str`, `object`]
        The crop keywords of the measured picture (``CROPX0`` and the
        others), copied into the side file so the map can be placed on the
        stack. Empty when the picture was not cropped.
    """

    gradient: BackgroundGradient | None
    reason: str = ""
    binned_sky: np.ndarray | None = None
    crop_cards: dict[str, object] = field(default_factory=dict)


def not_measured_outcome(reason: str) -> BackgroundGradientOutcome:
    """Give the outcome of a stack whose background was not measured.

    Parameters
    ----------
    reason : `str`
        A sentence that says why.

    Returns
    -------
    outcome : `BackgroundGradientOutcome`
        An outcome with no numbers and that reason.
    """
    return BackgroundGradientOutcome(gradient=None, reason=reason)


def _two_dimensional_sky(model: np.ndarray) -> np.ndarray:
    """Reduce a sky array to one two-dimensional plane.

    Parameters
    ----------
    model : `numpy.ndarray`
        The array: two-dimensional, or color planes in front.

    Returns
    -------
    plane : `numpy.ndarray`
        A two-dimensional array of floating-point numbers. Color planes are
        averaged.

    Raises
    ------
    ValueError
        If the array cannot be read as one image or a few color planes.
    """
    array = np.squeeze(np.asarray(model, dtype=float))
    if array.ndim == 3 and array.shape[0] <= 4:
        array = np.nanmean(array, axis=0)
    if array.ndim != 2 or min(array.shape) < 2:
        raise ValueError(f"the sky array has the shape {tuple(model.shape)}")
    return array


def measure_sky_background(sky: np.ndarray) -> BackgroundGradientOutcome:
    """Describe a stack's sky with its level and tilt.

    Parameters
    ----------
    sky : `numpy.ndarray`
        The sky: the stack's pixels, or bin medians of it (such as the 64 by
        64 map of `sky_plane`), with not-a-number where a pixel or bin is
        not sky.

    Returns
    -------
    outcome : `BackgroundGradientOutcome`
        The numbers and the 64 by 64 map, or the reason nothing was measured.
        This never raises for a sky that cannot be measured.
    """
    try:
        plane = _two_dimensional_sky(sky)
    except ValueError as error:
        return not_measured_outcome(f"the sky could not be read: {error}")
    binned = block_medians(
        plane,
        even_block_edges(plane.shape[0], BACKGROUND_BIN_COUNT),
        even_block_edges(plane.shape[1], BACKGROUND_BIN_COUNT),
    )
    finite = np.isfinite(binned)
    if finite.mean() < MINIMUM_FINITE_BIN_FRACTION:
        return not_measured_outcome(f"only {100 * finite.mean():.0f}% of the bins of the sky hold numbers")
    level = float(np.median(binned[finite]))
    if not math.isfinite(level) or level <= 0.0:
        return not_measured_outcome("the sky level is not above zero")
    row_index, column_index = np.nonzero(finite)
    # Coordinates run from -1 to +1 across each side, so the fitted numbers do
    # not depend on the stack's size.
    x = (column_index + 0.5) / BACKGROUND_BIN_COUNT * 2.0 - 1.0
    y = (row_index + 0.5) / BACKGROUND_BIN_COUNT * 2.0 - 1.0
    plane_coefficients, _rms = least_squares_fit([np.ones_like(x), x, y], binned[finite])
    tilt = 2.0 * math.hypot(plane_coefficients[1], plane_coefficients[2])
    gradient = BackgroundGradient(level=level, tilt_fraction=float(tilt / level))
    return BackgroundGradientOutcome(gradient=gradient, binned_sky=binned)


def crop_cards_of(header: fits.Header) -> dict[str, object]:
    """Pick the crop keywords out of a picture's header.

    Parameters
    ----------
    header : `astropy.io.fits.Header`
        The header of the picture that was measured.

    Returns
    -------
    crop_cards : `dict` [`str`, `object`]
        ``CROPX0``, ``CROPY0``, ``CROPW`` and ``CROPH`` as far as the header
        has them; empty for a picture that was not cropped.
    """
    return {key: header[key] for key in ("CROPX0", "CROPY0", "CROPW", "CROPH") if key in header}


def write_binned_sky(outcome: BackgroundGradientOutcome, path: str) -> bool:
    """Save the 64 by 64 map of a measured stack's sky as a small FITS file.

    Parameters
    ----------
    outcome : `BackgroundGradientOutcome`
        The measurement. Nothing is written when it has no map.
    path : `str`
        The file to write (see `background_sky_map_path_for`).

    Returns
    -------
    written : `bool`
        `True` if the file was written. A failure to write is logged as a
        warning.
    """
    if outcome.binned_sky is None or outcome.gradient is None:
        return False
    header = fits.Header()
    header["BINCOUNT"] = (BACKGROUND_BIN_COUNT, "Bins along each side of the map")
    header["BGLEVEL"] = (outcome.gradient.level, "Sky level (stack units)")
    header["COMMENT"] = "Median of the stack's pixels in each bin, in the picture's array order."
    header["COMMENT"] = "A bin that is not sky (a bright object or nebula lifts it) is empty (NaN)."
    header["COMMENT"] = "Bins are evenly spaced over the picture. CROP cards place the picture on the stack."
    for key, value in outcome.crop_cards.items():
        header[key] = value
    try:
        write_library_image(path, outcome.binned_sky.astype(np.float32), header)
    except (OSError, ValueError) as error:
        logger.warning("The sky background map '%s' could not be written: %s", path, error)
        return False
    return True
