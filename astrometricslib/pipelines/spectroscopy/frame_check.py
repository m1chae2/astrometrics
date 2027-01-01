"""Purpose: Say how a new picture of a spectrum came out, while it is taken.

Description: A night's pictures of stars are judged by the shape of their
stars, which says nothing about a frame taken through a grating. Here the
brightest star's spectrum is looked at instead: how close it comes to the
camera's limit, how wide it is, and how far the star has moved.

The dot, the tilt and the width are found with the pipeline's own functions,
with the settings of the frame's camera. The brightest dot is read only when it
can be the star: its spectrum is where it must be, and no brighter streak runs
through it. Otherwise the frame gives no values, so that no wrong dot is
reported. Reading a frame takes seconds, so what was read is kept in memory for
as long as the file does not change.
"""

from __future__ import annotations

import dataclasses
import functools
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from scipy.ndimage import map_coordinates, median_filter

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import NotFoundError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectral_frame_check import SpectralFrameCheck
from astrometricslib.pipelines.shared.analysis_configuration import configured_camera_name
from astrometricslib.pipelines.shared.applied_camera_profile import build_applied_camera_profile
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.extended_trail import measure_trail_width_px
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import FWHM_PER_SIGMA
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE,
    DispersionGeometry,
    _clean_plane,
    estimate_trail_signal_to_noise,
    find_zero_order_seeds_in_plane,
)
from astrometricslib.pipelines.stacking.live_check import DRIFT_GAP_SECONDS
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import capture_setting_key
from astrometricslib.pipelines.stacking.processing.group_alignment import REFINEMENT_EDGE_MARGIN_PIXELS

if TYPE_CHECKING:
    from astrometricslib._internal.drivers.driver_set import Drivers
    from astrometricslib.models.target import FrameRecord, Target
    from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
    from astrometricslib.utilities.spectroscopy_models import SpectroscopyConfig

__all__ = ["check_spectral_frame", "spectrum_peak_fraction"]

_KEPT_FRAMES = 64

_START_TRIES = 5
"""The most frames of a session that are read to find the first one that shows
the star, so that a clouded start does not read the whole night. Each takes a
few seconds, once."""


@dataclass(frozen=True)
class _SpectrumReading:
    """What one frame shows of its brightest spectrum."""

    x: float
    y: float
    peak_adu: float | None
    width_px: float | None


def _find_dots(plane: np.ndarray, configuration: SpectroscopyConfig) -> list[SpectralPlacement]:
    """Find the bright dots of a frame, out to its very edges.

    Returns
    -------
    dots : `list` [`SpectralPlacement`]
        The dots, in the frame's own pixels.
    """
    # The star finder leaves out a margin along the edges. A border of sky
    # puts the frame's own edges inside the part it searches, so that a star
    # there is not passed over for some other bright point.
    margin = round(float(resolve(REFINEMENT_EDGE_MARGIN_PIXELS).value))
    bordered = np.pad(plane, margin, constant_values=float(np.median(plane)))
    height, width = plane.shape
    dots = []
    for dot in find_zero_order_seeds_in_plane(bordered, configuration):
        dot.x, dot.y = dot.x - margin, dot.y - margin
        if 0 <= dot.x < width and 0 <= dot.y < height:
            dots.append(dot)
    return dots


def _can_be_the_star(plane: np.ndarray, position: tuple[float, float], geometry: DispersionGeometry) -> bool:
    """Tell whether a dot can be the star whose spectrum is in the frame.

    Returns
    -------
    can_be : `bool`
        `False` when too little light is where the dot's spectrum must be, or
        when the dot lies on a streak.
    """
    # The same check, and limit, that the pipeline puts to a star it places.
    spectrum = estimate_trail_signal_to_noise(plane, position, geometry)
    if spectrum is None or spectrum < resolve(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE).value:
        return False
    # The sky is dark between a star's dot and its spectrum, on both sides of
    # the dot. A point on a streak has the streak there, brighter than
    # whatever lies where its own spectrum would be. The middle half of each
    # gap is read, clear of the dot's own glow.
    offset = geometry.zero_order_offset_px
    for start in (offset / 4.0, -3.0 * offset / 4.0):
        gap = dataclasses.replace(geometry, zero_order_offset_px=start, expected_length_px=offset / 2.0)
        light = estimate_trail_signal_to_noise(plane, position, gap)
        if light is not None and light > spectrum:
            return False
    return True


@functools.lru_cache(maxsize=_KEPT_FRAMES)
def _read(
    path: str, _changed_ns: int, camera_name: str | None, drivers: Drivers | None
) -> _SpectrumReading | None:
    """Read the brightest spectrum of a frame.

    Returns
    -------
    reading : `_SpectrumReading` or `None`
        `None` when the frame shows no star, or its brightest dot cannot be
        the star.
    """
    image = AstrometricsImage(path)
    pipeline = SpectroscopyPipeline(drivers=drivers, camera_name=camera_name)
    plane = _clean_plane(image)
    dots = _find_dots(plane, pipeline.config)
    if not dots:
        return None
    dot = max(dots, key=lambda found: found.flux)
    # With no clear streak beside the dot, there is no spectrum where one must
    # be, and no tilt to read it at.
    if not pipeline.resolve_global_dispersion_angle(image, [(dot.x, dot.y)]):
        return None
    geometry = DispersionGeometry.from_configuration(pipeline.config)
    if not _can_be_the_star(plane, (dot.x, dot.y), geometry):
        return None
    sigma = measure_trail_width_px(plane, (dot.x, dot.y), geometry)
    along = geometry.zero_order_offset_px + np.arange(geometry.expected_length_px)
    across = np.arange(-geometry.extraction_radius, geometry.extraction_radius + 1)
    vector = geometry.dispersion_vector
    xs = dot.x + along[:, None] * vector[0] - across * vector[1]
    ys = dot.y + along[:, None] * vector[1] + across * vector[0]
    # The pixels as they are, so that none is made darker by its neighbors.
    ridge = map_coordinates(plane, [ys, xs], order=0, cval=0.0).max(axis=1)
    # A spectrum that leaves the frame may have its brightest part outside.
    height, width = plane.shape
    line_x, line_y = dot.x + along * vector[0], dot.y + along * vector[1]
    on_frame = bool(((line_x >= 0) & (line_x <= width - 1) & (line_y >= 0) & (line_y <= height - 1)).all())
    # The middle of three steps, so that one hot pixel is not the spectrum.
    peak = float(median_filter(ridge, 3).max()) if on_frame and ridge.size else 0.0
    return _SpectrumReading(
        x=dot.x, y=dot.y, peak_adu=peak or None, width_px=None if sigma is None else sigma * FWHM_PER_SIGMA
    )


def _session_frames(target: Target, frame: FrameRecord) -> list[FrameRecord]:
    """List the frames taken with this one, without a long pause, up to it.

    Returns
    -------
    session : `list` [`FrameRecord`]
        Oldest first, ending with the frame itself. Empty for a frame with no
        date.
    """
    end = frame.capture._started_unix
    if end is None:
        return []
    session, setting = [frame], capture_setting_key(frame)
    dated = [f for f in target.frames if f.capture._started_unix is not None and frame_is_spectral(f)]
    for other in sorted(dated, key=lambda f: f.capture._started_unix or 0.0, reverse=True):
        started = other.capture._started_unix or 0.0
        if started >= end or capture_setting_key(other) != setting:
            continue
        if (session[-1].capture._started_unix or 0.0) - started > resolve(DRIFT_GAP_SECONDS).value:
            break
        session.append(other)
    return session[::-1]


def spectrum_peak_fraction(frame: FrameRecord, drivers: Drivers | None = None) -> float | None:
    """Measure how close a frame's brightest spectrum comes to the limit.

    Parameters
    ----------
    frame : `FrameRecord`
        A spectral frame.
    drivers : `Drivers`, optional
        The outside services the caller chose.

    Returns
    -------
    fraction : `float` or `None`
        The brightest part of the spectrum over the camera's clip ceiling.
        `None` when the file is missing, or the spectrum was not found or runs
        off the frame.
    """
    try:
        changed_ns = os.stat(frame.path).st_mtime_ns
    except FileNotFoundError:
        return None
    reading = _read(frame.path, changed_ns, configured_camera_name(frame.capture.camera), drivers)
    if reading is None or reading.peak_adu is None:
        return None
    return reading.peak_adu / build_applied_camera_profile(frame.capture.camera).clip_ceiling_adu


def check_spectral_frame(target: Target, path: str, drivers: Drivers | None = None) -> SpectralFrameCheck:
    """Look at the brightest spectrum of a frame.

    Parameters
    ----------
    target : `Target`
        The target the frame belongs to.
    path : `str`
        The frame's file.
    drivers : `Drivers`, optional
        The outside services the caller chose.

    Returns
    -------
    check : `SpectralFrameCheck`
        With no values when `path` is no spectral frame of the target, shows
        no star, or its brightest dot cannot be the star.

    Raises
    ------
    NotFoundError
        If the file of the target's frame does not exist.
    """
    frame = next((f for f in target.frames if f.path == path), None)
    if frame is None or not frame_is_spectral(frame):
        return SpectralFrameCheck()
    try:
        changed_ns = os.stat(path).st_mtime_ns
    except FileNotFoundError as error:
        raise NotFoundError(f"Image not found at {path}") from error
    # The frame's own camera decides the settings, as for a stack in the
    # spectroscopy runner. The frames of a session share it.
    camera_name = configured_camera_name(frame.capture.camera)
    reading = _read(path, changed_ns, camera_name, drivers)
    if reading is None:
        return SpectralFrameCheck()
    limit = build_applied_camera_profile(frame.capture.camera).clip_ceiling_adu
    session = [f for f in _session_frames(target, frame) if os.path.exists(f.path)]
    earliest = (
        _read(f.path, os.stat(f.path).st_mtime_ns, camera_name, drivers) for f in session[:_START_TRIES]
    )
    start = next((found for found in earliest if found is not None), None)
    drift = None if start is None else float(np.hypot(reading.x - start.x, reading.y - start.y))
    return SpectralFrameCheck(
        brightness_percent=None if reading.peak_adu is None else 100.0 * reading.peak_adu / limit,
        width_px=reading.width_px,
        drift_px=drift,
    )
