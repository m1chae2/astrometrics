"""Purpose: Test that a borrowed stack solution faces the session frame's way.

Description: A session whose first frame has no plate solution borrows the
solution of the target's solved stack (`photometry/batch.py`). That solution
is on the stack's registration grid, which faces the way the registration
reference frame did. A frame from the other side of a meridian flip is upside
down from it, so the borrowed map must be turned before it names the frame's
stars. These tests run the photometry session step up to star identification
and check that the attached map puts a known star within 1 pixel of where it
is on the frame: once from the frames' ``PIERSIDE`` cards (no registration
record), once from the frame's transform in the registration record.
"""

import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.pipelines.shared.header_wcs import celestial_wcs
from astrometricslib.pipelines.shared.position_mapping import StackRecord, frame_to_stack
from astrometricslib.pipelines.shared.quarter_turn_wcs import QUARTER_TURN_KEYWORD, turn_wcs
from astrometricslib.pipelines.shared.registration_record import (
    RegistrationRecord,
    read_registration_record,
    write_registration_record,
)
from astrometricslib.pipelines.shared.session_identification import put_wcs_in_header

CAMERA = "ZWO CCD ASI533MM Pro"
FOCAL_LENGTH_MM = 405.0
_FRAME_WIDTH, _FRAME_HEIGHT = 200, 120
# A star on the session frame, 1-based FITS pixels, away from the center.
_STAR_FRAME = (30.0, 20.0)


class _StopError(Exception):
    """Ends the session step once the identification call has been seen."""


def _registration_grid_wcs(width: int, height: int) -> WCS:
    """Build a stack sky map on the registration grid (before any turn).

    Parameters
    ----------
    width, height : `int`
        The size of the registration grid.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A sky map with a slight rotation, so a wrong turn shows.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.cunit = ["deg", "deg"]
    wcs.wcs.crval = [150.0, 30.0]
    wcs.wcs.crpix = [width / 2.0, height / 2.0]
    angle = math.radians(7.0)
    scale = 0.0005
    wcs.wcs.cd = scale * np.array([[-math.cos(angle), math.sin(angle)], [math.sin(angle), math.cos(angle)]])
    wcs.wcs.set()
    return wcs


def _write_solved_stack(tmp_path: Path, width: int, height: int, pier: str) -> str:
    """Save a solved stack turned half a turn north-up, as stacking does.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder to write to.
    width, height : `int`
        The size of the registration grid.
    pier : `str`
        The stack's ``PIERSIDE`` card (Siril copies the reference frame's).

    Returns
    -------
    path : `str`
        The stack's path.
    """
    turned = turn_wcs(_registration_grid_wcs(width, height), 180, width, height)
    header = fits.Header()
    header["INSTRUME"] = CAMERA
    header["FOCALLEN"] = FOCAL_LENGTH_MM
    put_wcs_in_header(header, turned, mark_plate_solved=True)
    header[QUARTER_TURN_KEYWORD] = 180
    header["PIERSIDE"] = pier
    path = str(tmp_path / "stack.fits")
    fits.PrimaryHDU(np.zeros((height, width), dtype=np.float32), header=header).writeto(path)
    return path


def _write_frame(tmp_path: Path, pier: str) -> tuple[str, fits.Header]:
    """Save a raw session frame with no plate solution of its own.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder to write to.
    pier : `str`
        The frame's ``PIERSIDE`` card.

    Returns
    -------
    path : `str`
        The frame's path.
    header : `astropy.io.fits.Header`
        The frame's header as saved.
    """
    header = fits.Header()
    header["INSTRUME"] = CAMERA
    header["FOCALLEN"] = FOCAL_LENGTH_MM
    header["PIERSIDE"] = pier
    path = str(tmp_path / "frame_001.fits")
    fits.PrimaryHDU(np.zeros((_FRAME_HEIGHT, _FRAME_WIDTH), dtype=np.float32), header=header).writeto(path)
    return path, fits.getheader(path)


def _attached_wcs(
    monkeypatch: pytest.MonkeyPatch, stack_path: str, frame_path: str, frame_header: fits.Header
) -> WCS:
    """Run the session step to star identification and catch the map.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the image reader and the identification call.
    stack_path : `str`
        The target's solved stack.
    frame_path : `str`
        The session's first frame.
    frame_header : `astropy.io.fits.Header`
        That frame's header.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        The map put on the frame, with the identification told to trust it.
    """
    from astrometricslib._internal.drivers import image as image_module
    from astrometricslib.pipelines.photometry import batch
    from astrometricslib.pipelines.shared import session_identification

    reference = SimpleNamespace(wcs=None, header=frame_header)
    monkeypatch.setattr(image_module, "AstrometricsImage", lambda _path: reference)
    monkeypatch.setattr(batch, "resolve_target_center_hint", lambda _target: (None, None))
    seen: dict[str, object] = {}

    def fake_identify(image: SimpleNamespace, _identifier: object, **options: object) -> None:
        """Note the map and the trust flag, then stop.

        Raises
        ------
        _StopError
            Always.
        """
        seen["wcs"] = image.wcs
        seen["trust"] = options.get("trust_image_wcs")
        raise _StopError

    monkeypatch.setattr(session_identification, "identify_session_stars", fake_identify)
    session = SimpleNamespace(id="night-1", frame_paths=[frame_path])
    target = SimpleNamespace(id="M 81", stacks=[SimpleNamespace(stacked_image=stack_path)])
    with pytest.raises(_StopError):
        batch._run_variability_analysis_for_session(session, 1, "", target=target, star_identifier=object())
    assert seen["trust"] is True
    wcs = seen["wcs"]
    assert isinstance(wcs, WCS)
    return wcs


def test_frame_from_the_other_pier_side_gets_the_map_turned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frame on EAST borrows a stack whose reference frame was on WEST.

    There is no registration record, so the frames' ``PIERSIDE`` cards say
    the session frame is upside down from the registration grid. The grid is
    the frame's size, and frame pixel (x, y) sits on grid pixel
    (width + 1 - x, height + 1 - y). Attaching the grid's map unturned would
    put the star about 150 pixels away.
    """
    stack_path = _write_solved_stack(tmp_path, _FRAME_WIDTH, _FRAME_HEIGHT, pier="WEST")
    frame_path, frame_header = _write_frame(tmp_path, pier="EAST")
    star_on_grid = (_FRAME_WIDTH + 1.0 - _STAR_FRAME[0], _FRAME_HEIGHT + 1.0 - _STAR_FRAME[1])
    star_sky = _registration_grid_wcs(_FRAME_WIDTH, _FRAME_HEIGHT).wcs_pix2world([star_on_grid], 1)[0]

    wcs = _attached_wcs(monkeypatch, stack_path, frame_path, frame_header)

    found_x, found_y = wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - _STAR_FRAME[0], found_y - _STAR_FRAME[1]) < 1.0


def test_frame_on_the_same_pier_side_gets_the_map_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frame on the reference frame's side borrows the map unturned."""
    stack_path = _write_solved_stack(tmp_path, _FRAME_WIDTH, _FRAME_HEIGHT, pier="WEST")
    frame_path, frame_header = _write_frame(tmp_path, pier="WEST")
    star_sky = _registration_grid_wcs(_FRAME_WIDTH, _FRAME_HEIGHT).wcs_pix2world([_STAR_FRAME], 1)[0]

    wcs = _attached_wcs(monkeypatch, stack_path, frame_path, frame_header)

    found_x, found_y = wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - _STAR_FRAME[0], found_y - _STAR_FRAME[1]) < 1.0


def test_frame_turn_comes_from_the_registration_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frame's transform in the record turns and places the map.

    The transform turns the frame half a turn, rotates it 2 degrees more and
    shifts it, and the stack was trimmed 4 columns and rows. The record wins
    over ``PIERSIDE`` cards that say "same side". The star's sky position
    comes from `position_mapping.frame_to_stack`, the library's own way of
    following a frame pixel onto its stack.
    """
    crop = (4, 4)
    stack_path = _write_solved_stack(tmp_path, _FRAME_WIDTH - 8, _FRAME_HEIGHT - 8, pier="WEST")
    frame_path, frame_header = _write_frame(tmp_path, pier="WEST")
    angle = math.radians(182.0)
    homography = (
        math.cos(angle), -math.sin(angle), 120.0,
        math.sin(angle), math.cos(angle), 110.0,
        0.0, 0.0, 1.0,
    )  # fmt: skip
    write_registration_record(
        stack_path,
        RegistrationRecord(
            light_paths=(frame_path,),
            homographies=(homography,),
            included=(True,),
            crop_offset=crop,
            reference_frame=None,
            quarter_turn_degrees=180,
        ),
    )
    record = read_registration_record(stack_path)
    assert record is not None
    star_on_stack = frame_to_stack(StackRecord(stack_path, record), 0, *_STAR_FRAME, _FRAME_HEIGHT)
    stack_wcs = celestial_wcs(fits.getheader(stack_path))
    assert stack_wcs is not None
    star_sky = stack_wcs.wcs_pix2world([star_on_stack], 1)[0]

    wcs = _attached_wcs(monkeypatch, stack_path, frame_path, frame_header)

    found_x, found_y = wcs.wcs_world2pix([star_sky], 1)[0]
    assert math.hypot(found_x - _STAR_FRAME[0], found_y - _STAR_FRAME[1]) < 1.0
