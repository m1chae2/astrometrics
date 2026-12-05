"""Figure out where each individual picture was pointing.

We combine the very accurate rotation and scale information from the final
stacked image with the slightly-less-accurate pointing information saved by
the telescope in each individual picture's header. A raw picture has no plate
solution of its own, so this is close enough for finding moving objects once
`pipeline.py` has corrected the pointing against the stack's stars.

The rotation and scale come from the stack's sky map on the registration
grid: the stack as Siril lined it up with its reference frame, before the
stacking step turned it so north is near the top (``QTURN``, undone with
`registration_grid_header`). A raw picture need not face the same way as
that grid. A picture taken on the other side of a meridian flip is upside
down from the reference frame. So each picture's own turn comes from the
transform Siril saved for it in the stack's registration record and, for a
stack of exposure groups, the turn that lined its group up with the combined
stack. A picture the record does not hold (no record, or Siril left it out),
or whose group cannot be told, is turned half a turn when its ``PIERSIDE``
differs from the reference frame's, and not at all otherwise. The stack's
registration facts and the turn come from
`pipelines/shared/frame_orientation.py`, which photometry uses too.
"""

import logging

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.shared.frame_orientation import FrameTransform, pier_side

logger = logging.getLogger(__name__)


def estimate_frame_wcs_from_mount_pointing(
    registration_wcs: WCS,
    frame_fits_header: fits.Header,
    frame_transform: FrameTransform | None = None,
    reference_pier_side: str | None = None,
) -> WCS | None:
    """Calculate how pixels map to the sky for one specific picture.

    This takes the rotation and scale from the stack on its registration
    grid, turns them the way this picture faces against the reference
    frame, and centers the view on where the telescope said it was pointing
    when it took this specific picture.

    Parameters
    ----------
    registration_wcs : `astropy.wcs.WCS`
        The stack's solved sky map on the registration grid, before any
        north-up turn (see `registration_grid_header`). A stack that was
        never turned uses its own sky map.
    frame_fits_header : `astropy.io.fits.Header`
        The data header loaded from this specific picture's file.
    frame_transform : `FrameTransform`, optional
        The picture's move onto the registration grid: the transform Siril
        saved for it and its exposure group's alignment
        (`StackOrientation.transform_for`). When given, the picture's turn
        (and any small rotation) comes from it.
    reference_pier_side : `str`, optional
        ``EAST`` or ``WEST`` for the registration reference frame. Used only
        without a transform: a picture from the other side of the pier is
        turned half a turn.

    Returns
    -------
    frame_wcs : `astropy.wcs.WCS` or `None`
        The sky-mapping for this specific picture, or None if the picture
        is missing necessary location data.
    """
    right_ascension_deg = frame_fits_header.get("RA")
    declination_deg = frame_fits_header.get("DEC")
    if right_ascension_deg is None or declination_deg is None:
        logger.warning("Frame FITS header is missing RA/DEC keywords; cannot estimate its WCS.")
        return None

    frame_width_px = frame_fits_header.get("NAXIS1")
    frame_height_px = frame_fits_header.get("NAXIS2")
    if not frame_width_px or not frame_height_px:
        logger.warning("Frame FITS header is missing NAXIS1/NAXIS2; cannot estimate its WCS.")
        return None

    try:
        right_ascension_deg = float(right_ascension_deg)
        declination_deg = float(declination_deg)
    except TypeError, ValueError:
        logger.warning(
            "Frame FITS header's RA/DEC values are not numeric (RA=%r, DEC=%r); cannot estimate its WCS.",
            right_ascension_deg,
            declination_deg,
        )
        return None

    frame_to_reference = None
    if frame_transform is not None:
        frame_to_reference = frame_transform.matrix_at_center(int(frame_width_px), int(frame_height_px))
    if frame_to_reference is None:
        frame_side = pier_side(frame_fits_header)
        flipped = None not in (frame_side, reference_pier_side) and frame_side != reference_pier_side
        frame_to_reference = -np.eye(2) if flipped else np.eye(2)

    frame_wcs = WCS(naxis=2)
    frame_wcs.wcs.ctype = list(registration_wcs.wcs.ctype)
    frame_wcs.wcs.cunit = list(registration_wcs.wcs.cunit)
    frame_wcs.wcs.crval = [right_ascension_deg, declination_deg]
    frame_wcs.wcs.crpix = [frame_width_px / 2.0, frame_height_px / 2.0]
    frame_wcs.wcs.cd = registration_wcs.pixel_scale_matrix @ frame_to_reference
    frame_wcs.wcs.set()
    return frame_wcs
