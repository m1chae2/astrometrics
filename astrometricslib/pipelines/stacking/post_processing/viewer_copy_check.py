"""Purpose: Check that a stack's viewer copy still lies on the stack's pixels.

Description: The viewer shows the stack's stretched FITS file
(``<stack>_processed.fits``), a copy of the stack, sometimes cropped (see
`stack_crop`), with the stack's plate solution moved by the crop's offset. The
solution is only true if the copy's pixels are the stack's pixels at that
offset. A copy whose pixels moved (a damaged file, a copy made from another
stack, a header edit that left the pixels one 2880-byte block out of place)
puts the picture on the wrong part of the sky and makes every star label
wrong, and nothing in the header shows it.

This module compares the two with their pixels. Both are binned to a small
size, turned into ranks (so the stack's linear light and the copy's stretch
compare fairly), and the shift between them is found by cross-correlation in
the Fourier domain (``skimage.registration.phase_cross_correlation``). It
works on a few hundred thousand binned pixels, so it takes a fraction of a
second. A copy that matches has a shift near 0; a copy that is out of place by
more than `VIEWER_COPY_MAXIMUM_SHIFT_PIXELS` fails the check.

A copy that cannot be judged (a missing file, a file that cannot be read, a
frame too small, or pixels that do not correlate with the stack at all) is
not called wrong: the result then has no shift and says why.
"""

import logging
import math
import os
from dataclasses import dataclass

import numpy as np
from astropy.io import fits
from scipy.stats import rankdata
from skimage.registration import phase_cross_correlation

from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_data, read_header
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.stacking.post_processing.stack_crop import (
    CROP_X0_KEYWORD,
    CROP_Y0_KEYWORD,
)
from astrometricslib.utilities.stack_preview_path import processed_fits_path_for

logger = logging.getLogger(__name__)

__all__ = [
    "VIEWER_COPY_MAXIMUM_SHIFT_PIXELS",
    "ViewerCopyCheck",
    "check_picture_matches_stack",
    "check_viewer_copy",
    "data_block_is_displaced",
    "measure_shift_pixels",
]

# The largest shift between a viewer copy and its stack that is still a match.
# A true copy is the stack's own pixels, so its shift is 0. The shift is
# measured on pictures binned by 4 with a quarter-bin step (1 pixel), and the
# measurement error of that method on a copy made from the stack is under 1
# pixel; 3 pixels is three times that. The damaged M 13 copy was 720 pixels
# out. Because the plate solution of a star field is good to about a pixel, a
# shift of 3 pixels is also where star labels start to miss their stars.
VIEWER_COPY_MAXIMUM_SHIFT_PIXELS = TunedParameter(
    name="stacking.viewer_copy_maximum_shift_pixels",
    default=3.0,
    unit="pixels",
    description="Largest shift between a stack's viewer copy and the stack to share its plate solution.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13", "M 27", "M 31", "M 42", "M 45", "M 81", "M 101"),
)

# The size the pictures are binned down to before they are compared: the
# longer side is at most this many pixels. 768 pixels keep stars and the
# cluster's body visible in a 3000 pixel frame (a bin of 4) and keep the
# comparison fast (a Fourier transform of about 600,000 values).
VIEWER_COPY_COMPARISON_SIZE_PIXELS = TunedParameter(
    name="stacking.viewer_copy_comparison_size_pixels",
    default=768,
    unit="pixels",
    description="Longest side of the binned pictures used to compare a viewer copy with its stack.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13",),
)

# The smallest correlation between the two binned pictures for a shift to be
# believed. A copy of the stack correlates at 0.7 to 0.9 on M 13 (the stretch
# and the denoise change the pixels); two unrelated frames correlate near 0.
# 0.3 sits well above the unrelated case and well below the matching case.
VIEWER_COPY_MINIMUM_CORRELATION = TunedParameter(
    name="stacking.viewer_copy_minimum_correlation",
    default=0.3,
    unit="correlation coefficient",
    description="Smallest correlation of a viewer copy with its stack for the measured shift to be trusted.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13",),
)

# Smallest binned picture worth comparing: a frame with fewer pixels on a side
# has too few stars to correlate.
_MINIMUM_SIDE_BINNED_PIXELS = 32


@dataclass(frozen=True)
class ViewerCopyCheck:
    """The result of comparing a viewer copy with its stack.

    Attributes
    ----------
    shift_pixels : `float` or `None`
        How far the copy lies from its place on the stack, in full-size
        pixels, or `None` when the copy could not be judged.
    matches : `bool`
        `False` only when the shift is above the limit. A copy that could not
        be judged counts as matching, so a missing measurement never blocks
        the viewer.
    reason : `str`
        A plain sentence saying what was found; empty when the copy matches.
    """

    shift_pixels: float | None
    matches: bool
    reason: str = ""


def _bin_to_ranks(image: np.ndarray, factor: int) -> np.ndarray:
    """Bin an image by block means and replace the values with their ranks.

    Parameters
    ----------
    image : `numpy.ndarray`
        A 2D image. Values that are not finite count as 0.
    factor : `int`
        Pixels per side of each block. Rows and columns that do not fill a
        block are dropped.

    Returns
    -------
    ranks : `numpy.ndarray`
        The binned image as ranks scaled to -0.5 to 0.5 (mean 0), so any
        stretch of the same picture gives the same result and the
        correlation of two images is not raised by their means.
    """
    rows, columns = (image.shape[0] // factor) * factor, (image.shape[1] // factor) * factor
    blocks = np.nan_to_num(np.asarray(image[:rows, :columns], dtype=np.float32))
    binned = blocks.reshape(rows // factor, factor, columns // factor, factor).mean(axis=(1, 3))
    ranks = rankdata(binned, method="average").reshape(binned.shape)
    return (ranks / ranks.size - 0.5).astype(np.float32)


def measure_shift_pixels(
    stack_image: np.ndarray, copy_image: np.ndarray, column_offset: int, row_offset: int
) -> tuple[float, float] | None:
    """Measure how far a copy lies from its place on its stack.

    Parameters
    ----------
    stack_image : `numpy.ndarray`
        The stack's 2D pixels.
    copy_image : `numpy.ndarray`
        The copy's 2D pixels. It should be the part of the stack that starts
        at (``column_offset``, ``row_offset``) and has the copy's size.
    column_offset, row_offset : `int`
        Where the copy's first pixel lies on the stack.

    Returns
    -------
    result : `tuple` [`float`, `float`] or `None`
        The shift in full-size pixels (the length of the offset between the
        copy and the stack's matching part) and the correlation of the two
        binned pictures. `None` when the frame is too small to compare.
    """
    rows, columns = copy_image.shape
    stack_part = stack_image[row_offset : row_offset + rows, column_offset : column_offset + columns]
    if stack_part.shape != copy_image.shape:
        return None
    size_limit = int(resolve(VIEWER_COPY_COMPARISON_SIZE_PIXELS).value)
    factor = max(1, math.ceil(max(rows, columns) / size_limit))
    if min(rows, columns) // factor < _MINIMUM_SIDE_BINNED_PIXELS:
        return None
    reference = _bin_to_ranks(stack_part, factor)
    moving = _bin_to_ranks(copy_image, factor)
    # The rank pictures are rough, so use the plain (not phase-only)
    # cross-correlation, which the bright stars and the cluster dominate.
    shift, error, _ = phase_cross_correlation(
        reference, moving, upsample_factor=factor, normalization=None, disambiguate=False
    )
    correlation = math.sqrt(max(0.0, 1.0 - float(error) ** 2))
    return float(np.hypot(*shift)) * factor, correlation


def _green_or_only_plane(image: np.ndarray) -> np.ndarray | None:
    """Give the 2D image to compare.

    That is the image itself, or the green plane of a color image.

    Parameters
    ----------
    image : `numpy.ndarray`
        A 2D image, or a color image with its three planes first (the FITS
        layout the library's color files use).

    Returns
    -------
    plane : `numpy.ndarray` or `None`
        The 2D image, or `None` for any other layout.
    """
    if np.ndim(image) == 2:
        return np.asarray(image)
    if np.ndim(image) == 3 and np.shape(image)[0] == 3:
        return np.asarray(image[1])
    return None


def data_block_is_displaced(path: str) -> bool:
    """Say whether a FITS file has a blank block between its header and pixels.

    A header ends at the 2880-byte block that holds the END card, and the
    pixels start in the next block. A floating-point image whose next block is
    all spaces has had the pixels moved on by one block: a reader then takes
    the spaces for the first pixels and every pixel lands too far along the
    raster. Real floating-point pixels are never 2880 spaces. Only the header
    blocks and one more block are read.

    Parameters
    ----------
    path : `str`
        The FITS file.

    Returns
    -------
    displaced : `bool`
        `True` for a floating-point image with a blank block after its header.
    """
    block = 2880
    header_bytes = b""
    with open(path, "rb") as file:
        while True:
            chunk = file.read(block)
            if len(chunk) < block:
                return False
            header_bytes += chunk
            if any(chunk[start : start + 8] == b"END     " for start in range(0, block, 80)):
                break
        following = file.read(block)
    if following != b" " * block:
        return False
    # Read BITPIX from its card: astropy refuses to parse such a header.
    for start in range(0, len(header_bytes), 80):
        card = header_bytes[start : start + 80]
        if card[:8] == b"BITPIX  ":
            try:
                return int(card[10:30].split(b"/")[0]) < 0
            except ValueError:
                return False
    return False


def check_picture_matches_stack(
    stack_path: str, picture_data: np.ndarray, picture_header: fits.Header
) -> ViewerCopyCheck:
    """Compare a picture's pixels with the stack it was cut from.

    Parameters
    ----------
    stack_path : `str`
        The stack's FITS file.
    picture_data : `numpy.ndarray`
        The picture's 2D pixels, with the first row at the FITS row order.
    picture_header : `astropy.io.fits.Header`
        The picture's header. Its crop cards (``CROPX0``, ``CROPY0``) say
        where it lies on the stack; without them it lies at the corner.

    Returns
    -------
    result : `ViewerCopyCheck`
        What was found.
    """
    try:
        stack_image = read_data(stack_path)
    except (OSError, *FITS_READ_ERRORS) as error:
        return ViewerCopyCheck(None, True, f"the stack could not be read ({error})")
    if stack_image is None:
        return ViewerCopyCheck(None, True, "the stack has no pixels")
    stack_image, picture_data = _green_or_only_plane(stack_image), _green_or_only_plane(picture_data)
    if stack_image is None or picture_data is None:
        return ViewerCopyCheck(None, True, "the pictures are not one image or three color planes")
    column_offset = int(picture_header.get(CROP_X0_KEYWORD, 0) or 0)
    row_offset = int(picture_header.get(CROP_Y0_KEYWORD, 0) or 0)
    measured = measure_shift_pixels(np.asarray(stack_image), picture_data, column_offset, row_offset)
    if measured is None:
        return ViewerCopyCheck(
            None, True, "the picture does not fit on the stack, or is too small to compare"
        )
    shift, correlation = measured
    minimum = float(resolve(VIEWER_COPY_MINIMUM_CORRELATION).value)
    if correlation < minimum:
        return ViewerCopyCheck(
            None,
            True,
            f"the picture and the stack correlate at {correlation:.2f}, too low to measure a shift",
        )
    limit = float(resolve(VIEWER_COPY_MAXIMUM_SHIFT_PIXELS).value)
    if shift > limit:
        return ViewerCopyCheck(
            shift,
            False,
            f"the picture lies {shift:.0f} pixels from its place on the stack (limit {limit:.0f} pixels)",
        )
    return ViewerCopyCheck(shift, True)


def check_viewer_copy(stacked_path: str, processed_path: str | None = None) -> ViewerCopyCheck:
    """Compare a stack's viewer copy with the stack.

    Parameters
    ----------
    stacked_path : `str`
        The stack.
    processed_path : `str`, optional
        The viewer copy. Default is the stack's ``_processed.fits``.

    Returns
    -------
    result : `ViewerCopyCheck`
        What was found. A copy that is missing or unreadable matches (the
        caller has its own handling for that).
    """
    processed_path = processed_path or processed_fits_path_for(stacked_path)
    if not (os.path.isfile(stacked_path) and os.path.isfile(processed_path)):
        return ViewerCopyCheck(None, True, "the stack or its viewer copy is missing")
    try:
        if data_block_is_displaced(processed_path):
            return ViewerCopyCheck(
                None,
                False,
                "the file has a blank block between its header and its pixels, so every pixel is displaced",
            )
        header = read_header(processed_path)
        data = read_data(processed_path)
    except (OSError, *FITS_READ_ERRORS) as error:
        return ViewerCopyCheck(None, True, f"the viewer copy could not be read ({error})")
    if data is None:
        return ViewerCopyCheck(None, True, "the viewer copy has no pixels")
    return check_picture_matches_stack(stacked_path, np.asarray(data), header)
