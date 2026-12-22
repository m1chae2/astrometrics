"""Provide access to image data and metadata within FITS files.

A FITS file stores data in blocks called Header Data Units (HDUs).
The pixel data usually sits in the first block (index 0). Sometimes,
the first block only contains text information (keywords), and the
actual image is in the second block (index 1). This module provides
tools to safely locate and read the correct block so that other code
does not have to worry about this structural difference.

It also owns the one test of whether a header's sky map came from a plate
solve (`header_is_plate_solved`), which the pipelines, the backend and the
Planetarium all use.
"""

import logging
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

import numpy as np
from astropy.io import fits

from astrometricslib.foundation.storage import library_files

logger = logging.getLogger(__name__)

#: The errors that reading a FITS file can raise because of the file or its
#: contents. ``OSError`` covers a missing, unreadable, or cut-off file.
#: ``ValueError``, ``TypeError``, ``IndexError``, and ``KeyError`` come from a
#: damaged header, a missing keyword, or an unexpected block layout.
#: ``VerifyError`` comes from astropy's own header checks. Code that reads a
#: file it did not write catches this tuple instead of every exception, so a
#: real bug still shows up.
FITS_READ_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    TypeError,
    IndexError,
    KeyError,
    fits.VerifyError,
)


# The header card that marks a sky map as written by a plate solve of this
# library. Camera and capture programs also write position keywords (the
# place the mount was told to point), which are only a pointing guess, so a
# reader that needs a true solution looks for this card or for the distortion
# terms that only a solver fits (see `header_is_plate_solved`).
PLATE_SOLVED_KEYWORD = "PLTSOLVD"

# The text values of a FITS card that mean "true". A logical card reads back
# as a Python `bool`; a card some other program wrote as text ("T", "TRUE",
# "1") reads back as a string. Any other text, "F" included, means false.
_TRUE_TEXT = frozenset({"T", "TRUE", "1"})

# The sky-axis cards every usable sky map has: the axis types, the reference
# sky position and the reference pixel of both axes.
_SKY_AXIS_KEYWORDS = ("CTYPE1", "CTYPE2", "CRVAL1", "CRVAL2", "CRPIX1", "CRPIX2")


def choose_pixel_hdu(hdul: fits.HDUList, *, first_hdu_only: bool = False) -> fits.hdu.base._BaseHDU:
    """Pick the HDU that holds the pixel data, reading only headers.

    The choice uses the ``NAXIS`` card of HDU 0. ``NAXIS = 0`` means HDU 0
    has no data array, which is exactly when astropy gives
    ``hdul[0].data`` as `None`. Asking for ``.data`` to make this choice
    would read the whole image from disk (the files are opened without a
    memory map) and scale it, which is slow when only the header is needed.

    Parameters
    ----------
    hdul : `astropy.io.fits.HDUList`
        The open FITS file.
    first_hdu_only : `bool`, optional
        If True, always return HDU 0, even when it holds no data.

    Returns
    -------
    hdu : `astropy.io.fits.hdu.base._BaseHDU`
        HDU 1 when HDU 0 has no data array and a second HDU exists,
        otherwise HDU 0.
    """
    primary_has_no_data = hdul[0].header.get("NAXIS", 0) == 0
    if not first_hdu_only and len(hdul) > 1 and primary_has_no_data:
        return hdul[1]
    return hdul[0]


@contextmanager
def open_primary_hdu(path: str, *, first_hdu_only: bool = False) -> Generator[fits.hdu.base._BaseHDU]:
    """Open a FITS file and yield the HDU containing the pixel data.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    first_hdu_only : bool, optional
        If True, always yield HDU 0, even when it holds no data. Some
        callers have always read HDU 0 only, so this keeps their
        results the same. The default looks for the pixel data.

    Yields
    ------
    hdu : astropy.io.fits.hdu.base._BaseHDU
        The Header Data Unit (HDU) that holds the actual image data.
        This is HDU 0, or HDU 1 if HDU 0 has no data (unless
        ``first_hdu_only`` is True).
    """
    with fits.open(path, memmap=False) as hdul:
        yield choose_pixel_hdu(hdul, first_hdu_only=first_hdu_only)


def read_header(path: str, *, first_hdu_only: bool = False) -> fits.Header:
    """Read the header from the HDU that holds the pixel data.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    first_hdu_only : bool, optional
        If True, read the header of HDU 0 even when it holds no data.

    Returns
    -------
    header : astropy.io.fits.Header
        A safe copy of the header dictionary containing the image metadata.
    """
    with open_primary_hdu(path, first_hdu_only=first_hdu_only) as hdu:
        return hdu.header.copy()


def read_data(path: str, *, first_hdu_only: bool = False) -> np.ndarray | None:
    """Read the raw pixel array from the FITS file.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    first_hdu_only : bool, optional
        If True, read the pixels of HDU 0 even when it holds no data.

    Returns
    -------
    data : numpy.ndarray or None
        The original pixel array. It is not modified or cast to a
        different data type. Returns None if there is no data.
    """
    with open_primary_hdu(path, first_hdu_only=first_hdu_only) as hdu:
        return hdu.data


def read_header_and_data(path: str, *, first_hdu_only: bool = False) -> tuple[fits.Header, np.ndarray | None]:
    """Read the header and the pixel array in one pass over the file.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    first_hdu_only : bool, optional
        If True, read HDU 0 even when it holds no data.

    Returns
    -------
    header : astropy.io.fits.Header
        A safe copy of the header.
    data : numpy.ndarray or None
        The original pixel array, or None if there is no data.
    """
    with open_primary_hdu(path, first_hdu_only=first_hdu_only) as hdu:
        return hdu.header.copy(), hdu.data


def update_first_header(
    path: str, edit_header: Callable[[fits.Header], bool], output_verify: str = "fix"
) -> bool:
    """Change the header of HDU 0 in place, and save it to the file.

    The file is opened for updating. ``edit_header`` changes the header
    it is given and returns True if it changed the header. A header
    that was not changed is never written. It must not edit the header
    and then return False, because astropy saves any edit when the file
    closes.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    edit_header : callable
        Takes the header of HDU 0. Returns True if it changed it.
    output_verify : str
        What astropy does with a header card that breaks the FITS rules when
        it writes: ``"fix"`` repairs the card, ``"exception"`` raises an error
        and leaves the file as it was.

    Returns
    -------
    changed : bool
        The value ``edit_header`` returned.
    """
    with library_files.open_fits_for_update(path) as hdul:
        changed = edit_header(hdul[0].header)
        if changed:
            hdul.flush(output_verify=output_verify)
    if changed:
        stale_tail_start(path, trim=True)
    return changed


def stale_tail_start(path: str, trim: bool = False) -> int | None:
    """Find or cut off bytes left after HDU 0 by a shorter rewrite.

    When astropy updates a file in place and the header gets shorter, it
    does not shorten the file, so the old last 2880-byte block stays at the
    end and the file no longer opens. HDU 0 needs its header blocks plus its
    data padded to 2880 bytes. Anything after that which does not start a
    real extension (``XTENSION=``) is stale. An extension is never cut.

    Parameters
    ----------
    path : str
        Path to the FITS file.
    trim : bool, optional
        If True, cut the file at the end of HDU 0 when the tail is stale.

    Returns
    -------
    expected_length : int or None
        The length HDU 0 needs, when the file has a stale tail; None when
        the file is the right length or the tail starts an extension.
    """
    block = 2880
    header = fits.Header.fromfile(path)
    header_length = len(header.tostring())
    axes = [int(header[f"NAXIS{index}"]) for index in range(1, int(header.get("NAXIS", 0)) + 1)]
    data_length = abs(int(header.get("BITPIX", 8))) // 8 * int(np.prod(axes)) if axes else 0
    expected_length = header_length + -(-data_length // block) * block
    if os.path.getsize(path) <= expected_length:
        return None
    with open(path, "rb") as file:
        file.seek(expected_length)
        if file.read(9) == b"XTENSION=":
            return None
    if trim:
        library_files.truncate_file(path, expected_length)
    return expected_length


def write_image(path: str, data: np.ndarray, header: fits.Header | None = None) -> None:
    """Write a 2D image to a new scratch FITS file, with pixels in HDU 0.

    For a file in the library use `write_library_image`.

    Every reader in this module finds the pixels in HDU 0 (or HDU 1 when
    HDU 0 is empty), so writing to HDU 0 is always read back correctly.

    Parameters
    ----------
    path : str
        Where to write the file. An existing file is replaced.
    data : numpy.ndarray
        The pixel array to store.
    header : astropy.io.fits.Header, optional
        Keywords to store with the image.
    """
    fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)


def write_library_image(path: str, data: np.ndarray, header: fits.Header | None = None) -> None:
    """Write an image into the library, as `write_image` does for scratch.

    Parameters
    ----------
    path : str
        Where to write the file. An existing file is replaced.
    data : numpy.ndarray
        The pixel array to store.
    header : astropy.io.fits.Header, optional
        Keywords to store with the image.

    Notes
    -----
    Raises `LibraryInUseError` if another program holds the library.
    """
    library_files.write_fits(fits.PrimaryHDU(data=data, header=header), path, overwrite=True)


def frame_dimensions(path: str) -> tuple[int, int] | None:
    """Find the width and height of the image from its header.

    Parameters
    ----------
    path : str
        Path to the FITS file.

    Returns
    -------
    dimensions : tuple[int, int] or None
        The width and height of the image as (NAXIS1, NAXIS2). Returns
        None if the header cannot be read or is missing these values.
    """
    try:
        header = read_header(path)
        return (int(header["NAXIS1"]), int(header["NAXIS2"]))
    except FITS_READ_ERRORS as read_error:
        logger.debug("Could not read dimensions of %s: %s", path, read_error)
        return None


def frame_uses_color_filter_array(path: str) -> bool | None:
    """Check if the image was taken with a color camera.

    A color camera uses a Bayer pattern (a specific arrangement of red,
    green, and blue filters) on its sensor. The FITS header usually
    indicates this with a 'BAYERPAT' keyword. If this keyword is missing,
    the image is assumed to be from a monochrome (black-and-white) camera.

    Parameters
    ----------
    path : str
        Path to the FITS file.

    Returns
    -------
    uses_color_filter_array : bool or None
        True if the image uses a color filter array. False if it does
        not. Returns None if the header cannot be read.
    """
    try:
        header = read_header(path)
    except FITS_READ_ERRORS as read_error:
        logger.debug("Could not read header of %s for CFA detection: %s", path, read_error)
        return None
    bayer_pattern = header.get("BAYERPAT")
    return bool(bayer_pattern is not None and str(bayer_pattern).strip())


def select_dominant_frame_dimensions(frame_paths: list[str]) -> tuple[set[str], tuple[int, int] | None]:
    """Filter a list of frames to keep only the most common image size.

    Image processing tools like Siril require all images in a sequence
    to have the exact same dimensions. A few images with different sizes
    will cause the entire processing step to fail. This function finds
    the most common image size (width and height) in a list and returns
    only the files that match it.

    Parameters
    ----------
    frame_paths : list[str]
        A list of paths to FITS files.

    Returns
    -------
    kept_paths : set[str]
        A set of file paths that match the most common dimensions.
        Files that cannot be read are also kept.
    dominant_dimensions : tuple[int, int] or None
        The most common (width, height) pair, or None if no files
        could be read.
    """
    paths_by_dimensions: dict[tuple[int, int], list[str]] = {}
    unreadable_paths: list[str] = []
    for frame_path in frame_paths:
        dimensions = frame_dimensions(frame_path)
        if dimensions is None:
            unreadable_paths.append(frame_path)
            continue
        paths_by_dimensions.setdefault(dimensions, []).append(frame_path)

    if not paths_by_dimensions:
        return set(frame_paths), None

    dominant_dimensions = max(
        paths_by_dimensions,
        key=lambda dimensions: (
            len(paths_by_dimensions[dimensions]),
            dimensions[0] * dimensions[1],
        ),
    )
    return set(paths_by_dimensions[dominant_dimensions]) | set(unreadable_paths), dominant_dimensions


def collapse_to_2d(data: np.ndarray) -> np.ndarray:
    """Combine a multi-channel image into a single flat image.

    Color images often have a third dimension representing the color
    channels (like Red, Green, Blue). This function takes a 3D image
    and averages the color channels together to create a flat 2D image.
    If the image is already 2D, it is returned without changes.

    Parameters
    ----------
    data : numpy.ndarray
        The input image array, which can be 2D or 3D.

    Returns
    -------
    collapsed : numpy.ndarray
        The 2D image array.
    """
    if data.ndim != 3:
        return data
    if data.shape[0] in (1, 3, 4):
        return np.mean(data, axis=0)
    return np.mean(data, axis=-1)


def header_card_is_true(value: object) -> bool:
    """Read a FITS logical card, written as a logical or as text.

    Parameters
    ----------
    value : `object`
        The card's value, as `astropy.io.fits.Header` returns it.

    Returns
    -------
    is_true : `bool`
        `True` for a logical true, a nonzero number, or the text ``T``,
        ``TRUE`` or ``1`` (any letter case, spaces ignored). `False` for
        anything else, including the text ``F``, ``FALSE`` and ``0``, which
        plain `bool` would read as true.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value != 0
    if isinstance(value, str):
        return value.strip().upper() in _TRUE_TEXT
    return False


def header_is_plate_solved(header: fits.Header) -> bool:
    """Say whether a header's sky map came from a plate solve.

    A header can hold sky-map keywords that are only the position the mount
    was told to point at. Those are not a solution: a star placed with them
    can sit tens of pixels from where it really is.

    Parameters
    ----------
    header : `astropy.io.fits.Header`
        The first header of a FITS file.

    Returns
    -------
    is_solved : `bool`
        `True` when the header has both sky axes (``CTYPE``, ``CRVAL`` and
        ``CRPIX`` of axes 1 and 2) and either carries `PLATE_SOLVED_KEYWORD`
        as true (`header_card_is_true`) or holds SIP distortion terms
        (``A_ORDER``), which a solver fits and a pointing guess does not
        have. The SIP test recognizes files solved before the card was
        written.
    """
    if not all(key in header for key in _SKY_AXIS_KEYWORDS):
        return False
    return header_card_is_true(header.get(PLATE_SOLVED_KEYWORD, False)) or "A_ORDER" in header


def write_table_file(
    handle: Any, columns: dict[str, np.ndarray], header_cards: dict[str, Any], extension_name: str
) -> None:
    """Write a FITS file with one table extension of 64-bit float columns.

    The primary block holds no pixels, only the given header cards. The
    table holds one row per value.

    Parameters
    ----------
    handle : file object
        An open binary file to write into.
    columns : `dict` [`str`, `numpy.ndarray`]
        The columns, by name, all the same length.
    header_cards : `dict` [`str`, `Any`]
        Cards for the primary header.
    extension_name : `str`
        The table's ``EXTNAME``.
    """
    primary = fits.PrimaryHDU()
    for key, value in header_cards.items():
        primary.header[key] = value
    table = fits.BinTableHDU.from_columns(
        [
            fits.Column(name=name, format="D", array=np.asarray(values, dtype=np.float64))
            for name, values in columns.items()
        ],
        name=extension_name,
    )
    fits.HDUList([primary, table]).writeto(handle)


def read_table_file(path: str, extension_name: str) -> tuple[fits.Header, dict[str, np.ndarray]]:
    """Read the primary header and the columns of one table extension.

    The file is read whole (no memory mapping) and closed before returning.

    Parameters
    ----------
    path : `str`
        The FITS file.
    extension_name : `str`
        The table's ``EXTNAME``.

    Returns
    -------
    header : `astropy.io.fits.Header`
        A copy of the primary header.
    columns : `dict` [`str`, `numpy.ndarray`]
        Each column as native 64-bit floats. Empty when the file has no
        such table.
    """
    with fits.open(path, memmap=False) as hdul:
        header = hdul[0].header.copy()
        if extension_name not in hdul:
            return header, {}
        data = hdul[extension_name].data
        names = list(hdul[extension_name].columns.names)
        if data is None:
            return header, {name: np.zeros(0, dtype=np.float64) for name in names}
        return header, {name: np.array(data[name], dtype=np.float64) for name in names}
