"""Matching the sky background of one exposure group to another.

Two group stacks of one field never share a background. Each stack carries
the sky of its own night, and Siril adds its own offset when it scales a
stack. When the groups are lined up and averaged, a region seen by only one
group takes that group's background, and a region seen by both takes a
weighted mix. Wherever the set of groups changes (the edge of a shifted or
turned group), the background steps. A single sky number for the whole group
cannot remove the step on a color image, because the sky differs from one
color channel to the next and from one side of the frame to the other (a
gradient from the moon or from city light that changed between the nights).
On NGC 6992 (Nikon D5300, two groups lined up with a half turn and a shift of
527 pixels) the green channel stepped by 5% where one group's coverage began.

So one group's sky is kept (the "sky group"), and the difference between each
other group and the sky group is measured over the pixels both hold and taken
off that other group. Stars, galaxies and nebulae are in both groups, so they
cancel in the difference. Only the difference between groups is ever taken
off: the sky group is not changed, and a single group is never flattened.

The difference of each color channel is drawn in two layers:

1. A flat tilted surface (a plane), fitted to the medians of blocks of
   pixels. Blocks that stars or the target disturb are dropped.
2. A smooth map of what the plane leaves behind, made from the same kind of
   block medians. A tilt is not the only way two nights differ: on NGC 2403
   one night's sky had a curved dark band, and a plane left half of the
   difference in place. Outside the shared area the map holds its nearest
   value, so it cannot run away, while the plane carries on. When the groups
   share too little of the frame, only the plane is used.

Which group's sky is kept is chosen by `choose_sky_group`: the group with the
most weight, unless another group's sky is clearly smoother. The smoothness
is what a tilted plane cannot explain, compared between two groups over the
same pixels. Both see the same nebula, so a nebula cannot decide the choice by
itself, and a tilt is left for the later gradient removal.

The overview of the whole method is in the `exposure_groups` module
docstring, and the caller is `group_combination`.
"""

import logging

import numpy as np
from scipy.ndimage import distance_transform_edt, gaussian_filter, median_filter

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.binned_sky_plane import (
    block_medians,
    fit_clipped_plane,
    whole_block_edges,
)
from astrometricslib.pipelines.stacking.processing.group_gains import SKY_CLIP_PASSES, SKY_CLIP_SIGMAS
from astrometricslib.utilities.robust_statistics import robust_sigma

logger = logging.getLogger(__name__)

# The difference between two sky backgrounds is a smooth surface that changes
# over thousands of pixels, so it is read from the median of square blocks
# rather than from single pixels. A block of 64 by 64 pixels holds 4096
# pixels, which makes its median far quieter than one pixel, and a 4000 by
# 6000 pixel stack gives several thousand blocks to fit. Measured on NGC 6992
# (Nikon D5300, a 180 s and a 300 s group): the plane left the difference
# within about 1 percent of the sky outside the nebula.
SKY_MATCH_BLOCK_PIXELS = TunedParameter(
    name="stacking.sky_match_block_pixels",
    default=64,
    unit="pixels",
    description="Side of the square blocks whose medians are fitted when matching a group's sky background.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 6992", "Vega"),
)

# A block counts only when at least this share of its pixels hold trusted
# data in both groups. Blocks cut by the edge of a shifted group, or by a
# saturated star, would otherwise be measured from a few pixels and from
# one side only. Design estimate.
SKY_MATCH_BLOCK_VALID_FRACTION = TunedParameter(
    name="stacking.sky_match_block_valid_fraction",
    default=0.9,
    unit="fraction",
    description="Share of a block that must be trusted in both groups to use the block.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 6992", "Vega"),
)

# A plane has three numbers, and the clipped fit needs many more blocks than
# that to tell a tilt from the noise. Fewer blocks than this means the two
# groups barely overlap, and no plane is fitted. Design estimate.
SKY_MATCH_MINIMUM_BLOCKS = TunedParameter(
    name="stacking.sky_match_minimum_blocks",
    default=12,
    unit="blocks",
    description="Fewest usable blocks with which a sky plane is fitted between two groups.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 6992", "Vega"),
)


# The smooth map takes the median of each block with its eight neighbors
# (3 x 3) first, so a single block disturbed by a bright star's halo does not
# make a bump. Tried on NGC 2403 with the blur below.
SKY_MAP_MEDIAN_BLOCKS = TunedParameter(
    name="stacking.sky_map_median_blocks",
    default=3,
    unit="blocks",
    description="Side of the median filter run over the block medians of the sky map.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 2403", "NGC 6992", "NGC 7000", "NGC 2244", "M 27", "M 81"),
)

# The blur of the smooth map. On NGC 2403 the step left at the edge of a turned
# group was about the same for 0.5 and 1 block (0.000013 and 0.000015 of full
# scale, against 0.00015 with the plane alone) and grew at 2 blocks
# (0.000021), where the map follows the curve of the sky less closely. These
# three were compared before half-shared blocks were counted (see below).
SKY_MAP_SMOOTHING_BLOCKS = TunedParameter(
    name="stacking.sky_map_smoothing_blocks",
    default=1.0,
    unit="blocks",
    description="Width (Gaussian sigma) of the blur of the smooth sky map.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 2403", "NGC 6992", "NGC 7000", "NGC 2244", "M 27", "M 81"),
)

# The smooth map also counts blocks that are only half shared. Past the last
# block it uses, the map holds that block's value, so dropping every block cut
# by the edge of a turned group would start the guess up to a block too early.
# On NGC 2403 the step left at the turned edge was 0.000015 of full scale with
# the plane's share of 0.9 and 0.000010 with 0.5 (0.25 gave no further gain).
SKY_MAP_BLOCK_VALID_FRACTION = TunedParameter(
    name="stacking.sky_map_block_valid_fraction",
    default=0.5,
    unit="fraction",
    description="Share of a block that must be trusted in both groups to use it in the smooth sky map.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 2403", "M 27"),
)

# Outside the shared area the smooth map is only a held guess, so a small
# shared area keeps the plane alone. Design estimate.
SKY_MAP_MINIMUM_OVERLAP = TunedParameter(
    name="stacking.sky_map_minimum_overlap",
    default=0.25,
    unit="fraction",
    description="Share of the frame's blocks two groups must share to fit a smooth sky map.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D10",
)

# Another group's sky replaces the heaviest group's only when what a plane
# cannot explain is at most this share of the heaviest group's. Groups whose
# skies were alike compared at 1.0 to 1.3 (NGC 2244, M 27, M 81), worse groups
# at 1.4 to 2.9 (NGC 7000, NGC 6992), and the even night of NGC 2403 at 0.18.
SKY_EVENNESS_MAXIMUM_RATIO = TunedParameter(
    name="stacking.sky_evenness_maximum_ratio",
    default=0.5,
    unit="fraction",
    description="Share of the heaviest group's unevenness below which another group's sky is kept instead.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D10",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 2403", "NGC 6992", "NGC 7000", "NGC 2244", "M 27", "M 81"),
)

# A group whose sky is kept has to show most of the field the heaviest group
# shows, or most of the combined sky would be drawn from a guess. Design
# estimate.
SKY_EVENNESS_MINIMUM_OVERLAP = TunedParameter(
    name="stacking.sky_evenness_minimum_overlap",
    default=0.5,
    unit="fraction",
    description="Share of the heaviest group's sky blocks another group must hold for its sky to be kept.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D10",
)


def _sky_blocks(
    image: np.ndarray, valid: np.ndarray, valid_fraction: float | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read the block medians of an image over its trusted pixels.

    Parameters
    ----------
    image : `numpy.ndarray`
        A 2-D image.
    valid : `numpy.ndarray`
        A 2-D boolean mask, `True` where a pixel can be trusted.
    valid_fraction : `float`, optional
        The share of a block that must be trusted for it to be used. It is
        `SKY_MATCH_BLOCK_VALID_FRACTION` when left out.

    Returns
    -------
    medians : `numpy.ndarray`
        One median per block of `SKY_MATCH_BLOCK_PIXELS`, NaN where too little
        of the block is trusted.
    center_rows, center_columns : `numpy.ndarray`
        The pixel position of the middle of each row and column of blocks.
    """
    if valid_fraction is None:
        valid_fraction = float(resolve(SKY_MATCH_BLOCK_VALID_FRACTION).value)
    block = int(resolve(SKY_MATCH_BLOCK_PIXELS).value)
    row_edges = whole_block_edges(image.shape[0], block)
    column_edges = whole_block_edges(image.shape[1], block)
    medians = block_medians(
        image,
        row_edges,
        column_edges,
        valid=np.asarray(valid, dtype=bool),
        minimum_valid_fraction=valid_fraction,
    )
    return medians, (row_edges[:-1] + row_edges[1:]) / 2.0, (column_edges[:-1] + column_edges[1:]) / 2.0


def _plane_through_blocks(
    medians: np.ndarray, center_rows: np.ndarray, center_columns: np.ndarray, shape: tuple[int, int]
) -> np.ndarray | None:
    """Fit a clipped plane to block medians.

    Parameters
    ----------
    medians : `numpy.ndarray`
        The block medians, NaN where a block is not used.
    center_rows, center_columns : `numpy.ndarray`
        The pixel position of the middle of each row and column of blocks.
    shape : `tuple` [`int`, `int`]
        The (rows, columns) of the image. The plane's level is given at its
        center.

    Returns
    -------
    plane : `numpy.ndarray` or `None`
        The level at the image center and the slopes along the rows and the
        columns, or `None` when fewer than `SKY_MATCH_MINIMUM_BLOCKS` blocks
        can be used.
    """
    used = np.isfinite(medians)
    minimum_blocks = int(resolve(SKY_MATCH_MINIMUM_BLOCKS).value)
    if int(used.sum()) < minimum_blocks:
        return None
    block_rows, block_columns = np.nonzero(used)
    plane, _kept = fit_clipped_plane(
        center_rows[block_rows] - shape[0] / 2.0,
        center_columns[block_columns] - shape[1] / 2.0,
        medians[used],
        side="both",
        clip_sigmas=float(resolve(SKY_CLIP_SIGMAS).value),
        rounds=int(resolve(SKY_CLIP_PASSES).value),
        minimum_kept=minimum_blocks,
    )
    return plane


def fit_sky_plane(difference: np.ndarray, valid: np.ndarray) -> np.ndarray | None:
    """Fit a plane to the sky difference between two groups.

    The plane is fitted to block medians (see `SKY_MATCH_BLOCK_PIXELS`),
    dropping the blocks more than `SKY_CLIP_SIGMAS` spreads from the fit on
    either side in up to `SKY_CLIP_PASSES` passes, so stars and the target
    in either group do not bend it (`binned_sky_plane.fit_clipped_plane`).

    Parameters
    ----------
    difference : `numpy.ndarray`
        A 2-D image: the group minus the sky group, in the same units.
    valid : `numpy.ndarray`
        A 2-D boolean mask, `True` where both groups hold trusted data.

    Returns
    -------
    plane : `numpy.ndarray` or `None`
        The three numbers (level at the image center, slope along the rows,
        slope along the columns), or `None` when fewer than
        `SKY_MATCH_MINIMUM_BLOCKS` blocks could be used.
    """
    difference = np.asarray(difference, dtype=np.float64)
    medians, center_rows, center_columns = _sky_blocks(difference, valid)
    return _plane_through_blocks(medians, center_rows, center_columns, difference.shape)


def evaluate_sky_plane(plane: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Draw a fitted sky plane as an image.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The three numbers from `fit_sky_plane`.
    shape : `tuple` [`int`, `int`]
        The (rows, columns) of the image.

    Returns
    -------
    surface : `numpy.ndarray`
        The plane at every pixel (`float64`).
    """
    rows = np.arange(shape[0], dtype=np.float64) - shape[0] / 2.0
    columns = np.arange(shape[1], dtype=np.float64) - shape[1] / 2.0
    return plane[0] + plane[1] * rows[:, None] + plane[2] * columns[None, :]


def _draw_block_map(
    values: np.ndarray, center_rows: np.ndarray, center_columns: np.ndarray, shape: tuple[int, int]
) -> np.ndarray:
    """Draw one value per block as a smooth image.

    Values are read off in straight lines between the block centers. Past the
    outer centers they stay at the outer value.

    Parameters
    ----------
    values : `numpy.ndarray`
        One finite value per block.
    center_rows, center_columns : `numpy.ndarray`
        The pixel position of the middle of each row and column of blocks.
    shape : `tuple` [`int`, `int`]
        The (rows, columns) of the image.

    Returns
    -------
    surface : `numpy.ndarray`
        The values at every pixel (`float64`).
    """
    columns = np.arange(shape[1])
    across = np.stack([np.interp(columns, center_columns, row) for row in values])
    position = np.interp(np.arange(shape[0]), center_rows, np.arange(len(center_rows)))
    below = np.floor(position).astype(int)
    above = np.minimum(below + 1, len(center_rows) - 1)
    share = (position - below)[:, None]
    return across[below] * (1.0 - share) + across[above] * share


def fit_sky_surface(difference: np.ndarray, valid: np.ndarray) -> np.ndarray | None:
    """Fit the sky difference between two groups over the whole frame.

    The surface is the plane of `fit_sky_plane` plus a smooth map of what the
    plane leaves behind: block medians, cleaned by a median filter
    (`SKY_MAP_MEDIAN_BLOCKS`) and blurred (`SKY_MAP_SMOOTHING_BLOCKS`). A
    block the two groups do not share (see `SKY_MAP_BLOCK_VALID_FRACTION`)
    takes the value of the nearest block they do share. When they share less
    than `SKY_MAP_MINIMUM_OVERLAP` of the frame's blocks, the surface is the
    plane alone.

    Parameters
    ----------
    difference : `numpy.ndarray`
        A 2-D image: the group minus the sky group, in the same units.
    valid : `numpy.ndarray`
        A 2-D boolean mask, `True` where both groups hold trusted data.

    Returns
    -------
    surface : `numpy.ndarray` or `None`
        The difference at every pixel (`float64`), or `None` when no plane
        can be fitted.
    """
    difference = np.asarray(difference, dtype=np.float64)
    plane = fit_sky_plane(difference, valid)
    if plane is None:
        return None
    surface = evaluate_sky_plane(plane, difference.shape)
    medians, center_rows, center_columns = _sky_blocks(
        difference - surface, valid, float(resolve(SKY_MAP_BLOCK_VALID_FRACTION).value)
    )
    used = np.isfinite(medians)
    if used.mean() < float(resolve(SKY_MAP_MINIMUM_OVERLAP).value):
        return surface
    nearest = distance_transform_edt(~used, return_distances=False, return_indices=True)
    cleaned = median_filter(
        medians[tuple(nearest)], size=int(resolve(SKY_MAP_MEDIAN_BLOCKS).value), mode="nearest"
    )
    smooth = gaussian_filter(cleaned, float(resolve(SKY_MAP_SMOOTHING_BLOCKS).value), mode="nearest")
    surface += _draw_block_map(smooth, center_rows, center_columns, difference.shape)
    return surface


def _bumpiness(medians: np.ndarray, center_rows: np.ndarray, center_columns: np.ndarray) -> float | None:
    """Measure how much of an image's sky a tilted plane cannot explain.

    Parameters
    ----------
    medians : `numpy.ndarray`
        The image's block medians, NaN where a block is not used.
    center_rows, center_columns : `numpy.ndarray`
        The pixel position of the middle of each row and column of blocks.

    Returns
    -------
    spread : `float` or `None`
        The robust spread of the block medians about their clipped plane, or
        `None` when no plane can be fitted.
    """
    # The plane is measured about the pixel (0, 0). Any point would do, since
    # the same one is used to fit and to subtract.
    plane = _plane_through_blocks(medians, center_rows, center_columns, (0, 0))
    if plane is None:
        return None
    block_rows, block_columns = np.nonzero(np.isfinite(medians))
    fitted = plane[0] + plane[1] * center_rows[block_rows] + plane[2] * center_columns[block_columns]
    return float(robust_sigma(medians[block_rows, block_columns] - fitted))


def _relative_bumpiness(
    image: np.ndarray, image_valid: np.ndarray, reference: np.ndarray, reference_valid: np.ndarray
) -> float | None:
    """Compare a group's sky with the heaviest group's, over shared pixels.

    Parameters
    ----------
    image, reference : `numpy.ndarray`
        The two groups on one brightness scale, 2-D or color with the channel
        first.
    image_valid, reference_valid : `numpy.ndarray`
        Where each group holds trusted data, the same shape as the images.

    Returns
    -------
    ratio : `float` or `None`
        The group's bumpiness divided by the reference's, taken over the worst
        color channel. `None` when the two cannot be compared: they share less
        than `SKY_EVENNESS_MINIMUM_OVERLAP` of the reference's blocks, or a
        channel has no measurable unevenness to improve on.
    """
    channels = [
        array[None] if array.ndim == 2 else array
        for array in (image, image_valid, reference, reference_valid)
    ]
    minimum_share = float(resolve(SKY_EVENNESS_MINIMUM_OVERLAP).value)
    ratios = []
    for group, group_valid, kept, kept_valid in zip(*channels, strict=True):
        shared = group_valid & kept_valid
        group_blocks, center_rows, center_columns = _sky_blocks(group, shared)
        reference_blocks = _sky_blocks(kept, shared)[0]
        alone_blocks = _sky_blocks(kept, kept_valid)[0]
        if np.isfinite(reference_blocks).sum() < minimum_share * np.isfinite(alone_blocks).sum():
            return None
        group_spread = _bumpiness(group_blocks, center_rows, center_columns)
        reference_spread = _bumpiness(reference_blocks, center_rows, center_columns)
        if group_spread is None or reference_spread is None or not reference_spread > 0:
            return None
        ratios.append(group_spread / reference_spread)
    return max(ratios)


def choose_sky_group(
    images: list[np.ndarray], trusted: list[np.ndarray], candidates: list[int], reference_index: int
) -> int:
    """Choose the group whose sky background the others are moved to.

    Parameters
    ----------
    images : `list` [`numpy.ndarray`]
        Every group on the reference group's brightness scale and sky level.
    trusted : `list` [`numpy.ndarray`]
        Where each group holds trusted data.
    candidates : `list` [`int`]
        The groups, apart from the reference, whose sky may be kept.
    reference_index : `int`
        The group with the most weight, kept unless a candidate's sky is
        clearly smoother (see `SKY_EVENNESS_MAXIMUM_RATIO`).

    Returns
    -------
    index : `int`
        The place of the chosen group.
    """
    chosen, lowest = reference_index, float(resolve(SKY_EVENNESS_MAXIMUM_RATIO).value)
    for index in candidates:
        ratio = _relative_bumpiness(
            images[index], trusted[index], images[reference_index], trusted[reference_index]
        )
        logger.debug("Sky of group %d against the heaviest group: unevenness ratio %s.", index, ratio)
        if ratio is not None and ratio <= lowest:
            chosen, lowest = index, ratio
    return chosen


def match_sky_to_reference(
    image: np.ndarray, reference: np.ndarray, valid: np.ndarray
) -> tuple[np.ndarray, bool]:
    """Move a group's sky background onto another group's.

    Each color channel gets its own surface (see `fit_sky_surface`). A channel
    for which none can be fitted is returned as it came.

    Parameters
    ----------
    image : `numpy.ndarray`
        The group's image (2-D, or color with the channel first) after its
        brightness scale and its overall sky level were matched.
    reference : `numpy.ndarray`
        The image of the group whose sky is kept, same shape and units.
    valid : `numpy.ndarray`
        A boolean mask of the same shape, `True` where both groups hold
        trusted data.

    Returns
    -------
    matched : `numpy.ndarray`
        The image with the fitted difference taken off.
    fitted : `bool`
        `True` when a surface was fitted for every channel.
    """
    channels_image = image[None] if image.ndim == 2 else image
    channels_reference = reference[None] if reference.ndim == 2 else reference
    channels_valid = valid[None] if valid.ndim == 2 else valid
    matched = np.array(channels_image, dtype=np.float64)
    fitted = True
    for channel in range(matched.shape[0]):
        surface = fit_sky_surface(matched[channel] - channels_reference[channel], channels_valid[channel])
        if surface is None:
            fitted = False
            continue
        matched[channel] -= surface
    return (matched[0] if image.ndim == 2 else matched), fitted
