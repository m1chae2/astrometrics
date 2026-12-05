"""Turning a target's RA/Dec into a plate-solve center hint.

`astrometricslib.utilities.coordinate_parsing.parse_coordinate_string` raises
on an empty string or a malformed value, but parses the "0h 0m 0s" / "0d 0m
0s" placeholder a target starts with before it has ever been plate solved
just fine, as a literal (0.0, 0.0) -- so that case has to be checked for
explicitly. Astrometry (resolving its own plate-solve center hint),
photometry (twice: seeding a session with an astrometry lookup, and solving
a session's WCS for cross-session star matching), and spectroscopy (seeding
session star identification) all want the same fallback for either case:
pass no hint and let plate solving fall back to a blind solve, rather than
fail outright, or silently center on RA=0/Dec=0. This keeps that fallback in
one place instead of four.

Photometry borrows the same solved stack's plate solution for a raw frame
that has none, put on the frame through its registration transform
(`resolve_solved_stack_frame_wcs`).

It also finds the plate solution a spectral stack is read with
(`resolve_spectral_stack_solution`). Astrometry is the core layer, so
spectroscopy never solves a field itself: it borrows the solution of the
target's solved imaging stack of the same camera and optic, or uses the
spectral stack's own solution when astrometry has solved that stack.
"""

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from astropy.wcs import WCS

from astrometricslib._internal.drivers.fits_access import header_is_plate_solved, read_header
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.pipelines.shared.analysis_context import KnownTarget
from astrometricslib.pipelines.shared.frame_orientation import (
    orient_stack_wcs_to_frame,
    read_stack_orientation,
)
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.quarter_turn_wcs import registration_grid_header
from astrometricslib.pipelines.shared.stack_entries import imaging_stacks_of, newest_stack_path
from astrometricslib.utilities.coordinate_parsing import parse_coordinate_string

logger = logging.getLogger(__name__)


def resolve_center_hint(ra: str, dec: str) -> tuple[float | None, float | None]:
    """Parse an RA/Dec string pair into a plate-solve center hint.

    Parameters
    ----------
    ra : `str`
        Right ascension, in any format `parse_coordinate_string` accepts.
    dec : `str`
        Declination, in any format `parse_coordinate_string` accepts.

    Returns
    -------
    center_ra : `float` or `None`
        The right ascension in decimal degrees, or `None` if it could not
        be parsed, or was the never-plate-solved placeholder -- the caller
        should blind solve instead.
    center_dec : `float` or `None`
        The declination in decimal degrees, or `None` under the same
        condition as `center_ra`.
    """
    try:
        center_ra = parse_coordinate_string(str(ra), is_ra=True)
        center_dec = parse_coordinate_string(str(dec), is_ra=False)
    except InvalidArgumentError as exc:
        logger.debug("Falling back to blind solve, could not parse RA/Dec: %s", exc)
        return None, None
    # 0h0m0s/0d0m0s parses without error as a literal (0.0, 0.0); it is
    # almost certainly the placeholder, not an actual pointing at that
    # coordinate.
    if center_ra == 0.0 and center_dec == 0.0:  # ruff: ignore[float-equality-comparison] -- 0.0 placeholder sentinel, not measured
        return None, None
    return center_ra, center_dec


def resolve_target_center_hint(target: Any) -> tuple[float | None, float | None]:
    """Parse a target's RA/Dec into a plate-solve center hint.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target to read `ra`/`dec` from.

    Returns
    -------
    center_ra : `float` or `None`
        The target's right ascension in decimal degrees, or `None` if it
        could not be parsed -- the caller should blind solve instead.
    center_dec : `float` or `None`
        The target's declination in decimal degrees, or `None` under the
        same condition as `center_ra`.
    """
    return resolve_center_hint(target.ra, target.dec)


def resolve_known_target(target: Any) -> KnownTarget | None:
    """Read what a target record says about the object, without SIMBAD.

    The record helps only when it has a SIMBAD type and a position that is
    the object's own. A position taken from a solved image's centre
    (`position_unverified`) is where the camera looked, not where the object
    is, so it is not used.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target to read.

    Returns
    -------
    known_target : `KnownTarget` or `None`
        The record's type, position and size, or `None` when the record
        cannot stand in for SIMBAD.
    """
    if not target.simbad_object_type or target.position_unverified:
        return None
    center_ra, center_dec = resolve_target_center_hint(target)
    if center_ra is None or center_dec is None:
        return None
    return KnownTarget(
        object_type=str(target.simbad_object_type).strip(),
        ra_deg=center_ra,
        dec_deg=center_dec,
        major_axis_arcmin=target.major_axis_arcmin,
    )


def _find_matching_solved_stack(target: Any, spectral_stack_path: str) -> tuple[str, Any] | None:
    """Find the target's solved stack from the spectral stack's setup.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target whose standard stacks are searched.
    spectral_stack_path : `str`
        The spectral stack that needs a solved reference. Its ``INSTRUME``
        and ``FOCALLEN`` header entries say which camera and telescope
        took it.

    Returns
    -------
    match : `tuple` [`str`, `astropy.io.fits.Header`] or `None`
        The solved stack's path and header, or `None` when the target has
        no plate-solved stack from the same camera and telescope. A stack
        counts as solved only when `header_is_plate_solved` says so: a sky
        map written from the mount's pointing does not.
    """
    try:
        spectral_header = read_header(spectral_stack_path)
    except OSError:
        return None
    spectral_camera = spectral_header.get("INSTRUME")
    spectral_focal_length = spectral_header.get("FOCALLEN")
    if not spectral_camera or spectral_focal_length is None:
        return None

    candidate_paths = [newest_stack_path(target, spectral=False)] + [
        configuration.stacked_image for configuration in imaging_stacks_of(target)
    ]
    for candidate_path in dict.fromkeys(path for path in candidate_paths if path):
        if not os.path.exists(candidate_path):
            continue
        try:
            header = read_header(candidate_path)
        except OSError:
            continue
        same_setup = (
            header.get("INSTRUME") == spectral_camera
            and header.get("FOCALLEN") is not None
            and float(header["FOCALLEN"]) == float(spectral_focal_length)  # ruff: ignore[float-equality-comparison] -- a focal length copied from the same setup, not a measurement
        )
        # Only a real plate solution counts: a sky map that is only the
        # mount's pointing (no "plate solved" card and no SIP terms) can sit
        # a minute of arc or more from the truth.
        if not same_setup or not header_is_plate_solved(header):
            continue
        return candidate_path, header
    return None


def resolve_solved_stack_wcs(target: Any, spectral_stack_path: str) -> WCS | None:
    """Read the plate solution of the target's solved stack for this setup.

    A spectral stack has no plate solution of its own, but the target's
    solved standard stack, taken with the same camera and telescope, does.
    The stacking step turns a solved imaging stack by a quarter turn so that
    north is near the top (header card ``QTURN``), and never turns a
    spectral stack. The solution is therefore moved back to the unturned
    grid first (`registration_grid_header`). The two stacks then show the
    same stars a few pixels apart, so this solution (shifted by that offset)
    says where any sky position falls in the spectral stack, or in a raw
    frame of the same setup.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target whose standard stacks are searched.
    spectral_stack_path : `str`
        The spectral stack that needs the solution.

    Returns
    -------
    wcs : `astropy.wcs.WCS` or `None`
        The solved stack's celestial WCS on the unturned grid, or `None`
        when there is no matching solved stack.
    """
    match = _find_matching_solved_stack(target, spectral_stack_path)
    if match is None:
        return None
    _candidate_path, header = match
    return celestial_wcs(registration_grid_header(header))


def resolve_solved_stack_frame_wcs(
    target: Any, frame_path: str, frame_header: Mapping[str, Any] | None
) -> WCS | None:
    """Borrow the solved stack's plate solution for one raw frame.

    The solution comes from the target's solved stack of the frame's camera
    and focal length, moved back to the unturned registration grid (as in
    `resolve_solved_stack_wcs`). The registration grid faces the way the
    stack's reference frame did, and a raw frame from the other side of a
    meridian flip is upside down from it. So the solution is then put on the
    frame (`frame_orientation.orient_stack_wcs_to_frame`): composed from the
    frame's transform in the stack's registration record and, for a stack of
    exposure groups, its group's alignment onto the combined stack; else
    turned half a turn when the frame's ``PIERSIDE`` differs from the
    reference frame's.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target whose standard stacks are searched.
    frame_path : `str`
        The raw frame that needs the solution. Its ``INSTRUME`` and
        ``FOCALLEN`` header entries choose the stack.
    frame_header : `astropy.io.fits.Header` or `Mapping` or `None`
        The frame's header, which gives its size and side of the pier.

    Returns
    -------
    wcs : `astropy.wcs.WCS` or `None`
        The solution put on the frame, or `None` when there is no matching
        solved stack.
    """
    match = _find_matching_solved_stack(target, frame_path)
    if match is None:
        return None
    stack_path, header = match
    orientation = read_stack_orientation(stack_path, header)
    if orientation is None:
        return None
    return orient_stack_wcs_to_frame(orientation, frame_path, frame_header)


@dataclass(frozen=True)
class SpectralStackSolution:
    """The plate solution a spectral stack's stars are named with.

    Attributes
    ----------
    wcs : `astropy.wcs.WCS`
        The celestial solution.
    stack_path : `str`
        The stack whose header holds the solution.
    borrowed : `bool`
        `True` when the solution belongs to the target's solved imaging stack
        of the same camera and optic. Its quarter turn is already undone,
        but it must still be shifted onto the spectral stack (see
        `spectral_star_registration`). `False` when it is
        the spectral stack's own solution, written by an astrometry run on
        that stack, so it fits the spectral stack's pixels as it is.
    """

    wcs: WCS
    stack_path: str
    borrowed: bool


def resolve_spectral_stack_solution(target: Any, spectral_stack_path: str) -> SpectralStackSolution | None:
    """Find the plate solution a spectral stack is read with.

    The sources, in order:

    1. The solution of the target's solved imaging stack taken with the same
       camera and telescope (`resolve_solved_stack_wcs`), moved back to the
       unturned grid when stacking turned that stack north-up. The stack
       must hold a real plate solution (`header_is_plate_solved`), not only
       the mount's sky map.
    2. The spectral stack's own solution, when an astrometry run has solved
       that stack. Astrometry writes its solution into the stack's header
       with a "plate solved" card (see `header_is_plate_solved`); a sky map
       that is only the mount's pointing does not count.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target whose imaging stacks are searched.
    spectral_stack_path : `str`
        The spectral stack, or raw spectral frame, to read.

    Returns
    -------
    solution : `SpectralStackSolution` or `None`
        The solution and where it came from, or `None` when neither source
        has one. Spectroscopy is then skipped with the reason
        ``needs astrometry: ...``.
    """
    match = _find_matching_solved_stack(target, spectral_stack_path)
    if match is not None:
        borrowed_path, borrowed_header = match
        # The imaging stack may have been turned so that north is near the
        # top; the spectral stack never is. Move the solution back first.
        borrowed_wcs = celestial_wcs(registration_grid_header(borrowed_header))
        if borrowed_wcs is not None:
            return SpectralStackSolution(wcs=borrowed_wcs, stack_path=borrowed_path, borrowed=True)
    try:
        header = read_header(spectral_stack_path)
    except OSError:
        return None
    if not header_is_plate_solved(header):
        return None
    own_wcs = celestial_wcs(header)
    if own_wcs is None:
        return None
    return SpectralStackSolution(wcs=own_wcs, stack_path=spectral_stack_path, borrowed=False)


def resolve_solved_stack_center_hint(
    target: Any, spectral_stack_path: str
) -> tuple[float | None, float | None]:
    """Read where the telescope really pointed from a plate-solved stack.

    A spectral stack has no plate solution of its own, and the position in
    its FITS header is only the mount's report, which can be far from the
    truth: on the Vega session it named a spot 24 arcminutes from Vega. The
    same target's plate-solved standard stack, taken with the same camera and
    telescope, knows where the frame centre is on the sky: Vega fell 13
    pixels from the solved centre and 3 pixels from the same star's zero
    order in the spectral stack.

    So the centre of the target's solved stack with the same camera and focal
    length as the spectral stack is used as where the spectral frame points
    (to pick the reference stars near it). No star is named from it. Nothing
    is guessed when no such stack exists.

    Parameters
    ----------
    target : `astrometricslib.models.target.Target`
        The target whose standard stacks are searched.
    spectral_stack_path : `str`
        The spectral stack that needs the hint. Its ``INSTRUME`` and
        ``FOCALLEN`` header entries say which camera and telescope took it.

    Returns
    -------
    center_ra : `float` or `None`
        The solved stack's centre right ascension in decimal degrees, or
        `None` when there is no matching solved stack.
    center_dec : `float` or `None`
        The declination in decimal degrees, or `None` under the same
        condition.
    """
    match = _find_matching_solved_stack(target, spectral_stack_path)
    if match is None:
        return None, None
    candidate_path, header = match
    wcs = celestial_wcs(header)
    if wcs is None:
        return None, None
    centre_x = header.get("NAXIS1", 0) / 2.0
    centre_y = header.get("NAXIS2", 0) / 2.0
    center_ra, center_dec = wcs.pixel_to_world_values(centre_x, centre_y)
    logger.info(
        "Using the centre of the solved stack %s as the spectral field centre: %.4f, %.4f.",
        os.path.basename(candidate_path),
        float(center_ra),
        float(center_dec),
    )
    return float(center_ra), float(center_dec)
