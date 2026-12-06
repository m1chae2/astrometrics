"""Purpose: Measure a synthetic frame the way a photometry worker does.

Description: A photometry worker places every star of the run's list through
its frame's own sky map and measures all of them at once
(`run_frame_measurement.measure_frame`). A test that knows where its stars are
in the reference frame (in pixels) calls `measure_reference_stars` with those
pixels and the frame's `FrameMapping`: the stars are turned into sky
positions with the reference frame's map, and the frame is measured exactly as
a worker measures it.
"""

from collections.abc import Sequence
from typing import Any

import numpy as np

from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import FrameMapping
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    FrameJob,
    SessionMeasurementSetup,
    measure_frame,
)
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField

__all__ = ["measure_reference_stars"]


def measure_reference_stars(
    path: str,
    reference_positions: Sequence[tuple[float, float]],
    mapping: FrameMapping,
    saturation_threshold_adu: float,
    noise: DetectorNoise,
    neighbors: NeighborField | None = None,
    refine_centroid: bool = True,
) -> dict[str, Any]:
    """Measure stars given by their pixel in the reference frame, in one frame.

    Parameters
    ----------
    path : `str`
        The frame file.
    reference_positions : `Sequence` [`tuple` [`float`, `float`]]
        Each star's ``(x, y)`` in the reference frame, 0-based pixels. A
        position that is not finite is a star the sky map cannot place.
    mapping : `FrameMapping`
        The reference frame's sky map and this frame's.
    saturation_threshold_adu : `float`
        A pixel at or above this counts as saturated.
    noise : `DetectorNoise`
        The gain and read noise.
    neighbors : `NeighborField`, optional
        The reference frame's detected stars.
    refine_centroid : `bool`, optional
        Whether every star is re-centered on its own centroid.

    Returns
    -------
    outcome : `dict`
        The outcome of `measure_frame`: ``status`` and ``measurement`` (a
        `FrameMeasurement` with one entry per star, in the order given) or
        ``error``.
    """
    positions = np.asarray(reference_positions, dtype=float).reshape(-1, 2)
    sky = np.asarray(mapping.reference_wcs.all_pix2world(positions, 0), dtype=float)
    setup = SessionMeasurementSetup(
        right_ascension_deg=sky[:, 0],
        declination_deg=sky[:, 1],
        refine_centroid=np.full(len(positions), refine_centroid, dtype=bool),
        reference_neighbors=neighbors,
        saturation_threshold_adu=float(saturation_threshold_adu),
        noise=noise,
    )
    return measure_frame(FrameJob(path, 0, 1, mapping), setup)
