"""Find which way a raw frame faces against its stack's registration grid.

A solved stack's sky map is first moved back to the registration grid: the
stack as Siril lined it up with its reference frame, before the stacking
step turned it so north is near the top (``QTURN``, undone with
`registration_grid_header`). A raw frame need not face the same way as that
grid. A frame taken on the other side of a meridian flip is upside down from
the reference frame. So a frame's own turn comes from the transform Siril
saved for it in the stack's registration record (see
`registration_record.py`). A frame the record does not hold (no record, or
Siril left it out) is turned half a turn when its ``PIERSIDE`` differs from
the reference frame's, and not at all otherwise.

Asteroid detection and photometry both use these helpers to put a stack's
plate solution on a raw frame that has none of its own.
"""

import logging
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.quarter_turn_wcs import registration_grid_header, turn_wcs
from astrometricslib.pipelines.shared.registration_record import (
    HOMOGRAPHY_LENGTH,
    RegistrationRecord,
    read_registration_record,
)

logger = logging.getLogger(__name__)

# The two sides of the pier a mount reports in ``PIERSIDE``.
_PIER_SIDES = ("EAST", "WEST")


@dataclass(frozen=True)
class StackOrientation:
    """What a run needs to point each raw frame the right way round.

    Attributes
    ----------
    registration_wcs : `astropy.wcs.WCS`
        The stack's sky map on the registration grid (before the north-up
        turn), which faces the same way as the registration reference frame.
    record : `RegistrationRecord` or `None`
        The stack's registration record, or `None` when it has no usable
        imaging record.
    reference_pier_side : `str` or `None`
        ``EAST`` or ``WEST`` for the registration reference frame, or `None`
        when it is not known.
    """

    registration_wcs: WCS
    record: RegistrationRecord | None
    reference_pier_side: str | None

    def homography_for(self, frame_path: str) -> tuple[float, ...] | None:
        """Give the transform Siril saved for one raw frame.

        Paths are compared as real paths first, then by file name when the
        name is unique in the record.

        Parameters
        ----------
        frame_path : `str`
            The raw frame.

        Returns
        -------
        homography : `tuple` [`float`] or `None`
            The nine numbers of the transform that moves the frame onto the
            reference frame, or `None` when there is no record, the record
            does not hold the frame, or Siril left it out of the stack.
        """
        if self.record is None:
            return None
        paths = self.record.light_paths
        real = os.path.realpath(frame_path)
        positions = [index for index, path in enumerate(paths) if os.path.realpath(path) == real]
        if not positions:
            name = os.path.basename(frame_path)
            matches = [index for index, path in enumerate(paths) if os.path.basename(path) == name]
            positions = matches if len(matches) == 1 else []
        if not positions or not self.record.included[positions[0]]:
            return None
        return self.record.homographies[positions[0]]


def pier_side(header: Mapping[str, Any]) -> str | None:
    """Read the side of the pier from a header.

    Parameters
    ----------
    header : `astropy.io.fits.Header` or `Mapping`
        A frame's header.

    Returns
    -------
    side : `str` or `None`
        ``EAST`` or ``WEST``, or `None` when the card is missing or says
        something else.
    """
    side = str(header.get("PIERSIDE", "")).strip().upper()
    return side if side in _PIER_SIDES else None


def read_stack_orientation(stacked_image_path: str, stack_header: fits.Header) -> StackOrientation | None:
    """Collect the stack's registration-grid sky map and registration facts.

    The reference frame's side of the pier is read from the reference frame
    named in the record. When that file cannot be read, the stack's own
    ``PIERSIDE`` card is used: Siril copies the reference frame's header
    cards into the stack.

    Parameters
    ----------
    stacked_image_path : `str`
        The stack.
    stack_header : `astropy.io.fits.Header`
        The stack's first header.

    Returns
    -------
    orientation : `StackOrientation` or `None`
        `None` when the stack has no sky map.
    """
    registration_wcs = celestial_wcs(registration_grid_header(stack_header))
    if registration_wcs is None:
        return None
    record = read_registration_record(stacked_image_path)
    if record is not None and record.is_spectral:
        record = None
    reference_side = None
    if record is not None and record.reference_frame:
        try:
            reference_side = pier_side(read_header(record.reference_frame, first_hdu_only=True))
        except FITS_READ_ERRORS as error:
            logger.debug("Could not read the reference frame %s: %s", record.reference_frame, error)
    if reference_side is None:
        reference_side = pier_side(stack_header)
    return StackOrientation(registration_wcs, record, reference_side)


def frame_to_reference_matrix(
    homography: Sequence[float], frame_width_px: float, frame_height_px: float
) -> np.ndarray | None:
    """Give how a step on a raw frame moves on the reference frame.

    Siril counts x along the columns and y up from the last row
    (``y = height - 1 - row``), while a FITS pixel counts y down the rows, so
    the y axis is flipped on both sides of the transform. The transform may
    be a homography, so its local slope is taken at the frame's center.

    Parameters
    ----------
    homography : `Sequence` [`float`]
        The nine numbers of the transform, in row order.
    frame_width_px, frame_height_px : `float`
        The size of the raw frame.

    Returns
    -------
    matrix : `numpy.ndarray` or `None`
        The 2 x 2 matrix that turns a step (dx, dy) in FITS pixels on the
        frame into a step on the reference frame, or `None` when the
        transform cannot be used at the center.
    """
    if len(homography) != HOMOGRAPHY_LENGTH:
        return None
    h = np.asarray(homography, dtype=float).reshape(3, 3)
    # The center is the same point in both conventions.
    center = np.array([(frame_width_px - 1.0) / 2.0, (frame_height_px - 1.0) / 2.0, 1.0])
    moved = h @ center
    if not math.isfinite(moved[2]) or math.isclose(moved[2], 0.0, abs_tol=1e-12):
        return None
    u, v = moved[0] / moved[2], moved[1] / moved[2]
    siril_slope = (
        np.array([
            [h[0, 0] - u * h[2, 0], h[0, 1] - u * h[2, 1]],
            [h[1, 0] - v * h[2, 0], h[1, 1] - v * h[2, 1]],
        ])
        / moved[2]
    )
    flip = np.diag([1.0, -1.0])
    matrix = flip @ siril_slope @ flip
    if not np.all(np.isfinite(matrix)) or math.isclose(np.linalg.det(matrix), 0.0, abs_tol=1e-12):
        return None
    return matrix


def _frame_wcs_from_homography(
    orientation: StackOrientation, homography: Sequence[float], frame_width_px: int, frame_height_px: int
) -> WCS | None:
    """Build a frame's sky map from its transform in the registration record.

    The frame's center is carried onto the reference frame by the transform,
    then onto the trimmed registration grid (minus the record's trim), where
    the stack's sky map gives its sky position. The frame's turn and scale
    come from the transform's local slope at the center. The map is linear:
    the stack's lens-distortion (SIP) terms are left out.

    Parameters
    ----------
    orientation : `StackOrientation`
        The stack's registration facts; its record is not `None`.
    homography : `Sequence` [`float`]
        The frame's transform onto the reference frame.
    frame_width_px, frame_height_px : `int`
        The size of the raw frame. The reference frame is taken to be the
        same size, as `position_mapping.frame_to_stack` does.

    Returns
    -------
    frame_wcs : `astropy.wcs.WCS` or `None`
        The frame's sky map, or `None` when the transform cannot be used.
    """
    matrix = frame_to_reference_matrix(homography, float(frame_width_px), float(frame_height_px))
    if matrix is None or orientation.record is None:
        return None
    h = np.asarray(homography, dtype=float).reshape(3, 3)
    center_x, center_y = (frame_width_px - 1.0) / 2.0, (frame_height_px - 1.0) / 2.0
    moved = h @ np.array([center_x, frame_height_px - 1.0 - center_y, 1.0])
    reference_column = moved[0] / moved[2]
    reference_row = frame_height_px - 1.0 - moved[1] / moved[2]
    crop_columns, crop_rows = orientation.record.crop_offset
    grid_x, grid_y = reference_column - crop_columns, reference_row - crop_rows
    registration_wcs = orientation.registration_wcs
    center_ra, center_dec = registration_wcs.pixel_to_world_values(grid_x, grid_y)

    frame_wcs = WCS(naxis=2)
    frame_wcs.wcs.ctype = list(registration_wcs.wcs.ctype)
    frame_wcs.wcs.cunit = list(registration_wcs.wcs.cunit)
    frame_wcs.wcs.crval = [float(center_ra), float(center_dec)]
    frame_wcs.wcs.crpix = [center_x + 1.0, center_y + 1.0]
    frame_wcs.wcs.cd = registration_wcs.pixel_scale_matrix @ matrix
    frame_wcs.wcs.set()
    return frame_wcs


def orient_stack_wcs_to_frame(
    orientation: StackOrientation, frame_path: str, frame_header: Mapping[str, Any] | None
) -> WCS:
    """Put a stack's plate solution on a raw frame, turned the frame's way.

    With the frame's transform in the registration record, the map is built
    from it (`_frame_wcs_from_homography`). Without one, a frame whose
    ``PIERSIDE`` differs from the reference frame's gets the stack's map
    turned half a turn on the frame's own grid; any other frame gets the
    stack's map as it is. Without a transform, the frame is taken to point
    where the reference frame did, a few pixels off at most for a guided
    session.

    Parameters
    ----------
    orientation : `StackOrientation`
        The stack's registration-grid sky map and registration facts.
    frame_path : `str`
        The raw frame.
    frame_header : `astropy.io.fits.Header` or `Mapping` or `None`
        The frame's header, which gives its size and side of the pier.
        Without one the stack's map is given back as it is.

    Returns
    -------
    frame_wcs : `astropy.wcs.WCS`
        The sky map for the frame.
    """
    registration_wcs = orientation.registration_wcs
    if frame_header is None:
        return registration_wcs
    try:
        width_px = int(frame_header.get("NAXIS1") or 0)
        height_px = int(frame_header.get("NAXIS2") or 0)
    except TypeError, ValueError:
        width_px = height_px = 0
    homography = orientation.homography_for(frame_path)
    if homography is not None and width_px and height_px:
        frame_wcs = _frame_wcs_from_homography(orientation, homography, width_px, height_px)
        if frame_wcs is not None:
            return frame_wcs
    frame_side = pier_side(frame_header)
    reference_side = orientation.reference_pier_side
    flipped = None not in (frame_side, reference_side) and frame_side != reference_side
    if flipped and width_px and height_px:
        logger.info(
            "Frame %s is on the %s side of the pier and the stack's reference frame on the %s side; "
            "turning the stack's plate solution half a turn for it.",
            os.path.basename(frame_path),
            frame_side,
            reference_side,
        )
        return turn_wcs(registration_wcs, 180, width_px, height_px)
    return registration_wcs
