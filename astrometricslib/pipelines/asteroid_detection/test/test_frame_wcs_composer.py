"""Tests for the tool that figures out where each photo is pointing.

We test if it correctly combines the general location of the target with
the specific coordinates saved by the telescope when it took each photo.
We also test if it correctly handles broken or missing data, and that a raw
photo is turned the way it faces: never by the stack's north-up turn, and
half a turn when it comes from the other side of a meridian flip.
"""

import math
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.asteroid_detection.frame_wcs_composer import (
    estimate_frame_wcs_from_mount_pointing,
)
from astrometricslib.pipelines.shared.frame_orientation import read_stack_orientation
from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.position_mapping import StackRecord, frame_to_stack, stack_to_frame
from astrometricslib.pipelines.shared.quarter_turn_wcs import QUARTER_TURN_KEYWORD, turn_wcs
from astrometricslib.pipelines.shared.registration_record import RegistrationRecord, write_registration_record
from astrometricslib.pipelines.shared.session_identification import put_wcs_in_header


def _build_stack_wcs() -> WCS:
    """Create a fake set of map coordinates for the center of the target.

    Returns
    -------
    WCS
        A fake coordinate system centered on a specific spot in the sky.
    """
    header = fits.Header()
    header["WCSAXES"] = 2
    header["CTYPE1"] = "RA---TAN"
    header["CTYPE2"] = "DEC--TAN"
    header["CRVAL1"] = 150.0
    header["CRVAL2"] = 30.0
    header["CRPIX1"] = 512.0
    header["CRPIX2"] = 512.0
    header["CD1_1"] = -0.0005
    header["CD1_2"] = 0.0
    header["CD2_1"] = 0.0
    header["CD2_2"] = 0.0005
    header["CUNIT1"] = "deg"
    header["CUNIT2"] = "deg"
    return WCS(header)


def _build_frame_header(right_ascension_deg, declination_deg, width_px=1024, height_px=1024) -> fits.Header:  # ruff: ignore[missing-type-function-argument]
    """Create a fake set of telescope settings (like what's saved in a photo).

    Returns
    -------
    fits.Header
        A fake list of settings containing the image size and where the
        telescope was pointing.
    """
    header = fits.Header()
    header["NAXIS1"] = width_px
    header["NAXIS2"] = height_px
    if right_ascension_deg is not None:
        header["RA"] = right_ascension_deg
    if declination_deg is not None:
        header["DEC"] = declination_deg
    return header


def test_estimate_frame_wcs_centers_on_frames_own_reported_pointing() -> None:
    """Test that it uses the photo's own coordinates, not the target's."""
    stack_wcs = _build_stack_wcs()
    frame_header = _build_frame_header(150.05, 30.02, width_px=2000, height_px=2000)

    frame_wcs = estimate_frame_wcs_from_mount_pointing(stack_wcs, frame_header)

    assert frame_wcs is not None
    sky_at_frame_center = frame_wcs.wcs_pix2world([[1000.0, 1000.0]], 1)[0]
    assert sky_at_frame_center == pytest.approx([150.05, 30.02])


def test_estimate_frame_wcs_reuses_stack_pixel_scale_matrix() -> None:
    """Test that it copies rotation and scale from the main target image."""
    stack_wcs = _build_stack_wcs()
    frame_header = _build_frame_header(150.05, 30.02)

    frame_wcs = estimate_frame_wcs_from_mount_pointing(stack_wcs, frame_header)

    assert frame_wcs is not None
    assert frame_wcs.pixel_scale_matrix == pytest.approx(stack_wcs.pixel_scale_matrix)


def test_estimate_frame_wcs_returns_none_when_ra_dec_missing() -> None:
    """Test that it safely fails if the photo is missing its coordinates."""
    stack_wcs = _build_stack_wcs()
    frame_header = _build_frame_header(None, None)
    assert estimate_frame_wcs_from_mount_pointing(stack_wcs, frame_header) is None


def test_estimate_frame_wcs_returns_none_when_naxis_missing() -> None:
    """Test that it safely fails if the photo is missing its size."""
    stack_wcs = _build_stack_wcs()
    frame_header = fits.Header()
    frame_header["RA"] = 150.05
    frame_header["DEC"] = 30.02
    assert estimate_frame_wcs_from_mount_pointing(stack_wcs, frame_header) is None


def test_estimate_frame_wcs_returns_none_for_non_numeric_ra_dec() -> None:
    """Test it safely fails if the coordinates are letters, not numbers."""
    stack_wcs = _build_stack_wcs()
    frame_header = _build_frame_header(0, 0, width_px=1024, height_px=1024)
    frame_header["RA"] = "not-a-number"
    assert estimate_frame_wcs_from_mount_pointing(stack_wcs, frame_header) is None


# The registration grid of the stack in the tests below, and the raw frames.
_STACK_WIDTH, _STACK_HEIGHT = 192, 112
_FRAME_WIDTH, _FRAME_HEIGHT = 200, 120
_CROP = (4, 4)


def _registration_grid_wcs() -> WCS:
    """Build a stack sky map on the registration grid (before any turn).

    Returns
    -------
    WCS
        A sky map with a slight rotation, so a wrong turn shows.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.cunit = ["deg", "deg"]
    wcs.wcs.crval = [150.0, 30.0]
    wcs.wcs.crpix = [_STACK_WIDTH / 2.0, _STACK_HEIGHT / 2.0]
    angle = math.radians(7.0)
    scale = 0.0005
    wcs.wcs.cd = scale * np.array([[-math.cos(angle), math.sin(angle)], [math.sin(angle), math.cos(angle)]])
    wcs.wcs.set()
    return wcs


def _write_turned_stack(tmp_path: Path, pier: str = "WEST") -> str:
    """Save a stack turned half a turn north-up, as the stacking step does.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder to write to.
    pier : `str`, optional
        The stack's ``PIERSIDE`` card (Siril copies the reference frame's).

    Returns
    -------
    str
        The stack's path.
    """
    turned = turn_wcs(_registration_grid_wcs(), 180, _STACK_WIDTH, _STACK_HEIGHT)
    header = fits.Header()
    put_wcs_in_header(header, turned, mark_plate_solved=True)
    header[QUARTER_TURN_KEYWORD] = 180
    header["PIERSIDE"] = pier
    path = str(tmp_path / "stack.fits")
    fits.PrimaryHDU(np.zeros((_STACK_HEIGHT, _STACK_WIDTH), dtype=np.float32), header=header).writeto(path)
    return path


def _raw_frame_header(right_ascension_deg: float, declination_deg: float, pier: str) -> fits.Header:
    """Build a raw frame's header with the mount's pointing and pier side.

    Returns
    -------
    fits.Header
        The header.
    """
    header = _build_frame_header(right_ascension_deg, declination_deg, _FRAME_WIDTH, _FRAME_HEIGHT)
    header["PIERSIDE"] = pier
    return header


def _sky_of_registration_pixel(x: float, y: float) -> tuple[float, float]:
    """Give the sky position of a pixel on the (trimmed) registration grid.

    Returns
    -------
    tuple
        Right Ascension and Declination in degrees.
    """
    ra_deg, dec_deg = _registration_grid_wcs().wcs_pix2world([[x, y]], 1)[0]
    return float(ra_deg), float(dec_deg)


def test_frame_of_a_turned_stack_uses_the_unturned_grid(tmp_path: Path) -> None:
    """Test that a raw frame of a stack turned 180 degrees is not turned too.

    The frame faces the way the registration grid does (it is the reference
    frame, trimmed by `_CROP`). A star must land within 1 pixel of where it
    is on the frame. Copying the turned stack's map would put it about 150
    pixels away, on the mirror point through the center.
    """
    stack_path = _write_turned_stack(tmp_path)
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None
    # The frame's center (the composer's reference pixel) on the trimmed grid.
    center_x, center_y = _FRAME_WIDTH / 2.0 - _CROP[0], _FRAME_HEIGHT / 2.0 - _CROP[1]
    frame_header = _raw_frame_header(*_sky_of_registration_pixel(center_x, center_y), pier="WEST")
    star_frame_x, star_frame_y = 30.0, 20.0
    star_sky = _sky_of_registration_pixel(star_frame_x - _CROP[0], star_frame_y - _CROP[1])

    frame_wcs = estimate_frame_wcs_from_mount_pointing(
        orientation.registration_wcs,
        frame_header,
        orientation.homography_for("frame.fits"),
        orientation.reference_pier_side,
    )

    assert frame_wcs is not None
    found_x, found_y = frame_wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - star_frame_x, found_y - star_frame_y) < 1.0


def test_frame_from_the_other_pier_side_is_turned_half_a_turn(tmp_path: Path) -> None:
    """Test that a frame from the other side of a meridian flip is turned.

    The stack has no registration record, so the frame's ``PIERSIDE``
    (EAST) against the reference frame's (WEST, read from the stack) says
    the frame is upside down from the registration grid.
    """
    stack_path = _write_turned_stack(tmp_path, pier="WEST")
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None
    assert orientation.reference_pier_side == "WEST"
    # Upside down: frame pixel p and grid pixel q obey p - c = -(q - c) about
    # the composer's reference pixel c.
    center_x, center_y = _FRAME_WIDTH / 2.0, _FRAME_HEIGHT / 2.0
    grid_center = (center_x - _CROP[0], center_y - _CROP[1])
    frame_header = _raw_frame_header(*_sky_of_registration_pixel(*grid_center), pier="EAST")
    star_frame_x, star_frame_y = 30.0, 20.0
    star_grid = (grid_center[0] - (star_frame_x - center_x), grid_center[1] - (star_frame_y - center_y))
    star_sky = _sky_of_registration_pixel(*star_grid)

    frame_wcs = estimate_frame_wcs_from_mount_pointing(
        orientation.registration_wcs, frame_header, None, orientation.reference_pier_side
    )

    assert frame_wcs is not None
    found_x, found_y = frame_wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - star_frame_x, found_y - star_frame_y) < 1.0


def test_frame_turn_comes_from_the_registration_record(tmp_path: Path) -> None:
    """Test that the transform in the registration record turns the frame.

    The transform turns the frame half a turn, rotates it 2 degrees more and
    shifts it. The record wins over a ``PIERSIDE`` that says "same side".
    The expected frame pixel comes from `position_mapping.stack_to_frame`,
    the library's own way of following a pixel from a stack to a frame.
    """
    stack_path = _write_turned_stack(tmp_path)
    angle = math.radians(182.0)
    homography = (
        math.cos(angle), -math.sin(angle), 120.0,
        math.sin(angle), math.cos(angle), 110.0,
        0.0, 0.0, 1.0,
    )  # fmt: skip
    frame_path = str(tmp_path / "frame.fits")
    write_registration_record(
        stack_path,
        RegistrationRecord(
            light_paths=(frame_path,),
            homographies=(homography,),
            included=(True,),
            crop_offset=_CROP,
            reference_frame=None,
            quarter_turn_degrees=180,
        ),
    )
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None
    stack_record = StackRecord(stack_path, orientation.record)
    stack_wcs = celestial_wcs(fits.getheader(stack_path))

    # The mount's pointing is the true sky position of the frame's center.
    center_on_stack = frame_to_stack(stack_record, 0, _FRAME_WIDTH / 2.0, _FRAME_HEIGHT / 2.0, _FRAME_HEIGHT)
    pointing = stack_wcs.wcs_pix2world([center_on_stack], 1)[0]
    frame_header = _raw_frame_header(float(pointing[0]), float(pointing[1]), pier="WEST")
    star_frame_x, star_frame_y = 30.0, 20.0
    star_on_stack = frame_to_stack(stack_record, 0, star_frame_x, star_frame_y, _FRAME_HEIGHT)
    star_sky = stack_wcs.wcs_pix2world([star_on_stack], 1)[0]
    assert stack_to_frame(stack_record, 0, *star_on_stack, _FRAME_HEIGHT) == pytest.approx((
        star_frame_x,
        star_frame_y,
    ))

    frame_wcs = estimate_frame_wcs_from_mount_pointing(
        orientation.registration_wcs,
        frame_header,
        orientation.homography_for(frame_path),
        orientation.reference_pier_side,
    )

    assert frame_wcs is not None
    found_x, found_y = frame_wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - star_frame_x, found_y - star_frame_y) < 1.0
