"""Tests of `measure_frame_batch` against the one-star-at-a-time loop.

The batch step must give the numbers that `refine_star_centroid` followed by
`measure_aperture_photometry` gives, star by star, to a relative difference of
1e-10. The scene is a simulated frame with close pairs (so neighbor masking
and crowding act), saturated stars, stars at the frame edge and a few stars
whose centroid refinement is refused.
"""

import math

import numpy as np
import pytest

from astrometricslib.foundation.parameters import ResolvedValue
from astrometricslib.models.tuned_parameter import TunedParameter
from astrometricslib.pipelines.photometry.pre_processing import batch_aperture_photometry as batch_module
from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    BATCH_WORKING_MEMORY_BYTES,
    chunk_star_count,
    measure_frame_batch,
    resolve_geometry,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    measure_aperture_photometry,
    refine_star_centroid,
)
from astrometricslib.pipelines.shared.neighbor_masking import NeighborField

SATURATION_ADU = 60000.0
NOISE = DetectorNoise(gain_e_per_adu=0.8, read_noise_e=2.2)
SKY_ADU = 800.0
STAR_WIDTH_SIGMA_PX = 1.5


def build_scene(seed: int = 7) -> dict:
    """Make a frame with stars, close pairs, saturated stars and edge stars.

    Parameters
    ----------
    seed : `int`, optional
        The random seed.

    Returns
    -------
    scene : `dict`
        The frame (``data``), the true star positions and peaks (``truth_x``,
        ``truth_y``, ``truth_peak``), the start positions given to the
        measurement (``start_x``, ``start_y``), and ``refine`` flags.
    """
    rng = np.random.default_rng(seed)
    height, width = 320, 400
    columns = rng.uniform(5, width - 5, 150)
    rows = rng.uniform(5, height - 5, 150)
    peaks = 10 ** rng.uniform(2.0, 4.0, 150)
    # A close pair, a bright star beside a faint one, in the open field.
    columns = np.append(columns, [200.0, 207.3, 120.0, 125.2])
    rows = np.append(rows, [160.0, 161.5, 80.0, 84.0])
    peaks = np.append(peaks, [30000.0, 900.0, 9000.0, 4000.0])
    # A saturated star, two stars on the frame edge and one star on the edge
    # of the ring's reach.
    columns = np.append(columns, [60.0, 3.0, width - 4.0, 14.0])
    rows = np.append(rows, [60.0, 100.0, 200.0, 250.0])
    peaks = np.append(peaks, [90000.0, 5000.0, 5000.0, 6000.0])

    row_grid, column_grid = np.mgrid[0:height, 0:width]
    data = np.full((height, width), SKY_ADU)
    for column, row, peak in zip(columns, rows, peaks, strict=True):
        data += peak * np.exp(
            -((column_grid - column) ** 2 + (row_grid - row) ** 2) / (2 * STAR_WIDTH_SIGMA_PX**2)
        )
    data = rng.normal(data, 8.0)
    data = np.minimum(data, 65535.0)

    start_x = columns + rng.normal(0.0, 0.3, columns.size)
    start_y = rows + rng.normal(0.0, 0.3, rows.size)
    refine = rng.random(columns.size) > 0.2
    return {
        "data": data,
        "truth_x": columns,
        "truth_y": rows,
        "truth_peak": peaks,
        "start_x": start_x,
        "start_y": start_y,
        "refine": refine,
    }


def measure_with_loop(scene: dict, neighbors: NeighborField | None) -> dict[str, np.ndarray]:
    """Measure every star one at a time with the existing functions.

    Parameters
    ----------
    scene : `dict`
        The scene from `build_scene`.
    neighbors : `NeighborField` or `None`
        The detected stars, or `None` for no masking.

    Returns
    -------
    fields : `dict` [`str`, `numpy.ndarray`]
        The loop's results, named as `FrameBatchMeasurement` names them.
    """
    keys = (
        "x",
        "y",
        "flux_adu",
        "flux_error_adu",
        "peak_adu",
        "is_saturated",
        "nearest_neighbor_distance_px",
        "nearest_neighbor_flux_ratio",
        "masked_sky_fraction",
        "crowded",
        "centroid_refined",
    )
    rows: dict[str, list] = {key: [] for key in keys}
    for x, y, refine in zip(scene["start_x"], scene["start_y"], scene["refine"], strict=True):
        if refine:
            position = refine_star_centroid(scene["data"], x, y, saturation_threshold_adu=SATURATION_ADU)
        else:
            position = None
        measured_x = position.x if position is not None else x
        measured_y = position.y if position is not None else y
        measurement = measure_aperture_photometry(
            scene["data"],
            measured_x,
            measured_y,
            saturation_threshold_adu=SATURATION_ADU,
            noise=NOISE,
            neighbors=neighbors,
        )
        rows["x"].append(measured_x)
        rows["y"].append(measured_y)
        rows["centroid_refined"].append(position is not None and position.is_refined)
        rows["flux_adu"].append(measurement.net_flux_adu)
        rows["flux_error_adu"].append(measurement.flux_error_adu)
        rows["peak_adu"].append(measurement.peak_adu)
        rows["is_saturated"].append(measurement.is_saturated)
        rows["nearest_neighbor_distance_px"].append(measurement.nearest_neighbor_distance_px)
        rows["nearest_neighbor_flux_ratio"].append(measurement.nearest_neighbor_flux_ratio)
        rows["masked_sky_fraction"].append(measurement.masked_sky_fraction)
        rows["crowded"].append(measurement.crowded)
    return {key: np.array(values) for key, values in rows.items()}


def detections_of(scene: dict) -> NeighborField:
    """Make the detected-star list a frame's finder would give for the scene.

    Parameters
    ----------
    scene : `dict`
        The scene from `build_scene`.

    Returns
    -------
    field : `NeighborField`
        Every true star, at its true position, with its true peak.
    """
    return NeighborField(
        np.column_stack([scene["truth_x"], scene["truth_y"]]),
        scene["truth_peak"].astype(float),
    )


def max_relative_difference(batch_values: np.ndarray, loop_values: np.ndarray) -> float:
    """Find the largest relative difference between two arrays.

    A NaN in both arrays at one place counts as a match.

    Parameters
    ----------
    batch_values, loop_values : `numpy.ndarray`
        The two arrays.

    Returns
    -------
    difference : `float`
        The largest ``|a - b| / max(|b|, 1)`` over the entries, and infinity
        when a NaN meets a number.
    """
    both_nan = np.isnan(batch_values.astype(float)) & np.isnan(loop_values.astype(float))
    if np.any(np.isnan(batch_values.astype(float)) != np.isnan(loop_values.astype(float))):
        return math.inf
    keep = ~both_nan
    if not keep.any():
        return 0.0
    a, b = batch_values.astype(float)[keep], loop_values.astype(float)[keep]
    return float(np.max(np.abs(a - b) / np.maximum(np.abs(b), 1.0)))


@pytest.mark.parametrize("with_neighbors", [False, True])
def test_batch_matches_the_per_star_loop(with_neighbors: bool) -> None:
    """The batch gives the loop's numbers to a relative 1e-10, star by star."""
    scene = build_scene()
    neighbors = detections_of(scene) if with_neighbors else None
    loop = measure_with_loop(scene, neighbors)
    batch = measure_frame_batch(
        scene["data"],
        scene["start_x"],
        scene["start_y"],
        scene["refine"],
        saturation_threshold_adu=SATURATION_ADU,
        noise=NOISE,
        neighbors=neighbors,
    )

    for name, loop_values in loop.items():
        assert max_relative_difference(getattr(batch, name), loop_values) < 1e-10, name
    # The scene must exercise the cases the test is for.
    assert batch.is_saturated.any()
    assert (~batch.was_measured).any()
    assert (~batch.centroid_refined & scene["refine"]).any()
    if with_neighbors:
        assert batch.crowded.any()
        assert (batch.masked_sky_fraction > 0).any()


def test_batch_matches_the_loop_with_chunks_of_a_few_stars(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tiny memory budget makes many chunks and gives the same numbers."""
    scene = build_scene(seed=11)
    neighbors = detections_of(scene)
    loop = measure_with_loop(scene, neighbors)
    monkeypatch.setattr(batch_module, "resolve", lambda parameter: _budget_override(parameter, 3 * 1024**2))
    geometry = resolve_geometry()
    assert chunk_star_count(geometry) < 40
    batch = measure_frame_batch(
        scene["data"],
        scene["start_x"],
        scene["start_y"],
        scene["refine"],
        saturation_threshold_adu=SATURATION_ADU,
        noise=NOISE,
        neighbors=neighbors,
    )

    for name, loop_values in loop.items():
        assert max_relative_difference(getattr(batch, name), loop_values) < 1e-10, name


def _budget_override(parameter: TunedParameter, budget_bytes: int) -> ResolvedValue:
    """Resolve a parameter, but give the memory budget the value asked for.

    Parameters
    ----------
    parameter : `TunedParameter`
        The parameter to resolve.
    budget_bytes : `int`
        The budget to give `BATCH_WORKING_MEMORY_BYTES`.

    Returns
    -------
    resolved : `ResolvedValue`
        The resolved value, with the budget replaced.
    """
    from astrometricslib.foundation.parameters import resolve as real_resolve

    resolved = real_resolve(parameter)
    if parameter.name == BATCH_WORKING_MEMORY_BYTES.name:
        return resolved.model_copy(update={"value": budget_bytes})
    return resolved


def test_batch_matches_the_loop_with_other_radii() -> None:
    """Radii that are not whole numbers give the loop's numbers."""
    scene = build_scene(seed=5)
    neighbors = detections_of(scene)
    radius, inner, outer = 3.7, 6.3, 11.4
    expected = []
    for x, y, refine in zip(scene["start_x"], scene["start_y"], scene["refine"], strict=True):
        position = (
            refine_star_centroid(scene["data"], x, y, saturation_threshold_adu=SATURATION_ADU)
            if refine
            else None
        )
        measured_x, measured_y = (position.x, position.y) if position is not None else (x, y)
        measurement = measure_aperture_photometry(
            scene["data"],
            measured_x,
            measured_y,
            radius,
            inner,
            outer,
            saturation_threshold_adu=SATURATION_ADU,
            noise=NOISE,
            neighbors=neighbors,
        )
        expected.append((
            measurement.net_flux_adu,
            measurement.flux_error_adu,
            measurement.masked_sky_fraction,
        ))
    expected_array = np.array(expected)
    batch = measure_frame_batch(
        scene["data"],
        scene["start_x"],
        scene["start_y"],
        scene["refine"],
        saturation_threshold_adu=SATURATION_ADU,
        noise=NOISE,
        neighbors=neighbors,
        radius=radius,
        annulus_inner=inner,
        annulus_outer=outer,
    )

    assert max_relative_difference(batch.flux_adu, expected_array[:, 0]) < 1e-10
    assert max_relative_difference(batch.flux_error_adu, expected_array[:, 1]) < 1e-10
    assert max_relative_difference(batch.masked_sky_fraction, expected_array[:, 2]) < 1e-10


def test_the_memory_budget_gives_fewer_stars_per_chunk_for_a_wider_window() -> None:
    """A wider ring needs more bytes a star, so a chunk holds fewer."""
    narrow = chunk_star_count(resolve_geometry())
    wide = chunk_star_count(resolve_geometry(radius=8.0, annulus_inner=14.0, annulus_outer=24.0))

    assert 1 <= wide < narrow


def test_stars_without_refinement_keep_the_mapped_position() -> None:
    """A star flagged not to refine is measured where the map puts it."""
    scene = build_scene()
    refine = np.zeros(scene["start_x"].size, dtype=bool)
    batch = measure_frame_batch(
        scene["data"],
        scene["start_x"],
        scene["start_y"],
        refine,
        saturation_threshold_adu=SATURATION_ADU,
        noise=NOISE,
    )

    assert np.array_equal(batch.x, scene["start_x"])
    assert np.array_equal(batch.y, scene["start_y"])
    assert not batch.centroid_refined.any()


def test_an_empty_star_list_gives_empty_arrays() -> None:
    """No stars gives arrays of length zero, not an error."""
    scene = build_scene()
    empty = np.zeros(0)
    batch = measure_frame_batch(
        scene["data"], empty, empty, empty.astype(bool), saturation_threshold_adu=SATURATION_ADU
    )

    assert batch.flux_adu.shape == (0,)


def test_mismatched_arrays_are_refused() -> None:
    """Arrays of different lengths are a mistake, not a broadcast."""
    scene = build_scene()
    with pytest.raises(ValueError, match="same length"):
        measure_frame_batch(
            scene["data"],
            np.zeros(3),
            np.zeros(4),
            np.zeros(3, dtype=bool),
            saturation_threshold_adu=SATURATION_ADU,
        )
