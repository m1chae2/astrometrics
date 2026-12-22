"""Find where a raw frame lies on its stack, and give it the stack's sky map.

A solved stack's sky map is first moved back to the registration grid: the
stack as Siril lined it up with its reference frame, before the stacking
step turned it so north is near the top (``QTURN``, undone with
`registration_grid_header`). A raw frame need not face the same way as that
grid. A frame taken on the other side of a meridian flip is upside down from
the reference frame. So a frame's place comes from the transform Siril saved
for it in the stack's registration record (see `registration_record.py`).

A stack made of several exposure groups needs one more step. Each group is
registered on its own, so a frame's transform moves it onto its group's
reference frame, not onto the combined stack. The group manifest (in the
``groups`` folder beside the stack) says how each group stack was lined up
with the combined stack: a shift, a turn and a scale about the image center.
A frame pixel therefore goes through its transform, then its group's
alignment, then the stack's trim, to a pixel of the registration grid, where
the stack's full sky map (distortion terms included) gives its sky position.
The frame's own sky map is a TAN-SIP map fitted to a grid of points followed
this way (`compose_frame_wcs`).

A frame the record does not hold (no record, or Siril left it out), or one
whose exposure group cannot be told, is turned half a turn when its
``PIERSIDE`` differs from the reference frame's, and not at all otherwise.

Asteroid detection and photometry both use these helpers to put a stack's
plate solution on a raw frame that has none of its own.
"""

import json
import logging
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import fit_wcs_from_points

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

# The folder beside a combined stack that keeps its exposure groups and their
# manifest. The stacking pipeline writes it (`exposure_group_report`); this
# folder sits below the pipelines, so the name is repeated here.
_GROUPS_FOLDER_NAME = "groups"

# Points per side of the grid a frame's sky map is fitted to. The mapping is
# smooth (a homography, a similarity and the stack's low-order distortion), so
# 16 x 16 points pin a TAN-SIP map of the same order to far below 0.01 pixel.
_FIT_POINTS_PER_SIDE = 16


@dataclass(frozen=True)
class GroupAlignment:
    """How one exposure group's stack was lined up with the combined stack.

    The numbers are those of the group manifest. The move is a shift, a turn
    and a scale about the image center; between them Siril's sky-based move
    differs from this by the small difference in lens distortion of the two
    stacks.

    Attributes
    ----------
    shift_rows_pixels, shift_columns_pixels : `float`
        The manifest's ``alignment_shift_pixels``.
    rotation_degrees : `float`
        The turn, positive from the +column axis toward the +row axis.
    scale : `float`
        The enlargement of the group stack.
    shift_at_combined_center : `bool`
        `True` when the shift says which pixel of the group stack lands on
        the center of the combined stack (a manifest with
        ``alignment_method``, written since Siril lines the groups up).
        `False` for an older manifest, whose shift says where the center of
        the group stack lands.
    """

    shift_rows_pixels: float
    shift_columns_pixels: float
    rotation_degrees: float = 0.0
    scale: float = 1.0
    shift_at_combined_center: bool = True

    def apply(
        self, columns: np.ndarray, rows: np.ndarray, width_px: int, height_px: int
    ) -> tuple[np.ndarray, np.ndarray]:
        """Move pixels of the group stack onto the combined stack.

        Parameters
        ----------
        columns, rows : `numpy.ndarray`
            Pixels of the group stack, counted from 0.
        width_px, height_px : `int`
            The size of the group stack, which is the size of the frames.

        Returns
        -------
        columns, rows : `numpy.ndarray`
            The same pixels on the combined stack before its trim.
        """
        center_column, center_row = (width_px - 1.0) / 2.0, (height_px - 1.0) / 2.0
        angle = math.radians(self.rotation_degrees)
        cos_term, sin_term = self.scale * math.cos(angle), self.scale * math.sin(angle)
        offset_columns = np.asarray(columns, dtype=float) - center_column
        offset_rows = np.asarray(rows, dtype=float) - center_row
        if self.shift_at_combined_center:
            offset_columns = offset_columns + self.shift_columns_pixels
            offset_rows = offset_rows + self.shift_rows_pixels
            added_columns = added_rows = 0.0
        else:
            added_columns, added_rows = self.shift_columns_pixels, self.shift_rows_pixels
        moved_columns = center_column + added_columns + cos_term * offset_columns - sin_term * offset_rows
        moved_rows = center_row + added_rows + sin_term * offset_columns + cos_term * offset_rows
        return moved_columns, moved_rows

    def matrix(self) -> np.ndarray:
        """Give how a step on the group stack moves on the combined stack.

        Returns
        -------
        matrix : `numpy.ndarray`
            The 2 x 2 matrix acting on (column, row) steps.
        """
        angle = math.radians(self.rotation_degrees)
        return self.scale * np.array([
            [math.cos(angle), -math.sin(angle)],
            [math.sin(angle), math.cos(angle)],
        ])


@dataclass(frozen=True)
class FrameTransform:
    """The whole move from one raw frame onto the stack's registration grid.

    It can be sent to a worker process.

    Attributes
    ----------
    homography : `tuple` [`float`]
        The nine numbers of Siril's transform of the frame onto its group's
        reference frame.
    group_alignment : `GroupAlignment` or `None`
        The move of the frame's exposure group onto the combined stack, or
        `None` when the frame's group is the one the others were lined up
        with (or the stack has one group).
    crop_offset : `tuple` [`int`, `int`]
        The (columns, rows) trimmed from the stack's left and top edges.
    """

    homography: tuple[float, ...]
    group_alignment: GroupAlignment | None
    crop_offset: tuple[int, int]

    def to_registration_grid(
        self, columns: np.ndarray, rows: np.ndarray, width_px: int, height_px: int
    ) -> tuple[np.ndarray, np.ndarray]:
        """Follow frame pixels exactly onto the trimmed registration grid.

        Siril counts y up from the last row (``y = height - 1 - row``), so the
        rows are flipped on both sides of its transform. The group's reference
        frame is taken to be the size of this frame, as
        `position_mapping.frame_to_stack` does.

        Parameters
        ----------
        columns, rows : `numpy.ndarray`
            Pixels of the frame, counted from 0.
        width_px, height_px : `int`
            The size of the frame.

        Returns
        -------
        columns, rows : `numpy.ndarray`
            The same pixels on the registration grid of the stack's sky map,
            counted from 0. NaN where the transform cannot place a pixel.
        """
        h = np.asarray(self.homography, dtype=float).reshape(3, 3)
        columns = np.asarray(columns, dtype=float)
        siril_y = height_px - 1.0 - np.asarray(rows, dtype=float)
        moved = h @ np.vstack([columns.ravel(), siril_y.ravel(), np.ones(columns.size)])
        with np.errstate(divide="ignore", invalid="ignore"):
            reference_columns = moved[0] / moved[2]
            reference_rows = height_px - 1.0 - moved[1] / moved[2]
        if self.group_alignment is not None:
            reference_columns, reference_rows = self.group_alignment.apply(
                reference_columns, reference_rows, width_px, height_px
            )
        crop_columns, crop_rows = self.crop_offset
        return (
            (reference_columns - crop_columns).reshape(columns.shape),
            (reference_rows - crop_rows).reshape(columns.shape),
        )

    def matrix_at_center(self, width_px: int, height_px: int) -> np.ndarray | None:
        """Give how a step at the frame's center moves on the grid.

        Parameters
        ----------
        width_px, height_px : `int`
            The size of the frame.

        Returns
        -------
        matrix : `numpy.ndarray` or `None`
            The 2 x 2 matrix acting on (column, row) steps, or `None` when
            the transform cannot be used at the center.
        """
        matrix = frame_to_reference_matrix(self.homography, float(width_px), float(height_px))
        if matrix is None or self.group_alignment is None:
            return matrix
        return self.group_alignment.matrix() @ matrix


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
    group_alignments : `tuple` [`GroupAlignment` or `None`] or `None`
        For each frame of the record, in its order, the move of the frame's
        exposure group onto the combined stack (`None` for the group the
        others were lined up with). `None` when the stack is not made of
        exposure groups.
    groups_known : `bool`
        `False` when the stack was made of exposure groups but the manifest
        does not say which group each frame of the record belongs to. The
        transforms then cannot be followed onto the combined stack.
    """

    registration_wcs: WCS
    record: RegistrationRecord | None
    reference_pier_side: str | None
    group_alignments: tuple[GroupAlignment | None, ...] | None = None
    groups_known: bool = True

    def _position_of(self, frame_path: str) -> int | None:
        """Find a frame's place in the registration record.

        Paths are compared as real paths first, then by file name when the
        name is unique in the record.

        Parameters
        ----------
        frame_path : `str`
            The raw frame.

        Returns
        -------
        position : `int` or `None`
            The frame's place, or `None` when there is no record or the record
            does not hold the frame.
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
        return positions[0] if positions else None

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
        position = self._position_of(frame_path)
        if self.record is None or position is None or not self.record.included[position]:
            return None
        return self.record.homographies[position]

    def transform_for(self, frame_path: str) -> FrameTransform | None:
        """Give the whole move of one raw frame onto the registration grid.

        Parameters
        ----------
        frame_path : `str`
            The raw frame.

        Returns
        -------
        transform : `FrameTransform` or `None`
            The frame's transform, its exposure group's alignment and the
            stack's trim. `None` when `homography_for` gives none, or when
            the frame's exposure group cannot be told.
        """
        homography = self.homography_for(frame_path)
        position = self._position_of(frame_path)
        if homography is None or position is None or self.record is None or not self.groups_known:
            return None
        group_alignment = None if self.group_alignments is None else self.group_alignments[position]
        return FrameTransform(tuple(homography), group_alignment, self.record.crop_offset)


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
    group_alignments, groups_known = (
        (None, True) if record is None else read_group_alignments(stacked_image_path, record)
    )
    return StackOrientation(registration_wcs, record, reference_side, group_alignments, groups_known)


def _is_identity(homography: Sequence[float]) -> bool:
    """Say whether a transform is the identity (a group reference frame).

    Parameters
    ----------
    homography : `Sequence` [`float`]
        The nine numbers of a transform.

    Returns
    -------
    identity : `bool`
        `True` when it is the identity to within 1e-9.
    """
    return bool(np.allclose(np.asarray(homography, dtype=float), np.eye(3).ravel(), atol=1e-9))


def _alignment_of(group: Mapping[str, Any], newer_manifest: bool) -> GroupAlignment | None:
    """Read one group's alignment from its manifest entry.

    Parameters
    ----------
    group : `Mapping`
        The group's manifest entry.
    newer_manifest : `bool`
        Whether the manifest has ``alignment_method`` (see
        `GroupAlignment.shift_at_combined_center`).

    Returns
    -------
    alignment : `GroupAlignment` or `None`
        `None` for a group that was not moved: the one the others were lined
        up with.
    """
    shift = group.get("alignment_shift_pixels")
    if not shift:
        return None
    return GroupAlignment(
        shift_rows_pixels=float(shift[0]),
        shift_columns_pixels=float(shift[1]),
        rotation_degrees=float(group.get("alignment_rotation_degrees") or 0.0),
        scale=float(group.get("alignment_scale") or 1.0),
        shift_at_combined_center=newer_manifest,
    )


def read_group_alignments(
    stacked_image_path: str, record: RegistrationRecord
) -> tuple[tuple[GroupAlignment | None, ...] | None, bool]:
    """Find each frame's exposure group alignment from the group manifest.

    The combined record joins the groups' frames in group order, and the
    manifest lists the groups in the same order. So the groups that were
    combined (no ``left_out_reason``), each ``frames_submitted`` long, are
    laid over the record in turn. The layout is trusted only when the
    lengths add up to the record's and each group's frames hold an identity
    transform (its own reference frame), which also rejects a manifest left
    from an earlier stack of another layout.

    Parameters
    ----------
    stacked_image_path : `str`
        The combined stack.
    record : `RegistrationRecord`
        The stack's registration record.

    Returns
    -------
    alignments : `tuple` [`GroupAlignment` or `None`] or `None`
        For each frame of the record, its group's alignment. `None` when the
        stack has no manifest, or it names another stack, or only one group
        was combined: the transforms then lead onto the stack itself.
    groups_known : `bool`
        `False` when the manifest cannot be laid over the record.
    """
    stem = os.path.splitext(os.path.basename(stacked_image_path))[0]
    manifest_path = os.path.join(
        os.path.dirname(stacked_image_path), _GROUPS_FOLDER_NAME, f"{stem}_manifest.json"
    )
    try:
        with open(manifest_path, encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)
        if manifest.get("combined_stack") != os.path.basename(stacked_image_path):
            return None, True
        combined = [group for group in manifest["groups"] if not group.get("left_out_reason")]
        lengths = [int(group["frames_submitted"]) for group in combined]
        newer_manifest = any("alignment_method" in group for group in combined)
        alignments = [_alignment_of(group, newer_manifest) for group in combined]
    except OSError:
        return None, True
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        logger.warning("The exposure group manifest %s could not be read: %s", manifest_path, error)
        return None, False
    if len(combined) < 2:
        return None, True
    if sum(lengths) != len(record.homographies):
        logger.warning(
            "The exposure group manifest %s lists %d frames but the registration record holds %d; "
            "the frames' transforms cannot be followed onto the combined stack.",
            manifest_path,
            sum(lengths),
            len(record.homographies),
        )
        return None, False
    per_frame: list[GroupAlignment | None] = []
    start = 0
    for length, alignment in zip(lengths, alignments, strict=True):
        block = range(start, start + length)
        if not any(record.included[index] and _is_identity(record.homographies[index]) for index in block):
            logger.warning(
                "Frames %d to %d of %s's registration record hold no group reference frame; "
                "the frames' transforms cannot be followed onto the combined stack.",
                start,
                start + length - 1,
                os.path.basename(stacked_image_path),
            )
            return None, False
        per_frame.extend([alignment] * length)
        start += length
    return tuple(per_frame), True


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


def compose_frame_wcs(
    registration_wcs: WCS, transform: FrameTransform, frame_width_px: int, frame_height_px: int
) -> tuple[WCS, float] | None:
    """Build a frame's sky map from its whole move onto the registration grid.

    A grid of frame pixels is followed exactly onto the registration grid
    (`FrameTransform.to_registration_grid`), where the stack's full sky map,
    distortion terms included, gives each its sky position. A TAN-SIP map
    with the stack's distortion order (a plain TAN map for a stack with none)
    is fitted to those points. The fit is checked on the points halfway
    between them.

    Parameters
    ----------
    registration_wcs : `astropy.wcs.WCS`
        The stack's sky map on the registration grid.
    transform : `FrameTransform`
        The frame's move onto the registration grid.
    frame_width_px, frame_height_px : `int`
        The size of the raw frame.

    Returns
    -------
    composed : `tuple` [`astropy.wcs.WCS`, `float`] or `None`
        The frame's sky map and the largest distance, in pixels, between
        where it and the exact move put a checked point. `None` when the
        transform cannot place the grid.
    """
    side = np.linspace(0.0, 1.0, _FIT_POINTS_PER_SIDE)
    halfway = (side[:-1] + side[1:]) / 2.0
    columns, rows = np.meshgrid(side * (frame_width_px - 1.0), side * (frame_height_px - 1.0))
    check_columns, check_rows = np.meshgrid(
        halfway * (frame_width_px - 1.0), halfway * (frame_height_px - 1.0)
    )
    columns, rows = columns.ravel(), rows.ravel()
    check_columns, check_rows = check_columns.ravel(), check_rows.ravel()
    grid_columns, grid_rows = transform.to_registration_grid(
        np.concatenate([columns, check_columns]),
        np.concatenate([rows, check_rows]),
        frame_width_px,
        frame_height_px,
    )
    if not (np.all(np.isfinite(grid_columns)) and np.all(np.isfinite(grid_rows))):
        return None
    right_ascension, declination = registration_wcs.all_pix2world(grid_columns, grid_rows, 0)
    fitted = columns.size
    sip = registration_wcs.sip
    sip_degree = None if sip is None else max(int(sip.a_order), int(sip.b_order))
    frame_wcs = fit_wcs_from_points(
        (columns, rows),
        SkyCoord(right_ascension[:fitted], declination[:fitted], unit="deg"),
        proj_point="center",
        projection="TAN",
        sip_degree=sip_degree,
    )
    found_columns, found_rows = frame_wcs.all_world2pix(right_ascension[fitted:], declination[fitted:], 0)
    residual_px = float(np.max(np.hypot(found_columns - check_columns, found_rows - check_rows)))
    return frame_wcs, residual_px


def orient_stack_wcs_to_frame(
    orientation: StackOrientation, frame_path: str, frame_header: Mapping[str, Any] | None
) -> WCS:
    """Put a stack's plate solution on a raw frame, turned the frame's way.

    With the frame's transform in the registration record (and, for a stack
    of exposure groups, its group's alignment), the map is composed from
    them (`compose_frame_wcs`). Without one, a frame whose ``PIERSIDE``
    differs from the reference frame's gets the stack's map turned half a
    turn on the frame's own grid; any other frame gets the stack's map as it
    is. Without a transform, the frame is taken to point where the reference
    frame did: off by the frame's drift from the reference frame, and by the
    whole offset between the groups when the frame is in another exposure
    group. It also ignores the stack's trim, so it can be hundreds of pixels
    off. It is good enough for the frame's turn, not for placing stars:
    photometry matches the frame's stars instead (`frame_star_match.py`).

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
    transform = orientation.transform_for(frame_path)
    if transform is not None and width_px and height_px:
        composed = compose_frame_wcs(registration_wcs, transform, width_px, height_px)
        if composed is not None:
            frame_wcs, residual_px = composed
            logger.debug(
                "Composed the sky map of %s from the stack's; the fit is within %.4f px of the exact move.",
                os.path.basename(frame_path),
                residual_px,
            )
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
