"""Purpose: Say how a new picture of a spectrum came out, while it is taken.

Description: A night's pictures of stars are judged by the shape of their
stars, which says nothing about a frame taken through a grating. Here the
brightest star's spectrum is looked at instead: how close it comes to the
camera's limit, how wide it is, and how far the star has moved.

The dot, the tilt and the width are found with the pipeline's own functions.
Reading a frame takes seconds, so what was read is kept in memory for as long
as the file does not change.
"""

from __future__ import annotations

import functools
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from scipy.ndimage import map_coordinates, median_filter

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.quality.spectral_frame_check import SpectralFrameCheck
from astrometricslib.pipelines.shared.applied_camera_profile import build_applied_camera_profile
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.spectroscopy.pipeline import SpectroscopyPipeline
from astrometricslib.pipelines.spectroscopy.pre_processing.extended_trail import measure_trail_width_px
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import FWHM_PER_SIGMA
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    DispersionGeometry,
    _clean_plane,
    find_zero_order_seeds,
)
from astrometricslib.pipelines.stacking.live_check import DRIFT_GAP_SECONDS
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import capture_setting_key

if TYPE_CHECKING:
    from astrometricslib._internal.drivers.driver_set import Drivers
    from astrometricslib.models.target import FrameRecord, Target

__all__ = ["check_spectral_frame"]

_KEPT_FRAMES = 64


@dataclass(frozen=True)
class _SpectrumReading:
    """What one frame shows of its brightest spectrum."""

    x: float
    y: float
    peak_adu: float | None
    width_px: float | None


@functools.lru_cache(maxsize=_KEPT_FRAMES)
def _read(path: str, _changed_ns: int, drivers: Drivers | None) -> _SpectrumReading | None:
    """Read the brightest spectrum of a frame.

    Returns
    -------
    reading : `_SpectrumReading` or `None`
        `None` when the frame shows no star.
    """
    image = AstrometricsImage(path)
    pipeline = SpectroscopyPipeline(drivers=drivers)
    seeds = find_zero_order_seeds(image, pipeline.config)
    if not seeds:
        return None
    dot = max(seeds, key=lambda seed: seed.flux)
    pipeline.resolve_global_dispersion_angle(image, [(dot.x, dot.y)])
    geometry = DispersionGeometry.from_configuration(pipeline.config)
    plane = _clean_plane(image)
    sigma = measure_trail_width_px(plane, (dot.x, dot.y), geometry)
    along = geometry.zero_order_offset_px + np.arange(geometry.expected_length_px)
    across = np.arange(-geometry.extraction_radius, geometry.extraction_radius + 1)
    vector = geometry.dispersion_vector
    xs = dot.x + along[:, None] * vector[0] - across * vector[1]
    ys = dot.y + along[:, None] * vector[1] + across * vector[0]
    # The pixels as they are, so that none is made darker by its neighbors.
    ridge = map_coordinates(plane, [ys, xs], order=0, cval=0.0).max(axis=1)
    # The middle of three steps, so that one hot pixel is not the spectrum.
    peak = float(median_filter(ridge, 3).max()) if ridge.size else 0.0
    return _SpectrumReading(
        x=dot.x, y=dot.y, peak_adu=peak or None, width_px=None if sigma is None else sigma * FWHM_PER_SIGMA
    )


def _session_start(target: Target, frame: FrameRecord) -> FrameRecord | None:
    """Find the first frame taken with this one, without a long pause.

    Returns
    -------
    first : `FrameRecord` or `None`
        It may be the frame itself. `None` for a frame with no date.
    """
    end = frame.capture._started_unix
    if end is None:
        return None
    first, setting = frame, capture_setting_key(frame)
    dated = [f for f in target.frames if f.capture._started_unix is not None and frame_is_spectral(f)]
    for other in sorted(dated, key=lambda f: f.capture._started_unix or 0.0, reverse=True):
        started = other.capture._started_unix or 0.0
        if started >= end or capture_setting_key(other) != setting:
            continue
        if (first.capture._started_unix or 0.0) - started > resolve(DRIFT_GAP_SECONDS).value:
            break
        first = other
    return first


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
        With no values when `path` is no spectral frame of the target, or
        shows no star.
    """
    frame = next((f for f in target.frames if f.path == path), None)
    if frame is None or not frame_is_spectral(frame):
        return SpectralFrameCheck()
    reading = _read(path, os.stat(path).st_mtime_ns, drivers)
    if reading is None:
        return SpectralFrameCheck()
    limit = build_applied_camera_profile(frame.capture.camera).clip_ceiling_adu
    first = _session_start(target, frame)
    drift = None
    if first is not None and os.path.exists(first.path):
        start = _read(first.path, os.stat(first.path).st_mtime_ns, drivers)
        drift = None if start is None else float(np.hypot(reading.x - start.x, reading.y - start.y))
    return SpectralFrameCheck(
        brightness_percent=None if reading.peak_adu is None else 100.0 * reading.peak_adu / limit,
        width_px=reading.width_px,
        drift_px=drift,
    )
