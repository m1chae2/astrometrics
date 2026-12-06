"""Purpose: Give every raw frame of a run its sky map from the stack's.

Description: Photometry used to ask Siril to plate-solve every frame (38 s on
the 54 frames of M 27). The stack already holds a full sky map, and its
registration record holds, for each frame Siril lined up, the exact move of
the frame onto the stack. This module builds each frame's sky map from them.

A frame has one of two kinds of map:

* A composed map. The frame's transform in the registration record, with its
  exposure group's alignment and the stack's trim, carries a grid of frame
  pixels onto the registration grid, where the stack's sky map (distortion
  terms included) gives each its sky position. A TAN-SIP map is fitted to
  those points (`frame_orientation.compose_frame_wcs`).
* A star-match map, for a frame the record has no transform for (Siril left it
  out, or it was added after the stack). The stars found in the frame are
  matched with the stack's star list, and an affine map from the frame to the
  registration grid is fitted (`frame_star_match.fit_frame_to_stack`). The
  same kind of TAN-SIP map is then fitted through the stack's full sky map. A
  frame whose fit is refused gets no map, with the reason.

The frames are independent, so a run with more than one worker maps them in a
pool of worker processes (`map_frame_job`); the maps come out the same.

`orient_stack_wcs_to_frame` is never used: for a frame with no transform it
would hand back the stack's own map unchanged, which is wrong by the whole
offset of the frame from the stack.
"""

import logging
import os
import pickle  # ruff: ignore[suspicious-pickle-import] -- only the run's own files, see `build_frame_maps`
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.wcs import WCS
from astropy.wcs.utils import fit_wcs_from_points
from photutils.centroids import centroid_com, centroid_sources

from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS, read_header_and_data
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import read_observation_time
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import detect_neighbor_field
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import RunStarList
from astrometricslib.pipelines.shared.frame_orientation import StackOrientation, compose_frame_wcs
from astrometricslib.pipelines.shared.frame_star_match import fit_frame_to_stack
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField
from astrometricslib.pipelines.shared.star_finding import isolated_sources, unsaturated_boxes
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.parallel_batch import run_parallel_batch

__all__ = [
    "STAR_MATCH_FRAME_STAR_COUNT",
    "STAR_MATCH_STACK_STAR_COUNT",
    "FrameMap",
    "FrameMaps",
    "build_frame_maps",
    "map_frame_job",
]

logger = logging.getLogger(__name__)

# How many of a frame's brightest stars the star-match fit uses, and how many
# of the stack's brightest stars it matches them with. The study on M 27
# (issue 230, register entry PHO-30) used 400 and 1,500: the fit needs about
# a hundred pairs, and the bright end of both lists is the part that pairs
# with few false matches. Not varied (register entry PHO-D40).
STAR_MATCH_FRAME_STAR_COUNT = TunedParameter(
    name="photometry.star_match_frame_star_count",
    default=400,
    unit="stars",
    description="How many of a frame's brightest stars the star-match fit uses.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)
STAR_MATCH_STACK_STAR_COUNT = TunedParameter(
    name="photometry.star_match_stack_star_count",
    default=1500,
    unit="stars",
    description="How many of the stack's brightest stars the star-match fit matches a frame with.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

# The star-match fit needs precise star positions. The neighbor list is made
# for masking, so its brightest entries include blends, saturated cores and
# nebula knots, which pull the fit off. The fit therefore uses only stars with
# no other detection within `_ISOLATION_PX` (one star width, 3 px on the
# reference setup) and no pixel within `_BOX_HALF_WIDTH_PX` of the peak at 95
# percent of the frame's maximum, and moves each to the center of mass of the
# 7 by 7 pixel box around it (half width 3 px, about one star width). On M 27
# this fits frames 032 and 034 at 0.29 and 0.25 px where the raw list gave
# 0.70 and 0.74 px (register entry PHO-30).
_ISOLATION_PX = 3.0
_BOX_HALF_WIDTH_PX = 3
_SATURATED_FRACTION_OF_MAXIMUM = 0.95

# The size of the grid of frame pixels the TAN-SIP fit uses, as in
# `compose_frame_wcs` (16 points per side).
_FIT_POINTS_PER_SIDE = 16


@dataclass(frozen=True)
class FrameMap:
    """One frame's sky map and how it was made.

    Attributes
    ----------
    wcs : `astropy.wcs.WCS`
        The frame's sky map.
    width, height : `int`
        The frame's size in pixels.
    how : `str`
        ``composed`` (from the registration record) or ``star match``.
    observation_time : `astropy.time.Time` or `None`
        When the frame was taken, from its ``DATE-OBS`` card.
    """

    wcs: WCS
    width: int
    height: int
    how: str
    observation_time: Time | None


@dataclass
class FrameMaps:
    """The sky maps of a run's frames.

    Attributes
    ----------
    maps : `dict` [`str`, `FrameMap`]
        The frames that got a map, keyed by path.
    unmapped : `dict` [`str`, `str`]
        The frames with no map, each with the reason, keyed by path.
    """

    maps: dict[str, FrameMap] = field(default_factory=dict)
    unmapped: dict[str, str] = field(default_factory=dict)

    def wcs_tuples(self) -> dict[str, tuple[WCS, int, int]]:
        """List each mapped frame's sky map with its size.

        Returns
        -------
        tuples : `dict` [`str`, `tuple`]
            ``(wcs, width, height)`` keyed by path.
        """
        return {
            path: (frame_map.wcs, frame_map.width, frame_map.height) for path, frame_map in self.maps.items()
        }


def _wcs_through_affine(registration_wcs: WCS, transform: np.ndarray, width: int, height: int) -> WCS:
    """Fit a frame's TAN-SIP map through an affine move.

    The grid of frame pixels is moved onto the registration grid by the affine
    map, and the stack's full sky map (with its distortion terms) gives each
    its sky position. A map is fitted to those points exactly as
    `compose_frame_wcs` does for a frame with a transform.

    Parameters
    ----------
    registration_wcs : `astropy.wcs.WCS`
        The stack's sky map on the registration grid.
    transform : `numpy.ndarray`
        The 2 by 3 affine map from frame pixels to registration-grid pixels,
        0-based.
    width, height : `int`
        The frame's size in pixels.

    Returns
    -------
    frame_wcs : `astropy.wcs.WCS`
        The frame's sky map.
    """
    side = np.linspace(0.0, 1.0, _FIT_POINTS_PER_SIDE)
    columns, rows = np.meshgrid(side * (width - 1.0), side * (height - 1.0))
    columns, rows = columns.ravel(), rows.ravel()
    grid_columns = transform[0, 0] * columns + transform[0, 1] * rows + transform[0, 2]
    grid_rows = transform[1, 0] * columns + transform[1, 1] * rows + transform[1, 2]
    right_ascension, declination = registration_wcs.all_pix2world(grid_columns, grid_rows, 0)
    sip = registration_wcs.sip
    sip_degree = None if sip is None else max(int(sip.a_order), int(sip.b_order))
    return fit_wcs_from_points(
        (columns, rows),
        SkyCoord(right_ascension, declination, unit="deg"),
        proj_point="center",
        projection="TAN",
        sip_degree=sip_degree,
    )


def _precise_star_positions(
    data: np.ndarray, detections: NeighborField, count: int
) -> tuple[np.ndarray, np.ndarray]:
    """Pick a frame's brightest isolated, unsaturated stars and center them.

    Parameters
    ----------
    data : `numpy.ndarray`
        The 2-D frame, in ADU.
    detections : `NeighborField`
        The frame's detected stars.
    count : `int`
        The most stars to return.

    Returns
    -------
    x, y : `numpy.ndarray`
        The stars' column and row (0-based), brightest first.
    """
    positions = detections.positions
    ceiling = _SATURATED_FRACTION_OF_MAXIMUM * float(np.nanmax(data))
    usable = isolated_sources(positions, _ISOLATION_PX) & unsaturated_boxes(
        data, positions, _BOX_HALF_WIDTH_PX, ceiling, floor=0.0
    )
    chosen = np.flatnonzero(usable)
    chosen = chosen[np.argsort(-detections.fluxes[chosen])][:count]
    if chosen.size == 0:
        return np.empty(0), np.empty(0)
    x, y = centroid_sources(
        data - float(np.median(data)),
        positions[chosen, 0],
        positions[chosen, 1],
        box_size=2 * _BOX_HALF_WIDTH_PX + 1,
        centroid_func=centroid_com,
    )
    found = np.isfinite(x) & np.isfinite(y)
    return np.asarray(x)[found], np.asarray(y)[found]


def _star_match_map(
    path: str, registration_wcs: WCS, star_list: RunStarList
) -> tuple[WCS | None, str | None, tuple[int, int], Time | None]:
    """Fit a frame's sky map by matching its stars with the stack's star list.

    Parameters
    ----------
    path : `str`
        The raw frame.
    registration_wcs : `astropy.wcs.WCS`
        The stack's sky map on the registration grid.
    star_list : `RunStarList`
        The run's stars, brightest first.

    Returns
    -------
    wcs, reason, size, observation_time : `tuple`
        The frame's sky map, or `None` and the reason it was refused; the
        frame's ``(width, height)``; and when it was taken.
    """
    header, raw = read_header_and_data(path, first_hdu_only=True)
    if raw is None:
        return None, "the frame holds no image", (0, 0), None
    data = np.asarray(raw, dtype=np.float32)
    data = data[0] if data.ndim == 3 else data
    height, width = int(data.shape[0]), int(data.shape[1])
    observation_time = read_observation_time(header)
    detections = detect_neighbor_field(data.astype(np.float64))
    if detections is None:
        return (
            None,
            "no stars were found in the frame to match with the stack",
            (width, height),
            observation_time,
        )
    frame_x, frame_y = _precise_star_positions(
        data, detections, int(resolve(STAR_MATCH_FRAME_STAR_COUNT).value)
    )
    stack_count = min(int(resolve(STAR_MATCH_STACK_STAR_COUNT).value), len(star_list))
    stack_x, stack_y = registration_wcs.all_world2pix(
        star_list.ra_deg[:stack_count], star_list.dec_deg[:stack_count], 0
    )
    match = fit_frame_to_stack(
        frame_x,
        frame_y,
        stack_x,
        stack_y,
        width,
        height,
    )
    if match.transform is None:
        return None, f"the star-match fit was refused: {match.reason}", (width, height), observation_time
    return (
        _wcs_through_affine(registration_wcs, match.transform, width, height),
        None,
        (width, height),
        observation_time,
    )


def _map_one_frame(
    path: str, orientation: StackOrientation, star_list: RunStarList
) -> tuple[FrameMap | None, str | None, bool]:
    """Give one frame its sky map, or the reason it has none.

    Parameters
    ----------
    path : `str`
        The raw frame.
    orientation : `StackOrientation`
        The stack's registration-grid sky map and registration record.
    star_list : `RunStarList`
        The run's stars, brightest first, for the star-match fit.

    Returns
    -------
    frame_map, reason, refused : `tuple`
        The frame's map, or `None` and the reason it has none. `refused` is
        `True` when a fit was tried and turned down (worth a warning), and
        `False` when the frame could not be read.
    """
    from astrometricslib._internal.drivers.fits_access import read_header

    try:
        header = read_header(path, first_hdu_only=True)
        width = int(header.get("NAXIS1") or 0)
        height = int(header.get("NAXIS2") or 0)
        observation_time = read_observation_time(header)
        transform = orientation.transform_for(path)
        composed = (
            compose_frame_wcs(orientation.registration_wcs, transform, width, height)
            if transform is not None and width and height
            else None
        )
        if composed is not None:
            return FrameMap(composed[0], width, height, "composed", observation_time), None, False
        wcs, reason, (width, height), observation_time = _star_match_map(
            path, orientation.registration_wcs, star_list
        )
    except (*FITS_READ_ERRORS, *DATA_ERRORS) as read_error:
        return None, f"the frame could not be read to map it ({read_error})", False
    if wcs is None:
        return None, reason or "the star-match fit failed", True
    return FrameMap(wcs, width, height, "star match", observation_time), None, False


_RUN_INPUTS: dict[str, tuple[StackOrientation, RunStarList]] = {}
"""What a worker process has read from the run's folder, so it is read once."""


def map_frame_job(item_id: str, run_directory: str) -> dict[str, Any]:
    """Map one frame in a worker process, reading the run's inputs from disk.

    Parameters
    ----------
    item_id : `str`
        The frame's index in the run's list of frames, as text.
    run_directory : `str`
        The folder `build_frame_maps` wrote the run's inputs to.

    Returns
    -------
    outcome : `dict`
        ``status`` is ``"success"``. ``frame_header`` is the map's FITS
        header (`None` for a frame with no map; its WCS is rebuilt from it by
        the caller), with ``width``, ``height``, ``how`` and
        ``observation_time``; ``reason`` and ``refused`` say why a frame has
        no map.
    """
    if run_directory not in _RUN_INPUTS:
        _RUN_INPUTS.clear()
        with open(os.path.join(run_directory, "inputs.pkl"), "rb") as inputs_file:
            _RUN_INPUTS[run_directory] = pickle.load(inputs_file)  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
    orientation, star_list = _RUN_INPUTS[run_directory]
    with open(os.path.join(run_directory, "paths.pkl"), "rb") as paths_file:
        path = pickle.load(paths_file)[int(item_id)]  # ruff: ignore[suspicious-pickle-usage] -- written by the parent
    frame_map, reason, refused = _map_one_frame(path, orientation, star_list)
    return {
        "status": "success",
        "frame_header": None if frame_map is None else frame_map.wcs.to_header(relax=True),
        "width": 0 if frame_map is None else frame_map.width,
        "height": 0 if frame_map is None else frame_map.height,
        "how": None if frame_map is None else frame_map.how,
        "observation_time": None if frame_map is None else frame_map.observation_time,
        "reason": reason,
        "refused": refused,
    }


def build_frame_maps(
    frame_paths: Sequence[str],
    orientation: StackOrientation,
    star_list: RunStarList,
    max_workers: int = 1,
) -> FrameMaps:
    """Give every frame a sky map from the stack's, or the reason it has none.

    Each frame is mapped on its own, so with more than one worker and more
    than one frame the frames go through a pool of worker processes. The
    maps are the same either way, and are kept in the order of
    `frame_paths`.

    Parameters
    ----------
    frame_paths : `Sequence` [`str`]
        The raw frames of the run.
    orientation : `StackOrientation`
        The stack's registration-grid sky map and registration record (see
        `read_stack_orientation`).
    star_list : `RunStarList`
        The run's stars, brightest first, for the star-match fit.
    max_workers : `int`, optional
        How many worker processes the pool may start (see
        `resolve_worker_counts`). With 1, or one frame, the frames are mapped
        in this process.

    Returns
    -------
    frame_maps : `FrameMaps`
        The maps, and the reason for each frame without one.
    """
    outcomes: dict[str, tuple[FrameMap | None, str | None, bool]] = {}
    if max_workers > 1 and len(frame_paths) > 1:
        with tempfile.TemporaryDirectory(prefix="photometry_maps_") as run_directory:
            with open(os.path.join(run_directory, "inputs.pkl"), "wb") as inputs_file:
                pickle.dump((orientation, star_list), inputs_file, protocol=pickle.HIGHEST_PROTOCOL)
            with open(os.path.join(run_directory, "paths.pkl"), "wb") as paths_file:
                pickle.dump(list(frame_paths), paths_file, protocol=pickle.HIGHEST_PROTOCOL)

            def take(item_id: str, outcome: dict[str, Any], _done: int, _total: int) -> None:
                """Keep one frame's outcome, rebuilding its sky map.

                Parameters
                ----------
                item_id : `str`
                    The frame's index, as text.
                outcome : `dict`
                    The worker's outcome.
                _done, _total : `int`
                    The pool's own counts, unused.
                """
                path = frame_paths[int(item_id)]
                if outcome.get("status") != "success":
                    outcomes[path] = (None, f"the frame could not be mapped ({outcome.get('error')})", False)
                elif outcome["frame_header"] is None:
                    outcomes[path] = (None, outcome["reason"], outcome["refused"])
                else:
                    outcomes[path] = (
                        FrameMap(
                            WCS(outcome["frame_header"]),
                            outcome["width"],
                            outcome["height"],
                            outcome["how"],
                            outcome["observation_time"],
                        ),
                        None,
                        False,
                    )

            # The frames that need a star match take about ten times as long
            # as the others, so they start first and the pool ends together.
            order = sorted(
                range(len(frame_paths)),
                key=lambda index: orientation.transform_for(frame_paths[index]) is not None,
            )
            run_parallel_batch(
                [str(index) for index in order],
                map_frame_job,
                (run_directory,),
                max_workers=max_workers,
                on_item_complete=take,
                # One process serves every frame; a new one would import the
                # libraries again (about 2.5 s).
                max_tasks_per_child=len(frame_paths),
            )
    result = FrameMaps()
    for path in frame_paths:
        frame_map, reason, refused = (
            outcomes[path] if path in outcomes else _map_one_frame(path, orientation, star_list)
        )
        if frame_map is None:
            result.unmapped[path] = reason or "the star-match fit failed"
            if refused:
                logger.warning("Frame %s has no sky map: %s.", os.path.basename(path), result.unmapped[path])
            continue
        result.maps[path] = frame_map
    logger.info(
        "Sky maps for %s frames: %s composed from the stack's registration, %s by star match, %s with none.",
        len(frame_paths),
        sum(1 for frame_map in result.maps.values() if frame_map.how == "composed"),
        sum(1 for frame_map in result.maps.values() if frame_map.how == "star match"),
        len(result.unmapped),
    )
    return result


def observation_datetime(frame_map: FrameMap) -> datetime | None:
    """Give the time a frame was taken as a plain UTC `datetime`.

    Parameters
    ----------
    frame_map : `FrameMap`
        The frame's map.

    Returns
    -------
    moment : `datetime` or `None`
        The ``DATE-OBS`` time, or `None` when the frame has none.
    """
    return None if frame_map.observation_time is None else frame_map.observation_time.to_datetime()
