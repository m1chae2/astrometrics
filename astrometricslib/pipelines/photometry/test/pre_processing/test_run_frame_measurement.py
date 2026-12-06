"""Tests of the frame-wide centroid check in `run_frame_measurement`.

A frame whose stars each appear twice (a jolt during the exposure) puts every
star's own centroid between its two images, about the same distance from the
sky map's position. Re-centering then gives some stars one aperture and the
rest another. The check must keep such a frame at the sky map's positions and
leave an ordinary frame alone.
"""

import numpy as np

from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    FrameBatchMeasurement,
    measure_frame_batch,
)
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    frame_centroids_are_biased,
)

SATURATION_ADU = 60000.0
SKY_ADU = 800.0
STAR_SIGMA_PX = 1.5
STAR_COLUMNS = np.arange(30.0, 270.0, 30.0)
STAR_ROWS = np.arange(30.0, 270.0, 30.0)


def build_frame(second_image_offset_px: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Make a frame of bright stars, each with an optional second image.

    Parameters
    ----------
    second_image_offset_px : `float`
        How far the second image lies from the first, along both axes. Zero
        gives single stars.

    Returns
    -------
    data, x, y : `numpy.ndarray`
        The frame, and the first image's column and row of each star (the
        sky map's position).
    """
    columns, rows = np.meshgrid(STAR_COLUMNS, STAR_ROWS)
    columns, rows = columns.ravel(), rows.ravel()
    row_grid, column_grid = np.mgrid[0:300, 0:300]
    data = np.full((300, 300), SKY_ADU)
    for column, row in zip(columns, rows, strict=True):
        images = [(column, row, 16000.0)]
        if second_image_offset_px:
            images.append((column - second_image_offset_px, row - second_image_offset_px, 12000.0))
        for image_column, image_row, peak in images:
            data += peak * np.exp(
                -((column_grid - image_column) ** 2 + (row_grid - image_row) ** 2) / (2 * STAR_SIGMA_PX**2)
            )
    return np.random.default_rng(3).normal(data, 5.0), columns + 0.1, rows - 0.1


def measure(data: np.ndarray, x: np.ndarray, y: np.ndarray) -> FrameBatchMeasurement:
    """Measure every star with re-centering on.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame.
    x, y : `numpy.ndarray`
        The sky map's positions.

    Returns
    -------
    batch : `FrameBatchMeasurement`
        The batch measurement.
    """
    return measure_frame_batch(
        data, x, y, np.ones(len(x), dtype=bool), saturation_threshold_adu=SATURATION_ADU
    )


def test_ordinary_frame_is_not_biased() -> None:
    """Single stars re-center within a fraction of a pixel."""
    data, x, y = build_frame(0.0)
    batch = measure(data, x, y)
    assert batch.centroid_refined.all()
    assert not frame_centroids_are_biased(batch, x, y)


def test_double_image_frame_is_biased() -> None:
    """Stars seen twice pull every centroid about 1 px off the map."""
    data, x, y = build_frame(2.0)
    batch = measure(data, x, y)
    assert batch.centroid_refined.any()
    assert frame_centroids_are_biased(batch, x, y)


def test_frame_with_no_recentered_star_is_not_biased() -> None:
    """A frame with nothing re-centered has no centroid to doubt."""
    data, x, y = build_frame(2.0)
    batch = measure_frame_batch(
        data, x, y, np.zeros(len(x), dtype=bool), saturation_threshold_adu=SATURATION_ADU
    )
    assert not frame_centroids_are_biased(batch, x, y)
