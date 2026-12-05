"""Tests for the sky maps composed for raw frames from a stack's solution.

A raw frame's sky map is built from the stack's plate solution, Siril's
transform of the frame onto its group's reference frame, and, for a stack
made of exposure groups, the alignment of that group onto the combined stack
written in the group manifest. These tests build synthetic stacks whose true
mapping is known and check that a star lands where it should on the frame.
"""

import json
import math
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS, Sip

from astrometricslib.pipelines.shared.frame_orientation import (
    orient_stack_wcs_to_frame,
    read_stack_orientation,
)
from astrometricslib.pipelines.shared.registration_record import RegistrationRecord, write_registration_record
from astrometricslib.pipelines.shared.session_identification import put_wcs_in_header
from astrometricslib.pipelines.stacking.processing.group_position_map import GroupPositionMap

# The raw frames, the combined stack before its trim, and the trim.
_WIDTH, _HEIGHT = 300, 200
_CROP = (6, 4)
_SCALE_DEG = 0.0005

# Group B's stack lies on the combined stack turned, scaled and shifted:
# combined = c + A (group - c) + t, with c the image center.
_B_ROTATION_DEG = 0.6
_B_SCALE = 1.0004
_B_SHIFT = np.array([47.0, -31.0])  # columns, rows


def _rotation_matrix(degrees: float, scale: float = 1.0) -> np.ndarray:
    """Build a turn and scale acting on (column, row) steps.

    Returns
    -------
    numpy.ndarray
        The 2 x 2 matrix, turning from the +column axis toward the +row axis.
    """
    angle = math.radians(degrees)
    return scale * np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])


def _combined_wcs(with_sip: bool = False) -> WCS:
    """Build the sky map of the combined stack before its trim.

    Parameters
    ----------
    with_sip : `bool`, optional
        Add second- and third-order distortion terms of a few pixels at the
        corners.

    Returns
    -------
    WCS
        The sky map, on 0-based pixels plus one as FITS counts them.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"] if with_sip else ["RA---TAN", "DEC--TAN"]
    wcs.wcs.cunit = ["deg", "deg"]
    wcs.wcs.crval = [150.0, 30.0]
    wcs.wcs.crpix = [_WIDTH / 2.0 + 0.5, _HEIGHT / 2.0 + 0.5]
    wcs.wcs.cd = _SCALE_DEG * np.array([[-math.cos(0.1), math.sin(0.1)], [math.sin(0.1), math.cos(0.1)]])
    if with_sip:
        a = np.zeros((4, 4))
        b = np.zeros((4, 4))
        a[2, 0], a[1, 1], a[0, 2], a[3, 0], a[1, 2] = 4e-5, -3e-5, 2e-5, 2e-7, -1.5e-7
        b[0, 2], b[1, 1], b[2, 0], b[0, 3], b[2, 1] = 3e-5, 2.5e-5, -2e-5, 1.8e-7, 1e-7
        wcs.sip = Sip(a, b, None, None, wcs.wcs.crpix)
    wcs.wcs.set()
    return wcs


def _trimmed(wcs: WCS) -> WCS:
    """Move a combined-stack sky map onto the trimmed stack.

    Returns
    -------
    WCS
        A copy whose pixel (0, 0) is the combined stack's pixel `_CROP`.
    """
    trimmed = wcs.deepcopy()
    trimmed.wcs.crpix = [wcs.wcs.crpix[0] - _CROP[0], wcs.wcs.crpix[1] - _CROP[1]]
    if wcs.sip is not None:
        trimmed.sip = Sip(wcs.sip.a, wcs.sip.b, None, None, trimmed.wcs.crpix)
    trimmed.wcs.set()
    return trimmed


def _group_b_wcs(combined: WCS) -> WCS:
    """Build group B's own sky map from the combined one and its move.

    Returns
    -------
    WCS
        The sky map of group B's stack: its pixel q shows the sky of the
        combined pixel c + A (q - c) + t.
    """
    center = np.array([(_WIDTH - 1.0) / 2.0, (_HEIGHT - 1.0) / 2.0])
    matrix = _rotation_matrix(_B_ROTATION_DEG, _B_SCALE)
    reference = np.asarray(combined.wcs.crpix) - 1.0
    group_reference = center + np.linalg.solve(matrix, reference - center - _B_SHIFT)
    group = WCS(naxis=2)
    group.wcs.ctype = list(combined.wcs.ctype)
    group.wcs.cunit = ["deg", "deg"]
    group.wcs.crval = list(combined.wcs.crval)
    group.wcs.crpix = list(group_reference + 1.0)
    group.wcs.cd = combined.wcs.cd @ matrix
    group.wcs.set()
    return group


def _write_stack(tmp_path: Path, combined: WCS) -> str:
    """Save a stack, trimmed by `_CROP`, with its sky map in the header.

    Returns
    -------
    str
        The stack's path.
    """
    header = fits.Header()
    put_wcs_in_header(header, _trimmed(combined), mark_plate_solved=True)
    path = str(tmp_path / "M_1_L_Stacked.fits")
    data = np.zeros((_HEIGHT - _CROP[1], _WIDTH - _CROP[0]), dtype=np.float32)
    fits.PrimaryHDU(data, header=header).writeto(path)
    return path


def _shift_and_turn(columns_shift: float, rows_shift: float, degrees: float) -> tuple[float, ...]:
    """Build a Siril transform: a turn about the origin and a shift.

    Returns
    -------
    tuple
        The nine numbers in row order, in Siril's coordinates (y up).
    """
    angle = math.radians(degrees)
    return (
        math.cos(angle), -math.sin(angle), columns_shift,
        math.sin(angle), math.cos(angle), rows_shift,
        0.0, 0.0, 1.0,
    )  # fmt: skip


def _through_homography(homography: tuple[float, ...], column: float, row: float) -> tuple[float, float]:
    """Move one frame pixel onto its reference frame as Siril does.

    Returns
    -------
    tuple
        The column and row on the reference frame, counted from 0.
    """
    moved = np.asarray(homography).reshape(3, 3) @ np.array([column, _HEIGHT - 1.0 - row, 1.0])
    return moved[0] / moved[2], _HEIGHT - 1.0 - moved[1] / moved[2]


def _frame_header() -> fits.Header:
    """Build a raw frame's header with its size and side of the pier.

    Returns
    -------
    fits.Header
        The header.
    """
    header = fits.Header()
    header["NAXIS1"] = _WIDTH
    header["NAXIS2"] = _HEIGHT
    header["PIERSIDE"] = "WEST"
    return header


@pytest.mark.parametrize("newer_manifest", [True, False])
def test_frame_of_a_second_exposure_group_lands_on_its_stars(tmp_path: Path, newer_manifest: bool) -> None:
    """Test that a frame of a group lined up onto the stack gets the right map.

    Group A is the reference group, so its frames' transforms lead onto the
    combined stack. Group B's transforms lead onto group B's own reference
    frame, and the manifest says how group B was lined up with the stack.
    The newer manifest's numbers are read off the stacking step's own
    `GroupPositionMap`; the older one gives where group B's center lands.
    A known star must land within 0.1 pixel on every frame. Without the
    group's alignment, group B's frames are about 57 pixels off.
    """
    combined = _combined_wcs()
    stack_path = _write_stack(tmp_path, combined)
    center = np.array([(_WIDTH - 1.0) / 2.0, (_HEIGHT - 1.0) / 2.0])
    if newer_manifest:
        position_map = GroupPositionMap.from_sky_maps(
            (_HEIGHT, _WIDTH), combined, _group_b_wcs(combined), spacing=8
        )
        shift_rows, shift_columns = position_map.center_shift()
        rotation, scale = position_map.turn_and_scale()
        extra = {"alignment_method": "siril"}
    else:
        shift_columns, shift_rows = _B_SHIFT
        rotation, scale = _B_ROTATION_DEG, _B_SCALE
        extra = {}
    frames = {
        "a_reference.fits": ("A", _shift_and_turn(0.0, 0.0, 0.0)),
        "a_drifted.fits": ("A", _shift_and_turn(3.2, -2.1, 0.05)),
        "b_reference.fits": ("B", _shift_and_turn(0.0, 0.0, 0.0)),
        "b_drifted.fits": ("B", _shift_and_turn(-4.4, 1.7, -0.08)),
    }
    paths = tuple(str(tmp_path / name) for name in frames)
    write_registration_record(
        stack_path,
        RegistrationRecord(
            light_paths=paths,
            homographies=tuple(homography for _, homography in frames.values()),
            included=(True,) * len(frames),
            crop_offset=_CROP,
            reference_frame=paths[0],
        ),
    )
    groups_folder = tmp_path / "groups"
    groups_folder.mkdir()
    manifest = {
        "combined_stack": "M_1_L_Stacked.fits",
        "groups": [
            {"exposure_seconds": 120.0, "frames_submitted": 2, "alignment_shift_pixels": None, **extra},
            {
                "exposure_seconds": 30.0,
                "frames_submitted": 2,
                "alignment_shift_pixels": [shift_rows, shift_columns],
                "alignment_rotation_degrees": rotation,
                "alignment_scale": scale,
                **extra,
            },
        ],
    }
    (groups_folder / "M_1_L_Stacked_manifest.json").write_text(json.dumps(manifest))
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None
    group_b_move = _rotation_matrix(_B_ROTATION_DEG, _B_SCALE)

    star_column, star_row = 61.3, 143.8
    for path, (group, homography) in zip(paths, frames.values(), strict=True):
        reference_column, reference_row = _through_homography(homography, star_column, star_row)
        if group == "B":
            moved = center + group_b_move @ (np.array([reference_column, reference_row]) - center) + _B_SHIFT
            reference_column, reference_row = moved
        star_sky = combined.all_pix2world([[reference_column, reference_row]], 0)

        frame_wcs = orient_stack_wcs_to_frame(orientation, path, _frame_header())

        found_column, found_row = frame_wcs.all_world2pix(star_sky, 0)[0]
        assert math.hypot(found_column - star_column, found_row - star_row) < 0.1, path


def test_composed_map_keeps_the_stack_distortion(tmp_path: Path) -> None:
    """Test that a frame's map follows the stack's distortion terms exactly.

    The stack's sky map has distortion (SIP) terms of a few pixels at the
    corners, and the frame's transform has a small perspective part. The
    composed map must stay within 0.05 pixel of the exact move everywhere on
    the frame. A linear map taken at the frame's center is pixels off at
    the corners.
    """
    combined = _combined_wcs(with_sip=True)
    stack_path = _write_stack(tmp_path, combined)
    homography = (
        0.9998, -0.012, 5.5,
        0.0121, 0.9997, -3.25,
        2e-6, -1.5e-6, 1.0,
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
        ),
    )
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None

    frame_wcs = orient_stack_wcs_to_frame(orientation, frame_path, _frame_header())

    rng = np.random.default_rng(7)
    columns = rng.uniform(0.0, _WIDTH - 1.0, 200)
    rows = rng.uniform(0.0, _HEIGHT - 1.0, 200)
    on_reference = np.array([
        _through_homography(homography, c, r) for c, r in zip(columns, rows, strict=True)
    ])
    star_sky = combined.all_pix2world(on_reference, 0)
    found = frame_wcs.all_world2pix(star_sky, 0)
    assert np.max(np.hypot(found[:, 0] - columns, found[:, 1] - rows)) < 0.05


def test_manifest_that_does_not_fit_the_record_falls_back_to_the_pier_side(tmp_path: Path) -> None:
    """Test that a frame whose group cannot be told gets no composed map.

    The manifest counts three frames, the record holds two, so a frame's
    transform cannot be followed onto the combined stack. The frame then
    gets the stack's own map, as a frame without a transform does.
    """
    combined = _combined_wcs()
    stack_path = _write_stack(tmp_path, combined)
    paths = (str(tmp_path / "a.fits"), str(tmp_path / "b.fits"))
    write_registration_record(
        stack_path,
        RegistrationRecord(
            light_paths=paths,
            homographies=(_shift_and_turn(0.0, 0.0, 0.0), _shift_and_turn(0.0, 0.0, 0.0)),
            included=(True, True),
            crop_offset=_CROP,
            reference_frame=paths[0],
        ),
    )
    (tmp_path / "groups").mkdir()
    (tmp_path / "groups" / "M_1_L_Stacked_manifest.json").write_text(
        json.dumps({
            "combined_stack": "M_1_L_Stacked.fits",
            "groups": [
                {"frames_submitted": 1, "alignment_shift_pixels": None},
                {"frames_submitted": 2, "alignment_shift_pixels": [10.0, 5.0]},
            ],
        })
    )
    orientation = read_stack_orientation(stack_path, fits.getheader(stack_path))
    assert orientation is not None
    assert not orientation.groups_known
    assert orientation.transform_for(paths[1]) is None
    assert orient_stack_wcs_to_frame(orientation, paths[1], _frame_header()) is orientation.registration_wcs
