"""Turns a stack's sky map by quarter turns, and takes a saved turn back.

The stacking step turns a finished stack by a multiple of 90 degrees so that
north is near the top (see `pipelines.stacking.post_processing.quarter_turn`),
and writes the degrees into the header card `QUARTER_TURN_KEYWORD`. The sky
map in that header fits the turned picture.

Other steps compare the stack's sky map with pictures that were never turned:
the stack as Siril registered it, and the spectral stack of the same setup,
which borrows the imaging stack's plate solution. Those steps call
`registration_grid_header` or `registration_grid_wcs` first, which move the
sky map back to the unturned grid. A quarter turn only moves pixels, so the
sky map, its distortion terms (SIP) included, turns back exactly.
"""

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS, Sip

from astrometricslib._internal.drivers.fits_access import header_is_plate_solved
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.session_identification import put_wcs_in_header

__all__ = [
    "QUARTER_TURN_KEYWORD",
    "read_quarter_turn",
    "registration_grid_header",
    "registration_grid_wcs",
    "turn_wcs",
]

# The header card that holds the degrees a stack was turned.
QUARTER_TURN_KEYWORD = "QTURN"


def read_quarter_turn(header: fits.Header) -> int | None:
    """Read how far a stack was turned from its header.

    Parameters
    ----------
    header : `astropy.io.fits.Header`
        The first header of the stack.

    Returns
    -------
    degrees : `int` or `None`
        0, 90, 180 or 270, or `None` when the step has not run on this stack.
    """
    value = header.get(QUARTER_TURN_KEYWORD)
    if value is None:
        return None
    try:
        return int(value) % 360
    except TypeError, ValueError:
        return None


def _turn_sip_once(sip: Sip | None, new_crpix: np.ndarray) -> Sip | None:
    """Turn a distortion polynomial by one counterclockwise quarter turn.

    A quarter turn sends the offsets from the reference pixel (u, v) to
    (v, -u). The first-axis polynomial then becomes the second-axis one with
    its arguments exchanged, and the other way round, with a sign change, so
    the result is exact.

    Parameters
    ----------
    sip : `astropy.wcs.Sip` or `None`
        The polynomial, or `None`.
    new_crpix : `numpy.ndarray`
        The reference pixel after the turn, counted from 1.

    Returns
    -------
    turned : `astropy.wcs.Sip` or `None`
        The turned polynomial.
    """
    if sip is None:
        return None

    def square(array: np.ndarray | None, size: int) -> np.ndarray | None:
        """Pad a coefficient table with zeros to size by size.

        Parameters
        ----------
        array : `numpy.ndarray` or `None`
            The table.
        size : `int`
            The side length wanted.

        Returns
        -------
        padded : `numpy.ndarray` or `None`
            The padded table, or `None` when there was none.
        """
        if array is None:
            return None
        padded = np.zeros((size, size))
        padded[: array.shape[0], : array.shape[1]] = array
        return padded

    def turned_pair(first: np.ndarray | None, second: np.ndarray | None) -> tuple:
        """Give the turned pair of tables.

        Parameters
        ----------
        first, second : `numpy.ndarray` or `None`
            The tables of the first and second axis.

        Returns
        -------
        pair : `tuple`
            The new first-axis and second-axis tables.
        """
        if first is None or second is None:
            return None, None
        signs = np.array([(-1.0) ** power for power in range(first.shape[0])])[:, None]
        return (second * signs).T, -(first * signs).T

    size = max(
        table.shape[0]
        for table in (sip.a, sip.b, sip.ap, sip.bp)
        if table is not None and getattr(table, "size", 0)
    )
    a_table, b_table = turned_pair(square(sip.a, size), square(sip.b, size))
    ap_table, bp_table = turned_pair(square(sip.ap, size), square(sip.bp, size))
    return Sip(a_table, b_table, ap_table, bp_table, new_crpix)


def _turn_wcs_once(wcs: WCS, width: int) -> WCS:
    """Turn a sky map by one counterclockwise quarter turn of its image.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The sky map of the image before the turn.
    width : `int`
        The width of the image before the turn, in pixels.

    Returns
    -------
    turned : `astropy.wcs.WCS`
        The sky map of the image after the turn.
    """
    turned = wcs.deepcopy()
    # The pixel (x, y), counted from 0, goes to (y, width - 1 - x).
    old_x, old_y = wcs.wcs.crpix[0] - 1.0, wcs.wcs.crpix[1] - 1.0
    turned.wcs.crpix = [old_y + 1.0, width - 1.0 - old_x + 1.0]
    rotation_transposed = np.array([[0.0, -1.0], [1.0, 0.0]])
    if wcs.wcs.has_cd():
        turned.wcs.cd = np.asarray(wcs.wcs.cd) @ rotation_transposed
    else:
        turned.wcs.pc = np.asarray(wcs.wcs.get_pc()) @ rotation_transposed
    turned.sip = _turn_sip_once(wcs.sip, np.array(turned.wcs.crpix))
    return turned


def turn_wcs(wcs: WCS, degrees: int, width: int, height: int) -> WCS:
    """Turn a sky map with its image by a multiple of 90 degrees.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The celestial sky map of the image before the turn.
    degrees : `int`
        0, 90, 180 or 270, counterclockwise on the screen with the first row
        at the top (the direction of `numpy.rot90`).
    width, height : `int`
        The size of the image before the turn.

    Returns
    -------
    turned : `astropy.wcs.WCS`
        The sky map of the turned image. A pixel of the turned image has the
        sky position that the pixel it came from had.
    """
    turned = wcs
    for _ in range((degrees // 90) % 4):
        turned = _turn_wcs_once(turned, width)
        width, height = height, width
    return turned


def registration_grid_wcs(wcs: WCS, degrees: int, turned_width: int, turned_height: int) -> WCS:
    """Give the sky map of a turned stack as it was before the turn.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The celestial sky map of the saved (turned) stack.
    degrees : `int`
        The turn that was applied to the saved stack.
    turned_width, turned_height : `int`
        The size of the saved (turned) stack.

    Returns
    -------
    original : `astropy.wcs.WCS`
        The sky map on the stack as Siril registered it.
    """
    return turn_wcs(wcs, -degrees % 360, turned_width, turned_height)


def registration_grid_header(header: fits.Header) -> fits.Header:
    """Give a stack's header with its sky map moved back before the turn.

    A header of a stack that was not turned, or that has no sky map, is given
    back as it is.

    Parameters
    ----------
    header : `astropy.io.fits.Header`
        The header of the saved stack.

    Returns
    -------
    registered : `astropy.io.fits.Header`
        A copy whose sky map matches `read_stack_plane`'s image.
    """
    degrees = read_quarter_turn(header) or 0
    if not degrees:
        return header
    wcs = celestial_wcs(header)
    if wcs is None:
        return header
    try:
        original = registration_grid_wcs(wcs, degrees, int(header["NAXIS1"]), int(header["NAXIS2"]))
    except ValueError, KeyError:
        return header
    registered = header.copy()
    put_wcs_in_header(registered, original, mark_plate_solved=header_is_plate_solved(header))
    return registered
