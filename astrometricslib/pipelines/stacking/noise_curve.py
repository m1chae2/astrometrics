"""Purpose: Measure how much clearer a stack gets as frames are added.

Description: `measure_target_noise_curve` is the owner of
`processing.stacking.measure_noise_curve`. It answers "do more frames still
help this target?" from the frames themselves, where the forecast
(`noise_forecast`) answers from stored numbers.

The frames are lined up once and stacked in parts: all of them, half, a
quarter and so on (`PartialStacks` in the Siril driver). The parts share one
pixel grid, so the same circles of empty sky and the same stars are measured
in each.

A faint star's signal-to-noise ratio in a circle of fixed size is its light
over the noise of the empty sky. Its true light is the same in every part, and
only the scale of the image changes. So each part needs two numbers:

* the scale: the middle of the ratios of the reference stars' light in this
  part to their light in the full stack;
* the noise: the spread of the light sums in the circles of empty sky.

The library's noise measurement (`stack_noise`) works the same way with 100
circles, which is right to about 12 percent. A curve needs a smaller error,
so this uses every free place on a grid, some thousands. The sums, the mask of
faint sources and the distances are the same code.

The frames are added in mixed order. In the order they were taken, a change of
the sky during the night looks like a gain or a loss of more frames. On 117
frames of M 31 the last doubling gave 42 percent in the order taken and 22
percent mixed, measured on the same pixel grid with the same circles
(2026-12-28).

What does not average away counts as noise: a flat that does not fit, and faint
light in the field such as the outer parts of a galaxy. That is on purpose,
because it hides a faint star just as random noise does.
"""

import logging
import math
import os
import tempfile
from collections.abc import Callable

import numpy as np
from scipy.spatial import cKDTree

from astrometricslib._internal.drivers.batch_calibration import choose_batch_calibration, choose_flat_bias
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib._internal.drivers.fits_access import frame_uses_color_filter_array
from astrometricslib._internal.drivers.siril.stacking.partial_stacks import PartialStacks, PartialStacksInput
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError, ProcessingError
from astrometricslib.foundation.paths import siril_work_directory
from astrometricslib.foundation.run_abandonment import raise_if_abandoned
from astrometricslib.models.processing_results import NoiseCurve, NoiseCurvePoint
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.shared.frame_choice import FrameChoice
from astrometricslib.pipelines.stacking.post_processing.aperture_placement import (
    analyze_faint_sources,
    aperture_separation_px,
    edge_margin_px,
    faint_source_clearance_px,
    star_clearance_px,
)
from astrometricslib.pipelines.stacking.post_processing.stack_image import (
    read_stack_plane,
    signed_aperture_sum,
)
from astrometricslib.pipelines.stacking.processing.group_alignment import detect_star_centroids
from astrometricslib.utilities.robust_statistics import robust_sigma

__all__ = ["measure_target_noise_curve", "part_sizes"]

logger = logging.getLogger(__name__)

# The seed of the mixed order and of the error estimate, so that the same
# frames give the same answer every time.
_SEED = 1

# Two parts, the second twice the first, need at least this many frames.
_MINIMUM_FRAMES = 4

# The circles of empty sky stand on a grid this many times closer than the
# library's noise circles. The circles still do not touch, only their sky
# rings overlap. It about doubles their number.
_GRID_DENSITY = 1.5

# Fewer circles or stars than this give an error of the last doubling above
# about 10 percent, too large to answer the question.
_MINIMUM_SKY_CIRCLES = 300
_MINIMUM_REFERENCE_STARS = 10

# How many of the brightest unsaturated stars are looked at for the scale.
_REFERENCE_STAR_CANDIDATES = 400

# All stars found keep their distance from the circles, up to this many.
_MASKED_STARS = 20000

# How many times the circles and stars are drawn again for the error.
_ERROR_DRAWS = 200


def part_sizes(frame_count: int) -> list[int]:
    """Give the frame counts of the curve: halved again and again.

    Parameters
    ----------
    frame_count : `int`
        All the frames.

    Returns
    -------
    sizes : `list` [`int`]
        The counts, smallest first, down to 2 or 3 frames.
    """
    sizes = [frame_count]
    while sizes[-1] // 2 >= 2:
        sizes.append(sizes[-1] // 2)
    return sizes[::-1]


def measure_target_noise_curve(
    target: Target,
    frames: FrameChoice | None,
    *,
    calibration: Callable[[], CalibrationLibrary],
    config: AppConfiguration,
) -> NoiseCurve:
    """Measure how the signal-to-noise ratio grows with the frames.

    Parameters
    ----------
    target : `Target`
        The target. It is not changed.
    frames : `FrameChoice` or `None`
        The frames (see `stack_request.frames_for_stack`).
    calibration : `~collections.abc.Callable`
        Gives the library of calibration frames.
    config : `AppConfiguration`
        The settings, which name the Siril program.

    Returns
    -------
    curve : `NoiseCurve`
        The points and the gain of the last doubling.

    Raises
    ------
    InvalidArgumentError
        If the frames are spectra or color pictures, or are fewer than four.
    ProcessingError
        If Siril fails or takes too long, or the picture has too few stars or
        too little empty sky to measure.
    """
    from astrometricslib.pipelines.stacking.stack_request import frames_for_stack

    chosen, kind = frames_for_stack(target, frames)
    if kind == "spectral":
        raise InvalidArgumentError("The noise curve works for images, not for spectra.")
    chosen, notes = _largest_group(chosen)
    if len(chosen) < _MINIMUM_FRAMES:
        raise InvalidArgumentError(
            f"The noise curve needs at least {_MINIMUM_FRAMES} frames with the same settings; "
            f"{target.id} has {len(chosen)}."
        )
    if frame_uses_color_filter_array(chosen[0].path):
        raise InvalidArgumentError("The noise curve works for mono cameras, not for color cameras.")
    # In the order of their paths first, so the mixed order does not depend on
    # the order the caller gave.
    chosen.sort(key=lambda frame: frame.path)
    generator = np.random.default_rng(_SEED)
    mixed = [chosen[index].path for index in generator.permutation(len(chosen))]
    files, calibration_notes = _choose_files(calibration(), chosen, mixed)
    notes += calibration_notes

    exposure_s = chosen[0].capture.exposure_s or 0.0
    with tempfile.TemporaryDirectory(prefix="noise_curve_", dir=siril_work_directory()) as folder:
        stacks = PartialStacks(folder, files, config.get_siril_executable() or "")
        logger.info("Lining up %d frames of %s", len(chosen), target.id)
        aligned = stacks.align()
        if aligned < _MINIMUM_FRAMES:
            raise ProcessingError(f"Siril could line up only {aligned} of {len(chosen)} frames.")
        if aligned < len(chosen):
            notes.append(f"{len(chosen) - aligned} frames could not be lined up and were left out.")
        sizes = part_sizes(aligned)
        raise_if_abandoned()
        logger.info("Stacking %s frames", ", ".join(str(size) for size in sizes))
        paths = stacks.stack(sizes, aligned)
        logger.info("Measuring %d stacks", len(paths))
        ratios, draws = _measure_parts(paths)

    # Compare with a full doubling, even when the count is odd.
    doublings = math.log2(sizes[-1] / sizes[-2])
    errors = [None, *np.std(draws, axis=0)[1:].tolist()]
    gains = (draws[:, -1] / draws[:, -2]) ** (1 / doublings)
    return NoiseCurve(
        points=[
            NoiseCurvePoint(
                frame_count=size,
                exposure_s=size * exposure_s,
                relative_signal_to_noise=float(ratio),
                relative_signal_to_noise_err=error,
            )
            for size, ratio, error in zip(sizes, ratios, errors, strict=True)
        ],
        last_doubling_gain=float((ratios[-1] / ratios[-2]) ** (1 / doublings) - 1),
        last_doubling_gain_err=float(np.std(gains)),
        notes=notes,
    )


def _largest_group(frames: list[FrameRecord]) -> tuple[list[FrameRecord], list[str]]:
    """Keep the largest group of frames that share their camera settings.

    Parameters
    ----------
    frames : `list` [`FrameRecord`]
        Frames of one camera, optic and filter.

    Returns
    -------
    group : `list` [`FrameRecord`]
        The frames that share exposure, gain, offset and binning.
    notes : `list` [`str`]
        How many frames were left out, or nothing.
    """
    groups: dict[tuple[object, ...], list[FrameRecord]] = {}
    for frame in frames:
        capture = frame.capture
        key = (capture.exposure_s, capture.gain, capture.offset or 0, capture.binning)
        groups.setdefault(key, []).append(frame)
    group = max(groups.values(), key=len)
    left_out = len(frames) - len(group)
    if not left_out:
        return group, []
    counted = "1 frame" if left_out == 1 else f"{left_out} frames"
    was = "was" if left_out == 1 else "were"
    return group, [f"{counted} with another exposure, gain, offset or binning {was} left out."]


def _choose_files(
    library: CalibrationLibrary, frames: list[FrameRecord], lights: list[str]
) -> tuple[PartialStacksInput, list[str]]:
    """Choose the calibration frames the way the stacker does.

    Parameters
    ----------
    library : `CalibrationLibrary`
        The library of calibration frames.
    frames : `list` [`FrameRecord`]
        The light frames.
    lights : `list` [`str`]
        Their paths, in the order they are added.

    Returns
    -------
    files : `PartialStacksInput`
        The files for Siril.
    notes : `list` [`str`]
        What is missing, or fits only roughly.
    """
    chosen = choose_batch_calibration(library, frames, lights, flag_log_level=logging.DEBUG)
    flat_bias = choose_flat_bias(
        library, chosen.camera, chosen.binning, chosen.flat, len(chosen.flat.frames), chosen.bias
    )
    notes = []
    for name, selection in (("dark", chosen.dark), ("bias", chosen.bias), ("flat", chosen.flat)):
        notes += [*selection.blocking_flags, *selection.flags]
        if not selection.frames and not selection.blocking_flags:
            notes.append(f"No {name} frames fit these frames.")
    files = PartialStacksInput(
        lights=lights,
        darks=chosen.dark.frames,
        biases=chosen.bias.frames,
        flats=chosen.flat.frames,
        flat_biases=flat_bias.frames,
    )
    return files, [*notes, *flat_bias.notes]


def _measure_parts(paths: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Measure the signal-to-noise ratio of each part against the first.

    Parameters
    ----------
    paths : `list` [`str`]
        The stacks, fewest frames first, on one pixel grid.

    Returns
    -------
    ratios : `numpy.ndarray`
        The ratio of each part to the first one's.
    draws : `numpy.ndarray`
        The same with the circles and stars drawn again at random, one row
        for each draw. Their spread is the error.

    Raises
    ------
    ProcessingError
        If there are too few stars or too little empty sky.
    """
    deepest = _read_plane(paths[-1])
    reference, sky = _choose_places(deepest)
    star_light, sky_light = [], []
    for path in paths:
        raise_if_abandoned()
        plane = deepest if path == paths[-1] else _read_plane(path)
        star_light.append(_sum_circles(plane, reference))
        sky_light.append(_sum_circles(plane, sky))
    stars, empty = np.array(star_light), np.array(sky_light)
    # A place counts only when it could be measured in every part.
    stars = stars[:, (np.isfinite(stars) & (stars > 0)).all(axis=0)]
    empty = empty[:, np.isfinite(empty).all(axis=0)]
    if stars.shape[1] < _MINIMUM_REFERENCE_STARS or empty.shape[1] < _MINIMUM_SKY_CIRCLES:
        raise ProcessingError(
            f"Too little to measure in this field: {stars.shape[1]} stars standing alone and "
            f"{empty.shape[1]} circles of empty sky."
        )
    scales = stars / stars[-1]

    def signal_to_noise(star_picks: np.ndarray, sky_picks: np.ndarray) -> np.ndarray:
        """Give each part's ratio, over the first part's.

        Returns
        -------
        ratios : `numpy.ndarray`
            One number for each part.
        """
        noise = np.array([robust_sigma(row) for row in empty[:, sky_picks]])
        values = np.median(scales[:, star_picks], axis=1) / noise
        return values / values[0]

    generator = np.random.default_rng(_SEED)
    star_count, sky_count = stars.shape[1], empty.shape[1]
    draws = np.array([
        signal_to_noise(
            generator.integers(0, star_count, star_count), generator.integers(0, sky_count, sky_count)
        )
        for _ in range(_ERROR_DRAWS)
    ])
    return signal_to_noise(np.arange(star_count), np.arange(sky_count)), draws


def _read_plane(path: str) -> np.ndarray:
    """Read one part.

    Parameters
    ----------
    path : `str`
        The stack file.

    Returns
    -------
    plane : `numpy.ndarray`
        The picture.

    Raises
    ------
    ProcessingError
        If the file holds no picture.
    """
    plane = read_stack_plane(path, np.float32)
    if plane is None:
        raise ProcessingError(f"Siril wrote no picture in {os.path.basename(path)}.")
    return plane


def _choose_places(plane: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pick stars standing alone and circles of empty sky.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The deepest stack.

    Returns
    -------
    reference, sky : `numpy.ndarray`
        Positions, shape ``(n, 2)`` as (row, column).
    """
    stars = detect_star_centroids(plane, count=_MASKED_STARS, skip_saturated=False)
    reference = detect_star_centroids(plane, count=_REFERENCE_STAR_CANDIDATES, skip_saturated=True)
    if len(stars) < 2 or not len(reference):
        return np.empty((0, 2)), np.empty((0, 2))
    tree = cKDTree(stars)
    # The nearest star is the star itself, so the second one counts.
    reference = reference[tree.query(reference, k=2)[0][:, 1] > star_clearance_px()]
    margin, step = edge_margin_px(), aperture_separation_px() / _GRID_DENSITY
    height, width = plane.shape
    rows, columns = np.arange(margin, height - margin, step), np.arange(margin, width - margin, step)
    sky = np.stack(np.meshgrid(rows, columns, indexing="ij"), axis=-1).reshape(-1, 2)
    sky = sky[tree.query(sky)[0] > star_clearance_px()]
    nearest_pixel = np.round(sky).astype(int)
    distance = analyze_faint_sources(plane).distance[nearest_pixel[:, 0], nearest_pixel[:, 1]]
    return reference, sky[distance > faint_source_clearance_px()]


def _sum_circles(plane: np.ndarray, places: np.ndarray) -> np.ndarray:
    """Add up the light in a circle at each place, minus the sky around it.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The picture.
    places : `numpy.ndarray`
        Positions as (row, column).

    Returns
    -------
    sums : `numpy.ndarray`
        The sums; not a number where a circle cannot be measured.
    """
    sums = (signed_aperture_sum(plane, column, row) for row, column in places)
    return np.array([np.nan if value is None else value for value in sums], dtype=float)
