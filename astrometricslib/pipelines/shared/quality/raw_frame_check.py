"""Purpose: Quick quality check of raw light frames, before any ingestion.

Description: During an observing session the raw frames sit on the
telescope computer or in a staging folder, not yet in the library. This
module measures each frame's stars (how many, how wide, how long the
longest streak is), the sky level (overall and in a grid of boxes), the
saturated pixels, any long straight trail from a satellite or aircraft, and
how far the star field moved since the previous frame. It then flags the
frames that stand out from the rest of the batch: too few or too many
stars, trailed, soft, crossed by a straight trail, or shifted a long way.

Most limits compare a frame with the median of its own batch, so they adapt
to the telescope, the camera and the night. The numeric limits below record
how they were chosen and which data they were checked against. Two limits
are not batch-relative. The saturation level comes from the camera's
profile (a 14-bit camera clips near 16383 ADU, far below a 16-bit camera's
65535 ADU), and the result records where it came from. The straight-trail
detector looks at one frame alone, because a faint trail can lift a frame's
star count without being long enough to trip the streak limit.
"""

import glob
import logging
import os
import statistics
from collections.abc import Sequence
from typing import Any

import numpy as np
from scipy import ndimage

from astrometricslib._internal.drivers.fits_access import open_primary_hdu
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.saturation import resolve_saturation_threshold
from astrometricslib.utilities.robust_statistics import robust_sigma

logger = logging.getLogger(__name__)

DETECTION_SIGMA = TunedParameter(
    name="shared.detection_sigma",
    default=40.0,
    unit="× noise",
    description="Threshold above the noise for a star to be detected in a raw frame check.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D38",
)
"""A bright region must stand this many noise units above the background.

The noise is the spread of the smoothed, background-subtracted frame. At
this level a clean 9-megapixel frame from the 2026-10-02 session held 3,200
to 3,550 bright regions, none longer than 44 pixels, and a frame trailed by
a two-minute drift held 783, one of them 396 pixels long. Lower levels (8
noise units) let the halos of bright stars merge into regions hundreds of
pixels long and flagged clean frames as trailed.
"""

# Stands for the side of a background block, wider than the stars it
# ignores. It follows the star width: the value is a factor times the star
# width the run measured (32 on the reference setup).
BACKGROUND_BLOCK_PIXELS = TunedParameter(
    name="shared.background_block_pixels",
    default=factor_for(32, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Side of the block used to measure the background of a raw frame.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=32,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="STK-D38",
)
"""Side of the square blocks whose medians estimate the sky background.

A block holds a thousand pixels, so a star covering a tenth of it does not
move the median. Block medians took 0.3 s per frame against 4.9 s for a
sliding median filter plus resampling, with the same flags on the
2026-10-02 frames.
"""

SKY_GRID_CELLS_PER_SIDE = TunedParameter(
    name="shared.sky_grid_cells_per_side",
    default=4,
    unit="boxes",
    description="Boxes along each side of the grid that measures how evenly the sky lies across a frame.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888", "M 81", "37 targets, 102 sessions"),
)
"""The sky is measured in this many boxes along each side of the frame."""

SKY_GRID_CLIP_SIGMAS = TunedParameter(
    name="shared.sky_grid_clip_sigmas",
    default=3.0,
    unit="× robust standard deviation",
    description="Blocks this far above a grid box's median are left out of that box's sky level.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D72",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "NGC 6888", "M 81", "37 targets, 102 sessions"),
)
"""Blocks above the box's median by more than this are treated as stars.

Three robust standard deviations is the usual cut for dropping a bright
outlier from a median while keeping the ordinary scatter of sky blocks (99.9%
of a normal spread lies below it on that side).
"""

SKY_GRID_CLIP_PASSES = 5
"""Most clipping passes per grid box; a pass that drops nothing ends early."""

NOISE_SAMPLE_STEP = 3
"""Every this-many pixels is used to estimate the noise, for speed."""

MAXIMUM_STARS_MEASURED = TunedParameter(
    name="shared.maximum_stars_measured",
    default=150,
    unit="stars",
    description="Most stars measured in a raw frame, taking the brightest.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D38",
)
"""Brightest stars used for width and frame-to-frame matching."""

# Stands for the half width of the box that holds a star for its centroid.
# It follows the star width: the value is a factor times the star width the
# run measured (7 on the reference setup).
CENTROID_HALF_BOX_PIXELS = TunedParameter(
    name="shared.centroid_half_box_pixels",
    default=factor_for(7, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Half the side of the box used to find a star centroid.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=7,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="STK-D38",
)
"""Half-width of the box used to measure one star's centre and size."""

LOW_STAR_FRACTION = TunedParameter(
    name="shared.low_star_fraction",
    default=0.5,
    unit="× median",
    description="Fraction of the median star count below which a frame has too few stars.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-34",
)
"""A frame with fewer stars than this fraction of the batch median is flagged.

On 2026-10-02 a typical frame held 3,200 to 3,550 bright regions. The frame
exposed during a two-minute drift held 783, under a quarter of that.
"""

HIGH_STAR_MULTIPLE = TunedParameter(
    name="shared.high_star_multiple",
    default=1.4,
    unit="× median",
    description="Multiple of the median star count above which a frame has too many stars.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-34",
)
"""A frame with more stars than this multiple of the batch median is flagged.

This is a designed value, not one fitted to data. It mirrors the low-count
rule: the low rule flags a count under 0.5 times the median (a drop of a
half), and this one flags a count over 1.4 times the median, a rise large
enough that ordinary scatter between frames cannot reach it (the four clean
M 13 lights held 602 to 635 regions, within 4% of the median). A frame that
crosses it usually has extra bright regions that are not stars, such as a
satellite or aircraft trail, a light leak or a burst of hot pixels. On the
M 13 lights the one frame with a faint trail held 934 regions against a
median of 624 (1.50 times), and no other frame came near the limit.
"""

TRAIL_MULTIPLE = TunedParameter(
    name="shared.trail_multiple",
    default=6.0,
    unit="× median",
    description="Multiple of the median trail length above which a frame is trailed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D40",
)
"""A longest streak above this multiple of the batch median is a trail."""

# Stands for the shortest trail that flags a frame. It follows the star
# width: the value is a factor times the star width the run measured (60 on
# the reference setup).
TRAIL_FLOOR_PIXELS = TunedParameter(
    name="shared.trail_floor_pixels",
    default=factor_for(60, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Shortest trail length that can flag a frame as trailed.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=60,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="STK-D40",
)
"""The shortest streak that can count as a trail, whatever the batch median.

Clean frames of that session had a longest region of 29 to 44 pixels (the
largest bright stars). The trailed frame had one of 396.
"""

SOFT_FWHM_MULTIPLE = TunedParameter(
    name="shared.soft_fwhm_multiple",
    default=1.25,
    unit="× median FWHM",
    description="Multiple of the median star width above which a frame is soft.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D39",
)
"""A frame whose star width exceeds this multiple of the median is soft.

Frames with a 10% wider median star width on 2026-10-02 looked acceptable.
The clearly soft frame (frame 092, 5.4 pixels against 3.75) was 1.43 times
the median.
"""

POINTING_MINIMUM_VOTES = TunedParameter(
    name="shared.pointing_minimum_votes",
    default=15,
    unit="star pairs",
    description="Star pairs that must agree before a frame's pointing is compared with another frame's.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D73",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331", "M 52", "M 31", "M 45"),
)
"""A pointing offset needs this many star pairs that agree on it.

The match counts pairs of stars (150 per frame at most, so 22,500 pairs)
whose offsets fall in one 12-pixel window. On a 3008 x 3008 frame chance
alone puts about 0.4 pairs in such a window, and the raw-frame check's own
limit for a lost match is 5. Frames of NGC 7331 that point at the same field
gave 40 to 140 agreeing pairs; 15 keeps a wide margin over chance and below
the genuine matches (see STK-D73).
"""

SHIFT_FRACTION_OF_WIDTH = TunedParameter(
    name="shared.shift_fraction_of_width",
    default=0.015,
    unit="fraction",
    description="Frame-to-frame shift, as a fraction of the frame width, above which a frame has jumped.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D39",
)
"""A move larger than this share of the frame width is flagged as a jump.

A deliberate dither of a few guide pixels moves the field 5 to 8 pixels
(0.2% of the 3008-pixel width). The field jump of 2026-10-02 moved it 375
pixels (12%).
"""

TRAIL_MIN_DIAGONAL_FRACTION = TunedParameter(
    name="shared.trail_min_diagonal_fraction",
    default=0.25,
    unit="× diagonal",
    description="Shortest trail, as a fraction of the frame diagonal, that is reported.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-34",
)
"""A straight trail must be at least this fraction of the frame diagonal.

Configurable per call (``trail_min_diagonal_fraction``). A quarter of the
diagonal is 1,063 pixels on a 3008 x 3008 frame. Satellite and aircraft
trails usually cross most of a frame. The longest straight chains that stars
and noise line up into on the clean M 13 lights ran 20 to 228 pixels (376
on the spectroscopy frame, where the spectrum itself is a straight streak).
The trailed light gave 3,220 pixels.
"""

# Stands for the side of a trail search block. It follows the star width:
# the value is a factor times the star width the run measured (4 on the
# reference setup).
TRAIL_BLOCK_PIXELS = TunedParameter(
    name="shared.trail_block_pixels",
    default=factor_for(4, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Side of the block used when searching a frame for star trails.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=4,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="STK-34",
)
"""Side of the square blocks averaged before looking for straight trails.

A trail about 4 pixels wide is about one block wide after averaging, so its
signal-to-noise ratio rises by about the block side (4 times) while the frame
shrinks 16-fold, which also makes the line search fast.
"""

TRAIL_THRESHOLD_SIGMA = TunedParameter(
    name="shared.trail_threshold_sigma",
    default=3.0,
    unit="× noise",
    description="Block brightness above the noise that counts as part of a trail.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-34",
)
"""A block counts as bright when it is this many block-noise units high.

The block noise is the robust spread of the block averages. On the M 13
light with the faint trail the trail blocks stood well above this level
(the trail had a peak of about 40 noise units after the smoothing used for
star detection, and block averaging raises its signal-to-noise further),
while pure noise passes it in 0.13% of blocks.
"""

TRAIL_STAR_SIGMA = TunedParameter(
    name="shared.trail_star_sigma",
    default=60.0,
    unit="× noise",
    description="Peak brightness above the noise that counts as a star and is masked from the trail search.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-34",
)
"""Blocks near smoothed values above this many noise units are masked as stars.

The cut-off is above the faint trail on purpose. On the M 13 light with the
trail, the 353 detection regions on the trail had a median peak of 42 noise
units and a 90th percentile of 50. Half of all other regions peaked above
about 95. A lower cut-off (for example the 8 noise units that first came to
mind) masks the trail itself and hides it from the line search.
"""

TRAIL_STAR_MARGIN_BLOCKS = TunedParameter(
    name="shared.trail_star_margin_blocks",
    default=2,
    unit="blocks",
    description="Margin, in blocks, masked around each star in the trail search.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D40",
)
"""Blocks added around each masked star, to cover its halo (8 pixels)."""

TRAIL_ANGLE_STEP_DEGREES = 0.5
"""Spacing of the line angles tried by the line search."""

TRAIL_STRIP_HALF_WIDTH_BLOCKS = TunedParameter(
    name="shared.trail_strip_half_width_blocks",
    default=1.5,
    unit="blocks",
    description="Half the width of the strip that must contain a trail.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D40",
)
"""A bright block lies on a candidate line when it is this close to it."""

TRAIL_MAXIMUM_GAP_BLOCKS = TunedParameter(
    name="shared.trail_maximum_gap_blocks",
    default=4,
    unit="blocks",
    description="Largest gap along a trail that still counts as one trail.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="STK-D40",
)
"""Longest stretch of a trail that may be missing (16 pixels).

Gaps appear where the trail dips below the threshold or passes behind a
masked star. A longer gap ends the trail.
"""

TRAIL_MINIMUM_HIT_FRACTION = TunedParameter(
    name="shared.trail_minimum_hit_fraction",
    default=0.5,
    unit="fraction",
    description="Share of the trail length that must be bright blocks.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D40",
)
"""At least this share of the blocks along a trail must be bright.

The rest may lie under masked stars. This stops a line from being claimed
through a dense star field that happens to be masked end to end.
"""

TRAIL_CANDIDATE_LINES = 5
"""How many of the strongest lines in the line search are checked in full."""

TRAIL_MAXIMUM_BRIGHT_FRACTION = TunedParameter(
    name="shared.trail_maximum_bright_fraction",
    default=0.2,
    unit="fraction",
    description="Largest share of bright blocks for which a trail search is still meaningful.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D40",
)
"""If more of the blocks than this are bright, the line search is skipped.

A frame that bright (a bad flat field, thick cloud or a light leak) has no
trail to find, and its many bright blocks would only slow the search.
"""

MINIMUM_MATCH_VOTES = TunedParameter(
    name="shared.minimum_match_votes",
    default=5,
    unit="stars",
    description="Fewest matching star pairs needed to accept a frame-to-frame shift.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D39",
)
"""Matching star pairs needed before a frame-to-frame shift is trusted."""

# Stands for the width of a histogram bin for matching star patterns. It
# follows the star width: the value is a factor times the star width the run
# measured (4 on the reference setup).
_SHIFT_BIN_PIXELS = TunedParameter(
    name="shared.shift_bin_pixels",
    default=factor_for(4, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Bin size of the offset histogram used to match star patterns.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=4,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="STK-D39",
)
"""Bin size of the offset histogram used to match star patterns."""


def _block_medians(image: np.ndarray) -> np.ndarray:
    """Take the median of each whole background block of an image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The 2-D pixel array.

    Returns
    -------
    medians : `numpy.ndarray`
        ``(rows, columns)`` array with the median of each whole block of
        `BACKGROUND_BLOCK_PIXELS` pixels. Edge pixels beyond the last whole
        block are left out.
    """
    block = resolve(BACKGROUND_BLOCK_PIXELS).value
    rows, columns = image.shape[0] // block, image.shape[1] // block
    blocks = image[: rows * block, : columns * block].reshape(rows, block, columns, block)
    return np.median(blocks.swapaxes(1, 2).reshape(rows, columns, -1), axis=2)


def _block_background(image: np.ndarray) -> np.ndarray:
    """Estimate the sky background as a map of block medians.

    Parameters
    ----------
    image : `numpy.ndarray`
        The 2-D pixel array.

    Returns
    -------
    background : `numpy.ndarray`
        An array the shape of `image`, constant inside each block. Edge
        pixels beyond the last whole block take the nearest block's value.
    """
    block = resolve(BACKGROUND_BLOCK_PIXELS).value
    medians = _block_medians(image)
    expanded = np.repeat(np.repeat(medians, block, axis=0), block, axis=1)
    pad_rows, pad_columns = image.shape[0] - expanded.shape[0], image.shape[1] - expanded.shape[1]
    return np.pad(expanded, ((0, pad_rows), (0, pad_columns)), mode="edge")


def measure_sky_grid(image: np.ndarray, cells_per_side: int | None = None) -> np.ndarray:
    """Measure the sky level in a grid of boxes across an image.

    Stars are kept out of the answer in two steps. Each background block
    (see `BACKGROUND_BLOCK_PIXELS`) is first reduced to its median, which a
    star covering a tenth of the block does not move. The blocks of one grid
    box are then clipped: those more than `SKY_GRID_CLIP_SIGMAS` robust
    standard deviations above the box's median are dropped, so a bright star
    or a galaxy core does not lift the box, and the median of the rest is
    the box's sky.

    Parameters
    ----------
    image : `numpy.ndarray`
        The 2-D pixel array.
    cells_per_side : `int`, optional
        Boxes along each side. Defaults to `SKY_GRID_CELLS_PER_SIDE`.

    Returns
    -------
    grid : `numpy.ndarray`
        ``(cells_per_side, cells_per_side)`` array of the sky level in ADU,
        row 0 at the top of the array.
    """
    cells = int(resolve(SKY_GRID_CELLS_PER_SIDE).value if cells_per_side is None else cells_per_side)
    clip_sigmas = resolve(SKY_GRID_CLIP_SIGMAS).value
    medians = _block_medians(image.astype(np.float32, copy=False))
    row_edges = np.linspace(0, medians.shape[0], cells + 1).astype(int)
    column_edges = np.linspace(0, medians.shape[1], cells + 1).astype(int)
    grid = np.empty((cells, cells))
    for row in range(cells):
        for column in range(cells):
            values = medians[
                row_edges[row] : row_edges[row + 1], column_edges[column] : column_edges[column + 1]
            ].ravel()
            for _ in range(SKY_GRID_CLIP_PASSES):
                centre = np.median(values)
                spread = robust_sigma(values)
                kept = values[values <= centre + clip_sigmas * max(spread, 1e-6)]
                if len(kept) == len(values):
                    break
                values = kept
            grid[row, column] = np.median(values)
    return grid


def _bright_block_map(
    residual: np.ndarray, smooth: np.ndarray, noise: float
) -> tuple[np.ndarray, np.ndarray] | None:
    """Average the frame in blocks and split the bright blocks from the stars.

    Parameters
    ----------
    residual : `numpy.ndarray`
        The frame with its sky background subtracted.
    smooth : `numpy.ndarray`
        The same, smoothed (the image the star detection works on).
    noise : `float`
        The noise of `smooth`, in ADU.

    Returns
    -------
    bright : `numpy.ndarray`
        Boolean block map, `True` where the block average is above the
        trail threshold and the block is not inside a star.
    star : `numpy.ndarray`
        Boolean block map of the masked stars and their halos.

    Both maps are `None` together when the frame is too empty or too bright
    for a line search to mean anything.
    """
    block = resolve(TRAIL_BLOCK_PIXELS).value
    rows, columns = residual.shape[0] // block, residual.shape[1] // block
    if rows < 8 or columns < 8:
        return None
    crop = (slice(0, rows * block), slice(0, columns * block))
    average = residual[crop].reshape(rows, block, columns, block).mean(axis=(1, 3))
    peak = smooth[crop].reshape(rows, block, columns, block).max(axis=(1, 3))
    block_noise = robust_sigma(average)
    if not block_noise > 0:
        return None
    margin = 2 * resolve(TRAIL_STAR_MARGIN_BLOCKS).value + 1
    star = ndimage.binary_dilation(
        peak > resolve(TRAIL_STAR_SIGMA).value * noise, structure=np.ones((margin, margin))
    )
    bright = (average > resolve(TRAIL_THRESHOLD_SIGMA).value * block_noise) & ~star
    if bright.mean() > resolve(TRAIL_MAXIMUM_BRIGHT_FRACTION).value or bright.sum() < 2:
        return None
    return bright, star


def _strongest_lines(xs: np.ndarray, ys: np.ndarray, diagonal: int) -> list[tuple[float, float]]:
    """Find the lines that pass through the most of the given points.

    This is a Hough transform. Every point votes for each line through it.
    A line is described by its angle ``theta`` and its distance ``rho`` from
    the origin, with ``rho = x cos(theta) + y sin(theta)``. Points on one
    straight line all vote for the same ``(theta, rho)`` cell.

    Parameters
    ----------
    xs, ys : `numpy.ndarray`
        Block coordinates of the bright blocks.
    diagonal : `int`
        Length of the block map's diagonal, rounded up. It sets the range
        of ``rho``.

    Returns
    -------
    lines : `list` [`tuple` [`float`, `float`]]
        ``(theta, rho)`` of up to `TRAIL_CANDIDATE_LINES` strongest cells,
        strongest first, with ``theta`` in radians.
    """
    angles = np.deg2rad(np.arange(0.0, 180.0, TRAIL_ANGLE_STEP_DEGREES))
    bins = 2 * diagonal + 1
    votes = np.zeros((len(angles), bins), dtype=np.int32)
    for row, angle in enumerate(angles):
        rho = np.rint(xs * np.cos(angle) + ys * np.sin(angle)).astype(np.int64) + diagonal
        votes[row] = np.bincount(rho, minlength=bins)
    # A trail a couple of blocks wide spreads over neighbouring distances,
    # so each cell also counts the cells either side of it.
    votes = votes + np.roll(votes, 1, axis=1) + np.roll(votes, -1, axis=1)
    lines = []
    suppress = round(2.0 / TRAIL_ANGLE_STEP_DEGREES)
    for _ in range(TRAIL_CANDIDATE_LINES):
        row, column = np.unravel_index(votes.argmax(), votes.shape)
        if votes[row, column] <= 0:
            break
        lines.append((float(angles[row]), float(column - diagonal)))
        votes[max(row - suppress, 0) : row + suppress + 1, max(column - 3, 0) : column + 4] = 0
    return lines


def _trail_along_line(
    theta: float, rho: float, bright_xy: np.ndarray, star_xy: np.ndarray
) -> tuple[float, float] | None:
    """Measure the straight trail that follows one candidate line.

    The line is first refined by fitting the bright blocks close to it.
    Then the blocks along the refined line are walked in one-block steps.
    A step counts as covered when it holds a bright block or a masked star.
    The trail is the longest run of covered steps with no gap longer than
    `TRAIL_MAXIMUM_GAP_BLOCKS`, from its first to its last bright block.

    Parameters
    ----------
    theta, rho : `float`
        The candidate line from `_strongest_lines` (radians and blocks).
    bright_xy, star_xy : `numpy.ndarray`
        ``(n, 2)`` arrays of ``(x, y)`` block coordinates of the bright
        blocks and of the masked-star blocks.

    Returns
    -------
    trail : `tuple` [`float`, `float`] or `None`
        ``(length, angle)``: the trail length in blocks and the line
        direction in degrees from the +x axis towards +y (down the array),
        in [0, 180). `None` if the line is not a trail.
    """
    normal = np.array([np.cos(theta), np.sin(theta)])
    near = bright_xy[np.abs(bright_xy @ normal - rho) <= 2 * resolve(TRAIL_STRIP_HALF_WIDTH_BLOCKS).value]
    if len(near) < 10:
        return None
    centre = near.mean(axis=0)
    direction = np.linalg.svd(near - centre, full_matrices=False)[2][0]
    normal = np.array([-direction[1], direction[0]])

    def positions(points: np.ndarray) -> np.ndarray:
        """Find where along the line the points inside its strip lie.

        Parameters
        ----------
        points : `numpy.ndarray`
            ``(n, 2)`` array of ``(x, y)`` block coordinates.

        Returns
        -------
        along : `numpy.ndarray`
            Distance along the line, in blocks, of each point within
            `TRAIL_STRIP_HALF_WIDTH_BLOCKS` of the line.
        """
        offsets = (points - centre) @ normal
        inside = np.abs(offsets) <= resolve(TRAIL_STRIP_HALF_WIDTH_BLOCKS).value
        return (points[inside] - centre) @ direction

    bright_t, star_t = positions(bright_xy), positions(star_xy)
    if len(bright_t) < 10:
        return None
    start = int(np.floor(min(bright_t.min(), star_t.min() if len(star_t) else np.inf)))
    stop = int(np.ceil(max(bright_t.max(), star_t.max() if len(star_t) else -np.inf)))
    size = stop - start + 1
    hit = np.zeros(size, dtype=bool)
    hit[np.floor(bright_t).astype(int) - start] = True
    covered = hit.copy()
    if len(star_t):
        covered[np.floor(star_t).astype(int) - start] = True

    steps = np.flatnonzero(covered)
    breaks = np.flatnonzero(np.diff(steps) > resolve(TRAIL_MAXIMUM_GAP_BLOCKS).value + 1) + 1
    best_length = 0
    for chain in np.split(steps, breaks):
        hits = chain[hit[chain]]
        if len(hits) == 0:
            continue
        length = int(hits[-1] - hits[0]) + 1
        if len(hits) >= resolve(TRAIL_MINIMUM_HIT_FRACTION).value * length and length > best_length:
            best_length = length
    if best_length == 0:
        return None
    angle = float(np.degrees(np.arctan2(direction[1], direction[0])) % 180.0)
    return float(best_length), angle


def _detect_straight_trail(
    residual: np.ndarray, smooth: np.ndarray, noise: float, minimum_fraction: float
) -> tuple[int, float] | None:
    """Look for a long, faint, straight trail such as a satellite or aircraft.

    The frame is averaged in 4 x 4 blocks, which brings a faint trail up
    out of the noise. Blocks above a low threshold are kept, except those
    inside stars. Straight lines through the kept blocks are found with a
    Hough transform (see `_strongest_lines`), and the strongest ones are
    followed along their length by `_trail_along_line`. The line search is
    plain NumPy. It is used instead of scikit-image's line finder because
    scikit-image is not a declared dependency of this package, and because
    this version returns one complete trail instead of several overlapping
    pieces.

    Parameters
    ----------
    residual : `numpy.ndarray`
        The frame with its sky background subtracted.
    smooth : `numpy.ndarray`
        The same, smoothed (the image the star detection works on).
    noise : `float`
        The noise of `smooth`, in ADU.
    minimum_fraction : `float`
        The shortest trail that counts, as a fraction of the frame diagonal.

    Returns
    -------
    trail : `tuple` [`int`, `float`] or `None`
        ``(length_px, angle_deg)`` of the longest trail, or `None` if
        there is none. The angle runs from the +x axis (along the rows)
        towards +y (down the array), in [0, 180).
    """
    maps = _bright_block_map(residual, smooth, noise)
    if maps is None:
        return None
    bright, star = maps
    ys, xs = np.nonzero(bright)
    diagonal = int(np.ceil(np.hypot(*bright.shape)))
    bright_xy = np.column_stack([xs, ys]).astype(float)
    star_y, star_x = np.nonzero(star)
    star_xy = np.column_stack([star_x, star_y]).astype(float)

    best: tuple[float, float] | None = None
    for theta, rho in _strongest_lines(xs, ys, diagonal):
        trail = _trail_along_line(theta, rho, bright_xy, star_xy)
        if trail is not None and (best is None or trail[0] > best[0]):
            best = trail
    if best is None:
        return None
    length_px = best[0] * resolve(TRAIL_BLOCK_PIXELS).value
    if length_px < minimum_fraction * np.hypot(*residual.shape):
        return None
    return round(length_px), best[1]


def detect_stars(
    image: np.ndarray, trail_min_diagonal_fraction: float | None = None
) -> tuple[np.ndarray, int, int, tuple[int, float] | None]:
    """Find the bright stars, and any long straight trail, in one image.

    Parameters
    ----------
    image : `numpy.ndarray`
        The 2-D pixel array.
    trail_min_diagonal_fraction : `float`, optional
        The shortest straight trail that counts, as a fraction of the frame
        diagonal. Defaults to `TRAIL_MIN_DIAGONAL_FRACTION`.

    Returns
    -------
    stars : `numpy.ndarray`
        Rows of ``[y, x, sigma_x, sigma_y, flux]`` for the brightest stars
        with a measurable shape: centroids and widths in pixels, and the
        flux, the sum of the background-subtracted pixels in the star's box
        (ADU).
    blob_count : `int`
        Number of connected bright regions found (a count of stars that
        collapses when stars trail).
    longest_blob_pixels : `int`
        The longest extent of any bright region.
    straight_trail : `tuple` [`int`, `float`] or `None`
        ``(length_px, angle_deg)`` of the longest faint straight trail
        (see `_detect_straight_trail`), or `None` if there is none.
    """
    if trail_min_diagonal_fraction is None:
        trail_min_diagonal_fraction = resolve(TRAIL_MIN_DIAGONAL_FRACTION).value
    image = image.astype(np.float32, copy=False)
    background = _block_background(image)
    residual = image - background
    smooth = ndimage.gaussian_filter(residual, 1.5)
    sample = smooth[::NOISE_SAMPLE_STEP, ::NOISE_SAMPLE_STEP]
    noise = robust_sigma(sample)

    labels, blob_count = ndimage.label(smooth > resolve(DETECTION_SIGMA).value * noise)
    extents = [
        max(box[0].stop - box[0].start, box[1].stop - box[1].start) for box in ndimage.find_objects(labels)
    ]
    longest_blob = int(max(extents)) if extents else 0

    is_peak = (smooth == ndimage.maximum_filter(smooth, 15)) & (
        smooth > resolve(DETECTION_SIGMA).value * noise
    )
    ys, xs = np.nonzero(is_peak)
    margin = resolve(CENTROID_HALF_BOX_PIXELS).value + 1
    inside = (xs > margin) & (xs < image.shape[1] - margin) & (ys > margin) & (ys < image.shape[0] - margin)
    ys, xs = ys[inside], xs[inside]
    brightest = np.argsort(smooth[ys, xs])[::-1][: resolve(MAXIMUM_STARS_MEASURED).value]

    half = resolve(CENTROID_HALF_BOX_PIXELS).value
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    rows = []
    for y, x in zip(ys[brightest], xs[brightest], strict=True):
        patch = residual[y - half : y + half + 1, x - half : x + half + 1].clip(0)
        total = patch.sum()
        if total <= 0:
            continue
        centre_y, centre_x = (patch * yy).sum() / total, (patch * xx).sum() / total
        sigma_y = np.sqrt((patch * (yy - centre_y) ** 2).sum() / total)
        sigma_x = np.sqrt((patch * (xx - centre_x) ** 2).sum() / total)
        rows.append([y + centre_y, x + centre_x, sigma_x, sigma_y, total])
    trail = _detect_straight_trail(residual, smooth, noise, trail_min_diagonal_fraction)
    return np.array(rows).reshape(-1, 5), int(blob_count), longest_blob, trail


def _match_shift(previous_stars: np.ndarray, stars: np.ndarray) -> tuple[tuple[float, float] | None, int]:
    """Measure how far the star field moved between two frames.

    Every star in one frame is paired with every star in the other, and
    the offset most pairs agree on is taken as the move. A fixed sensor
    pattern would fool a correlation of the images; matching stars does
    not.

    Parameters
    ----------
    previous_stars, stars : `numpy.ndarray`
        Star rows from `detect_stars` for the earlier and the later frame.

    Returns
    -------
    shift : `tuple` [`float`, `float`] or `None`
        The ``(dy, dx)`` move in pixels, or `None` if too few pairs agree.
    votes : `int`
        How many pairs agreed.
    """
    minimum_votes = resolve(MINIMUM_MATCH_VOTES).value
    bin_pixels = resolve(_SHIFT_BIN_PIXELS).value
    if len(previous_stars) < minimum_votes or len(stars) < minimum_votes:
        return None, 0
    offsets = (stars[None, :, :2] - previous_stars[:, None, :2]).reshape(-1, 2)
    extent = int(np.abs(offsets).max()) + bin_pixels
    bins = np.arange(-extent, extent + 1, bin_pixels)
    histogram, y_edges, x_edges = np.histogram2d(offsets[:, 0], offsets[:, 1], bins=[bins, bins])
    peak_y, peak_x = np.unravel_index(histogram.argmax(), histogram.shape)
    centre_y = y_edges[peak_y] + bin_pixels / 2
    centre_x = x_edges[peak_x] + bin_pixels / 2
    agree = (np.abs(offsets[:, 0] - centre_y) < 6) & (np.abs(offsets[:, 1] - centre_x) < 6)
    votes = int(agree.sum())
    if votes < minimum_votes:
        return None, votes
    return (float(offsets[agree, 0].mean()), float(offsets[agree, 1].mean())), votes


def measure_field_shift(
    reference_stars: np.ndarray, stars: np.ndarray, shape: tuple[int, int]
) -> tuple[float, float, int, bool] | None:
    """Measure how the stars of a frame sit against those of a reference frame.

    The brightest stars of the two frames are matched by `_match_shift`. The
    frame is tried as it is and with the reference turned half a revolution
    about the frame centre, because a German equatorial mount turns the
    camera half a revolution at a meridian flip. The try with more agreeing
    star pairs wins.

    Parameters
    ----------
    reference_stars, stars : `numpy.ndarray`
        Star rows from `detect_stars` for the reference frame and the frame.
    shape : `tuple` [`int`, `int`]
        ``(height, width)`` of the frames in pixels.

    Returns
    -------
    shift : `tuple` [`float`, `float`, `int`, `bool`] or `None`
        ``(dy, dx, votes, turned)``. A star at ``p`` (row, column, counted
        from 0) in the reference frame sits at ``p + (dy, dx)`` in the frame
        when ``turned`` is `False`, and at ``(height - 1 - row, width - 1 -
        column) + (dy, dx)`` when ``turned`` is `True`. ``votes`` is how many
        star pairs agreed. `None` when fewer than `POINTING_MINIMUM_VOTES`
        pairs agree.
    """
    height, width = shape
    turned_reference = reference_stars.copy()
    turned_reference[:, 0] = height - 1 - reference_stars[:, 0]
    turned_reference[:, 1] = width - 1 - reference_stars[:, 1]
    plain_shift, plain_votes = _match_shift(reference_stars, stars)
    turned_shift, turned_votes = _match_shift(turned_reference, stars)
    if max(plain_votes, turned_votes) < resolve(POINTING_MINIMUM_VOTES).value:
        return None
    if turned_votes > plain_votes and turned_shift is not None:
        return turned_shift[0], turned_shift[1], turned_votes, True
    if plain_shift is None:
        return None
    return plain_shift[0], plain_shift[1], plain_votes, False


def measure_field_offset(
    reference_stars: np.ndarray, stars: np.ndarray, shape: tuple[int, int]
) -> tuple[float, float, int, bool] | None:
    """Measure where a frame points, compared with a reference frame.

    The stars are matched by `measure_field_shift`, which tries the frame as
    it is and turned half a revolution. A frame that points at the same field
    after a meridian flip is therefore not offset.

    Parameters
    ----------
    reference_stars, stars : `numpy.ndarray`
        Star rows from `detect_stars` for the reference frame and the frame.
    shape : `tuple` [`int`, `int`]
        ``(height, width)`` of the frames in pixels.

    Returns
    -------
    offset : `tuple` [`float`, `float`, `int`, `bool`] or `None`
        ``(dy, dx, votes, turned)``: where the frame's centre lies from the
        reference frame's centre, in the reference frame's pixels (rows down,
        columns right), how many star pairs agreed, and whether the frame is
        turned half a revolution from the reference. `None` when fewer than
        `POINTING_MINIMUM_VOTES` pairs agree.
    """
    found = measure_field_shift(reference_stars, stars, shape)
    if found is None:
        return None
    shift_y, shift_x, votes, turned = found
    if turned:
        # A star at p in the reference sits at (size - 1 - p) + shift in the
        # frame, so the frame centre falls at the reference centre + shift.
        return float(shift_y), float(shift_x), votes, True
    # A star at p in the reference sits at p + shift in the frame, so the
    # frame centre falls at the reference centre - shift.
    return -float(shift_y), -float(shift_x), votes, False


def measure_raw_frame(path: str, trail_min_diagonal_fraction: float | None = None) -> dict[str, Any]:
    """Measure one raw frame's stars, sky, saturation and straight trails.

    Parameters
    ----------
    path : `str`
        Path to a FITS light frame.
    trail_min_diagonal_fraction : `float`, optional
        The shortest straight trail that counts, as a fraction of the frame
        diagonal (default `TRAIL_MIN_DIAGONAL_FRACTION`).

    Returns
    -------
    measurement : `dict`
        ``star_count`` (connected bright regions), ``fwhm_px``
        (the median over the brightest stars, `None` if none could be
        measured), ``longest_trail_px`` (the longest bright
        region), ``line_trail_px`` and ``line_trail_angle_deg`` (the faint
        straight trail, 0 and `None` if there is none), ``sky_median_adu``,
        ``saturated_pixels``, ``saturation_threshold_adu`` and
        ``saturation_threshold_source`` (the level used and where it came
        from), ``camera`` (the header's ``INSTRUME`` text, or `None`),
        ``colour_camera`` (`True` if the header has a ``BAYERPAT`` pattern,
        the test `fits_access.frame_uses_color_filter_array` makes),
        ``width_px`` and ``height_px``, ``bright_star_flux_adu`` (the
        median flux of the brightest stars, up to `MAXIMUM_STARS_MEASURED` of
        them, `None` if none could be measured; thin cloud dims it even when
        the stars are still found), ``sky_grid_adu`` (the sky level in
        each box of a grid, see `measure_sky_grid`, as nested lists), and the
        private ``_stars`` array used for matching.
    """
    if trail_min_diagonal_fraction is None:
        trail_min_diagonal_fraction = resolve(TRAIL_MIN_DIAGONAL_FRACTION).value
    with open_primary_hdu(path) as hdu:
        image = np.asarray(hdu.data, dtype=float)
        camera = hdu.header.get("INSTRUME")
        bayer_pattern = hdu.header.get("BAYERPAT")
    camera = str(camera) if camera else None
    stars, blob_count, longest_blob, straight_trail = detect_stars(image, trail_min_diagonal_fraction)
    threshold_adu, threshold_source = resolve_saturation_threshold(camera)
    fwhm = None
    bright_star_flux = None
    if len(stars):
        fwhm = float(2.355 * np.median(np.sqrt(stars[:, 2] * stars[:, 3])))
        bright_star_flux = float(np.median(stars[:, 4]))
    return {
        "path": path,
        "camera": camera,
        "colour_camera": bool(bayer_pattern is not None and str(bayer_pattern).strip()),
        "star_count": blob_count,
        "fwhm_px": fwhm,
        "longest_trail_px": longest_blob,
        "line_trail_px": straight_trail[0] if straight_trail else 0,
        "line_trail_angle_deg": straight_trail[1] if straight_trail else None,
        "sky_median_adu": float(np.median(image)),
        "saturated_pixels": int((image >= threshold_adu).sum()),
        "saturation_threshold_adu": float(threshold_adu),
        "saturation_threshold_source": threshold_source,
        "width_px": int(image.shape[1]),
        "height_px": int(image.shape[0]),
        "bright_star_flux_adu": bright_star_flux,
        "sky_grid_adu": measure_sky_grid(image).tolist(),
        "_stars": stars,
    }


def flag_frames(measurements: Sequence[dict[str, Any]]) -> None:
    """Add a ``flags`` list to each measurement, judged against the batch.

    A frame is flagged when it shows any of these: a star count under
    `LOW_STAR_FRACTION` or over `HIGH_STAR_MULTIPLE` times the batch median,
    a faint straight trail, a bright streak much longer than the batch's,
    stars much wider than the batch's, a lost match to the
    previous frame, or a large move since it.

    Parameters
    ----------
    measurements : `Sequence` [`dict`]
        Output of `measure_raw_frame`, in time order, each already holding
        ``shift_from_previous_px`` (or `None` for the first frame).
    """
    star_median = statistics.median(m["star_count"] for m in measurements)
    trail_median = statistics.median(m["longest_trail_px"] for m in measurements)
    widths = [m["fwhm_px"] for m in measurements if m["fwhm_px"] is not None]
    fwhm_median = statistics.median(widths) if widths else None
    low_star_fraction = resolve(LOW_STAR_FRACTION).value
    high_star_multiple = resolve(HIGH_STAR_MULTIPLE).value
    trail_limit = max(resolve(TRAIL_FLOOR_PIXELS).value, resolve(TRAIL_MULTIPLE).value * trail_median)
    soft_fwhm_multiple = resolve(SOFT_FWHM_MULTIPLE).value
    shift_fraction_of_width = resolve(SHIFT_FRACTION_OF_WIDTH).value

    for index, measurement in enumerate(measurements):
        flags: list[str] = []
        if index > 0 and measurement.get("shift_from_previous_px") is None:
            flags.append(
                "Could not match its stars to the previous frame: "
                "the field moved far or the stars are trailed."
            )
        if len(measurements) > 1 and measurement["star_count"] < low_star_fraction * star_median:
            flags.append(
                f"Only {measurement['star_count']} stars against a typical {star_median:.0f}: "
                "trailed or clouded."
            )
        if len(measurements) > 1 and measurement["star_count"] > high_star_multiple * star_median:
            flags.append(
                f"{measurement['star_count']} stars against a typical {star_median:.0f}: "
                "more bright regions than stars alone explain (a trail, light leak or hot pixels)."
            )
        if measurement.get("line_trail_px"):
            flags.append(
                f"A faint straight trail {measurement['line_trail_px']} px long at "
                f"{measurement['line_trail_angle_deg']:.1f} degrees: a satellite or aircraft."
            )
        if len(measurements) > 1 and measurement["longest_trail_px"] > trail_limit:
            flags.append(f"A star streak {measurement['longest_trail_px']} px long: trailed.")
        if (
            len(measurements) > 1
            and fwhm_median is not None
            and measurement["fwhm_px"] is not None
            and measurement["fwhm_px"] > soft_fwhm_multiple * fwhm_median
        ):
            flags.append(
                f"Star width {measurement['fwhm_px']:.1f} px against a typical {fwhm_median:.1f}: soft."
            )
        shift = measurement.get("shift_from_previous_px")
        if (
            shift is not None
            and max(abs(shift[0]), abs(shift[1])) > shift_fraction_of_width * measurement["width_px"]
        ):
            flags.append(f"The field moved {shift[0]:+.0f}, {shift[1]:+.0f} px since the previous frame.")
        measurement["flags"] = flags


def check_raw_frames(
    paths: Sequence[str] | None = None,
    folder: str | None = None,
    last_count: int | None = None,
    trail_min_diagonal_fraction: float | None = None,
) -> dict[str, Any]:
    """Check raw light frames and flag the ones that stand out.

    Parameters
    ----------
    paths : `Sequence` [`str`], optional
        Frames to check, in time order. Used instead of `folder` if given.
    folder : `str`, optional
        A folder of ``*.fits`` frames, checked in file-name order.
    last_count : `int`, optional
        Check only the newest this many frames of `folder`.
    trail_min_diagonal_fraction : `float`, optional
        The shortest faint straight trail that counts, as a fraction of the
        frame diagonal (default `TRAIL_MIN_DIAGONAL_FRACTION`).

    Returns
    -------
    report : `dict`
        ``frames`` (one dict per frame: the measurements,
        ``shift_from_previous_px``, ``shift_matched_stars`` and ``flags``)
        and ``batch`` (frame count, median star count, median star width,
        flagged count).

    Raises
    ------
    InvalidArgumentError
        If neither `paths` nor `folder` is given.
    """
    if trail_min_diagonal_fraction is None:
        trail_min_diagonal_fraction = resolve(TRAIL_MIN_DIAGONAL_FRACTION).value
    if paths is None:
        if folder is None:
            raise InvalidArgumentError("Give either paths or a folder of FITS frames.")
        paths = sorted(glob.glob(os.path.join(folder, "*.fits")))
        if last_count:
            paths = paths[-last_count:]
    if not paths:
        return {"frames": [], "batch": {"frame_count": 0}}

    measurements = []
    previous_stars: np.ndarray | None = None
    for path in paths:
        measurement = measure_raw_frame(path, trail_min_diagonal_fraction)
        stars = measurement["_stars"]
        shift, votes = _match_shift(previous_stars, stars) if previous_stars is not None else (None, 0)
        measurement["shift_from_previous_px"] = list(shift) if shift is not None else None
        measurement["shift_matched_stars"] = votes
        previous_stars = stars
        measurements.append(measurement)

    flag_frames(measurements)
    for measurement in measurements:
        measurement.pop("_stars")
        measurement.pop("width_px")
    widths = [m["fwhm_px"] for m in measurements if m["fwhm_px"] is not None]
    return {
        "frames": measurements,
        "batch": {
            "frame_count": len(measurements),
            "median_star_count": statistics.median(m["star_count"] for m in measurements),
            "median_fwhm_px": statistics.median(widths) if widths else None,
            "flagged_count": sum(1 for m in measurements if m["flags"]),
        },
    }
