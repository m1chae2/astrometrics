"""Finds where bright neighbors' trails cross a spectrum's sky bands.

The spectrum extractor measures the night sky in two bands beside the
reading box (see `spectrum_extractor`). In a crowded field a bright star's
trail can run through one of those bands, or its glow can reach into one. The
sky level then includes that star's light, and the faint star next to it
looks too dim or noisy. Albireo B has a bright neighbor 9 pixels away: its
spectrum read a signal-to-noise ratio of 2 until the neighbor was kept out of
the sky bands, and 60 afterward.

This module says which pixels of a sky band to leave out. For every placed
star bright enough to matter it gives the places where that star's light
lands on the image:

* its first-order trail on the positive side of the zero order,
* its zero order,
* its first-order trail on the negative side (the mirror of the first).

How wide the leave-out strip is around each of these depends on how bright
the star is. A faint trail fades into the sky noise within a few pixels of
its center. A very bright one has wings that reach 20 pixels or more
(Albireo and Navi, 2026-12-18), which a fixed width would miss.

The width of the strip for one neighbor is found like this.

1. The trail signal-to-noise ratio `S` comes from the placement step
   (`zero_order_placement.estimate_trail_signal_to_noise`). It is the light
   of all the boxes that step reads, over their noise. With `N` boxes, each
   of half-width `h`, the cross-section of a trail is a Gaussian of standard
   deviation ``s = trail width / 2.3548``, and one box holds all the trail
   light ``A * sqrt(2 pi) * s`` for a peak `A`. The noise of one box is
   ``sigma * sqrt(2 h)`` for a pixel noise `sigma`. So the peak over the pixel
   noise is ``A / sigma = S / sqrt(N) * sqrt(2 h) / (sqrt(2 pi) * s)``.
2. The trail's cross-section is modeled as a Moffat profile (a core with
   long wings) of the same width: ``A * (1 + (r / a)**2) ** -beta``, with
   ``a = FWHM / (2 * sqrt(2 ** (1 / beta) - 1))``. A Gaussian is too short:
   Navi's HD 5015 (trail signal-to-noise 2202) has its light 2.3 percent of
   the peak at 10 pixels and 0.6 percent at 15 pixels, where a Gaussian of the
   same width has none. A Moffat with ``beta = 1.2`` gives 1.8 and 0.7
   percent. The wing is only used to size a mask, so a rough profile is
   enough (the stored blur of `neighbor_trail_deblending` is a better fit but
   needs an isolated star).
3. The strip reaches out to where the profile falls to the pixel noise, at
   ``r = a * sqrt((A / sigma) ** (1 / beta) - 1)``. It is never narrower than
   the reading box half-width plus `SKY_NEIGHBOR_MASK_MARGIN_PX`.

For a trail signal-to-noise ratio of 2200 that gives about 20 pixels, and for
one of 300 it gives the floor of about 8 pixels.

A neighbor whose trail lies inside the target's own reading box is the
target's own trail (or a star on the same streak) and is never left out.

What this module does NOT do: it does not change any pixel, and it does not
model the neighbor's light inside the target's box (see
`neighbor_wing_correction`).
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from astrometricslib.foundation.parameter_context import run_basis_value
from astrometricslib.foundation.run_bases import REFERENCE_SETUP_BASES
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import FWHM_PER_SIGMA

# The neighbor sky mask is built but switched off, as
# `neighbor_wing_correction` is. Measured 2026-12-19 on Albireo, Navi and M 57
# against the same runs with the mask off: Albireo B already reads correctly
# without it (signal-to-noise 117, type B), and the gain was small (Albireo
# gained 5 spectra at signal-to-noise 7; the others did not change). The mask
# changed 10 spectral types that have no catalog type to check against, 2 to 5
# percent of the reads fell back to the unmasked sky, and the first version
# cost 22 to 33 percent more run time. While this is `False` the pipeline
# builds no mask and does no mask work, so the results and the run time are
# those of no mask.
NEIGHBOR_SKY_MASK_IS_ON = False

# A star's trail only counts as a neighbor to keep out of the sky when its
# trail signal-to-noise ratio is at least this. The wing of a trail, set
# against the sky noise, grows with that ratio, so a ratio is the natural
# scale. 300 is the lowest gate with no fallback reads in the fields tried:
# at 200 some reads of M 27 and M 57 had both bands covered, at 100 about 45
# percent of Albireo's reads had a pixel left out and three spectra at
# signal-to-noise 7 or more were lost. It sits at the 90th to 98th percentile
# of trail signal-to-noise among the placed stars of Albireo (90.4), M 27
# (96.2), Navi (95.8), M 57 (94.0) and Deneb (98.3), 17 to 38 stars per field.
# The ratio depends on the exposure depth, so it is measured on one stack per
# field.
SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.sky_neighbor_minimum_trail_signal_to_noise",
    default=300.0,
    unit="signal-to-noise",
    description="The weakest trail signal-to-noise ratio of a neighbor that is kept out of the sky bands.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-03",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Albireo", "M 27", "Navi", "M 57", "Deneb", "2026-12-18"),
)

# The least width of the leave-out strip beyond the reading box half-width,
# in pixels. A trail's own half-width is about 2.5 standard deviations (the
# box); 3 more pixels is about two standard deviations of a trail 3.4 px
# wide, which covers a trail's edge and a 1 to 2 px drift of its center from
# the straight line the mask follows. One value was tried (Albireo and Navi,
# 2026-12-18), not swept.
SKY_NEIGHBOR_MASK_MARGIN_PX = TunedParameter(
    name="spectroscopy.sky_neighbor_mask_margin_px",
    default=3.0,
    unit="px",
    description="The least width of the strip kept out of the sky beyond a neighbor's reading box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-03",
)

# The power of the Moffat profile that sizes a neighbor's strip (see the
# module docstring). 1.2 matches the wing of Navi's HD 5015 at 10 and 15
# pixels from its center (2026-12-18, a mean cross-cut of 20 rows). It is a
# match by eye to one star, not a fit.
SKY_NEIGHBOR_WING_POWER = TunedParameter(
    name="spectroscopy.sky_neighbor_wing_power",
    default=1.2,
    unit="index",
    description="The power of the wing profile that sizes the strip kept out of the sky around a neighbor.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-03",
)

# A sky band with more than this fraction of its pixels left out is not used.
# With few pixels left the median is set by a handful of them, and what is
# left is the part nearest the neighbor. 80 percent was given by the design
# (2026-12-18); not swept.
SKY_MASKED_FRACTION_LIMIT = TunedParameter(
    name="spectroscopy.sky_masked_fraction_limit",
    default=0.8,
    unit="fraction",
    description="The largest fraction of a sky band that may be left out before the band is not used.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-03",
)


@dataclass(frozen=True, eq=False)
class NeighborTrails:
    """The bright neighbors whose light the sky bands must avoid.

    Build it with `build_neighbor_trails`. It holds plain numbers only, so it
    is copied to worker processes as it is.

    Attributes
    ----------
    zero_orders_px : `numpy.ndarray`
        Each neighbor's zero order as ``(x, y)`` in image pixels, shape
        ``(count, 2)``, with the fine-tuning shift of the extraction added.
    half_widths_px : `numpy.ndarray`
        The half-width of the strip kept out around each neighbor, in pixels,
        from its brightness (see the module docstring). It is the larger of
        this and the reading box half-width plus `SKY_NEIGHBOR_MASK_MARGIN_PX`
        at every read.
    dispersion_vector : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along a trail.
    first_order_offset_px : `float`
        How far the positive first order starts from the zero order, along
        the vector.
    trail_length_px : `float`
        How long a first-order trail is.
    margin_px : `float`
        `SKY_NEIGHBOR_MASK_MARGIN_PX` as it was when the neighbors were
        chosen.
    """

    zero_orders_px: np.ndarray
    half_widths_px: np.ndarray
    dispersion_vector: tuple[float, float]
    first_order_offset_px: float
    trail_length_px: float
    margin_px: float
    # The rasters made so far, by (orientation, image shape, half-width). Each
    # is made once and then only read. It is not copied to a worker, which
    # makes its own the first time it needs one.
    _rasters: dict[tuple[bool, tuple[int, int], int], np.ndarray] = field(
        default_factory=dict, init=False, repr=False
    )

    def __getstate__(self) -> dict[str, Any]:
        """Give the state to copy to a worker, without the rasters.

        Returns
        -------
        state : `dict`
            The attributes, with an empty raster store.
        """
        state = dict(self.__dict__)
        state["_rasters"] = {}
        return state

    @property
    def count(self) -> int:
        """Give how many neighbors are kept out of the sky bands.

        Returns
        -------
        count : `int`
            The number of neighbors.
        """
        return int(self.half_widths_px.size)

    def _line_axes(
        self, is_horizontal: bool, subset: np.ndarray | None = None
    ) -> tuple[np.ndarray, np.ndarray, float, float, np.ndarray] | None:
        """Give each neighbor's start and step in (along, across) line terms.

        A line is one column of the image when the spectrum runs left to
        right, or one row when it runs top to bottom.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        subset : `numpy.ndarray`, optional
            The indexes of the neighbors to give. Default is all of them.

        Returns
        -------
        axes : `tuple` or `None`
            ``(along_start, across_start, along_step, across_step,
            half_widths)``, or `None` when the trail runs along the lines
            (nothing crosses a line then).
        """
        vector_x, vector_y = self.dispersion_vector
        zero_orders = self.zero_orders_px if subset is None else self.zero_orders_px[subset]
        half_widths = self.half_widths_px if subset is None else self.half_widths_px[subset]
        if is_horizontal:
            along_start, across_start = zero_orders[:, 0], zero_orders[:, 1]
            along_step, across_step = vector_x, vector_y
        else:
            along_start, across_start = zero_orders[:, 1], zero_orders[:, 0]
            along_step, across_step = vector_y, vector_x
        if abs(along_step) < 1e-12:
            return None
        return along_start, across_start, along_step, across_step, half_widths

    def _strips_on_line(
        self,
        is_horizontal: bool,
        line_index: int,
        target_half_width: int,
        subset: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Give the centers and reaches of the strips that cross one line.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        line_index : `int`
            Which column (or row) of the image the line is.
        target_half_width : `int`
            The target's reading box half-width, rounded up.
        subset : `numpy.ndarray`, optional
            The indexes of the neighbors to look at. Default is all.

        Returns
        -------
        centers, reach : `numpy.ndarray`
            The center on the line of each strip that crosses it, and the
            half-width of that strip.
        """
        axes = self._line_axes(is_horizontal, subset)
        if axes is None:
            return np.empty(0), np.empty(0)
        along_start, across_start, along_step, across_step, base_widths = axes
        half_widths = np.maximum(base_widths, target_half_width + self.margin_px)
        # Distance along the trail, from each zero order to this line.
        distance = (line_index - along_start) / along_step
        near_edge = self.first_order_offset_px
        far_edge = near_edge + self.trail_length_px
        on_positive = (distance >= near_edge) & (distance <= far_edge)
        on_negative = (distance <= -near_edge) & (distance >= -far_edge)
        on_zero_order = np.abs(line_index - along_start) <= half_widths
        centers = np.concatenate((
            (across_start + distance * across_step)[on_positive],
            (across_start + distance * across_step)[on_negative],
            across_start[on_zero_order],
        ))
        reach = np.concatenate((
            half_widths[on_positive],
            half_widths[on_negative],
            half_widths[on_zero_order],
        ))
        return centers, reach

    def blocked_intervals(
        self,
        is_horizontal: bool,
        line_index: int,
        target_center: int,
        target_half_width: int,
    ) -> np.ndarray:
        """Give the stretches of one line that the neighbors' light covers.

        A line is one column of the image when the spectrum runs left to
        right, or one row when it runs top to bottom. A neighbor covers the
        line where its positive first order, its zero order or its negative
        first order crosses it. The first orders are straight lines from the
        zero order along the dispersion vector, from `first_order_offset_px`
        to that plus `trail_length_px` (the negative one on the other side).
        The zero order covers the line when it lies within the neighbor's
        half-width of it. A neighbor whose center falls inside the target's
        own reading box is the target's own trail and is skipped.

        This is the plain, one-line form. The pipeline reads the same
        answer from a raster (`band_flags`) and uses this form only for a
        line where a neighbor lies inside the target's box.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        line_index : `int`
            Which column (or row) of the image the line is.
        target_center : `int`
            Where the target's reading box is centered on the line, as a
            pixel index.
        target_half_width : `int`
            How many pixels the target's reading box reaches each side of
            its center, rounded up.

        Returns
        -------
        intervals : `numpy.ndarray`
            Shape ``(count, 2)``: the lowest and highest pixel index of each
            covered stretch of the line, both included. Empty when nothing
            covers the line.
        """
        if self.count == 0:
            return np.empty((0, 2))
        centers, reach = self._strips_on_line(is_horizontal, line_index, target_half_width)
        is_own_trail = np.abs(centers - target_center) <= target_half_width
        centers, reach = centers[~is_own_trail], reach[~is_own_trail]
        return np.column_stack((centers - reach, centers + reach))

    def own_candidates(
        self, is_horizontal: bool, position: tuple[float, float], reach_px: float
    ) -> np.ndarray:
        """Pick the neighbors that could ever lie inside one star's own box.

        A neighbor can only be skipped as the target's own trail where its
        center is inside the target's box. The trails are parallel, so the
        distance across between the target's trail and a neighbor's is the
        same all along them; the zero order is at the same distance. So the
        neighbors worth a check at every read are the few whose distance is
        within `reach_px`.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        position : `tuple` [`float`, `float`]
            The target's zero order ``(x, y)``.
        reach_px : `float`
            How far across a neighbor may be and still count. Make it more
            than the box half-width plus the farthest the traced center may
            stray from the straight line.

        Returns
        -------
        candidates : `numpy.ndarray`
            The indexes of those neighbors.
        """
        axes = self._line_axes(is_horizontal)
        if axes is None:
            return np.empty(0, dtype=int)
        along_start, across_start, along_step, across_step, _ = axes
        target_along, target_across = position if is_horizontal else (position[1], position[0])
        offset = (across_start - target_across) - (along_start - target_along) * across_step / along_step
        return np.flatnonzero(np.abs(offset) <= reach_px)

    def has_own_trail_on_line(
        self,
        is_horizontal: bool,
        line_index: int,
        target_center: int,
        target_half_width: int,
        candidates: np.ndarray | None,
    ) -> bool:
        """Say whether a neighbor lies inside the target's box on one line.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        line_index : `int`
            Which column (or row) of the image the line is.
        target_center : `int`
            Where the target's reading box is centered on the line.
        target_half_width : `int`
            The target's box half-width, rounded up.
        candidates : `numpy.ndarray` or `None`
            The neighbors to check (`own_candidates`). `None` checks them all.

        Returns
        -------
        has_own : `bool`
            `True` when at least one strip crossing the line has its center
            inside the box, so `blocked_intervals` would skip it.
        """
        if candidates is not None and candidates.size == 0:
            return False
        centers, _ = self._strips_on_line(is_horizontal, line_index, target_half_width, candidates)
        return bool(np.any(np.abs(centers - target_center) <= target_half_width))

    def band_flags(
        self,
        is_horizontal: bool,
        image_shape: tuple[int, int],
        line_index: int,
        target_half_width: int,
        band_ranges: tuple[tuple[int, int], tuple[int, int]],
    ) -> tuple[np.ndarray, np.ndarray]:
        """Give which pixels of the two sky bands the neighbors cover.

        The answer is read from a raster of the whole frame that is made once
        for each box half-width (`_raster`). It leaves out no neighbor as the
        target's own trail; the caller checks that first
        (`has_own_trail_on_line`).

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        image_shape : `tuple` [`int`, `int`]
            The image's ``(rows, columns)``.
        line_index : `int`
            Which column (or row) of the image the line is.
        target_half_width : `int`
            The target's box half-width, rounded up.
        band_ranges : `tuple`
            The first pixel and one past the last of the band before and of
            the band after the box (`spectrum_extractor.sky_band_ranges`).

        Returns
        -------
        lower_flags, upper_flags : `numpy.ndarray`
            For each band, `True` where a neighbor covers the pixel.
        """
        raster = self._raster(is_horizontal, image_shape, target_half_width)
        if not 0 <= line_index < raster.shape[0]:
            return np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
        (lower_start, lower_end), (upper_start, upper_end) = band_ranges
        row = raster[line_index]
        return row[lower_start:lower_end], row[upper_start:upper_end]

    def _raster(
        self, is_horizontal: bool, image_shape: tuple[int, int], target_half_width: int
    ) -> np.ndarray:
        """Give the frame's covered pixels, made once and kept.

        The raster has one row for each line and one column for each pixel
        across it, so a band is a slice of one row. Every strip that
        `blocked_intervals` would give on a line covers the pixels from its
        lowest to its highest index there; this paints exactly those pixels
        for all lines at once. The strip widths depend on the target's box
        half-width (the floor `margin_px` beyond it), so there is one raster
        for each half-width in use.

        Parameters
        ----------
        is_horizontal : `bool`
            `True` when the spectrum runs left to right.
        image_shape : `tuple` [`int`, `int`]
            The image's ``(rows, columns)``.
        target_half_width : `int`
            The target's box half-width, rounded up.

        Returns
        -------
        raster : `numpy.ndarray`
            Boolean, shape ``(lines, pixels across)``.
        """
        key = (is_horizontal, image_shape, int(target_half_width))
        raster = self._rasters.get(key)
        if raster is not None:
            return raster
        line_count = image_shape[1] if is_horizontal else image_shape[0]
        across_count = image_shape[0] if is_horizontal else image_shape[1]
        raster = np.zeros((line_count, across_count), dtype=bool)
        axes = self._line_axes(is_horizontal)
        if axes is not None and self.count > 0:
            along_start, across_start, along_step, across_step, base_widths = axes
            reaches = np.maximum(base_widths, target_half_width + self.margin_px)
            near_edge = self.first_order_offset_px
            far_edge = near_edge + self.trail_length_px
            for index in range(self.count):
                start, across, reach = float(along_start[index]), float(across_start[index]), reaches[index]
                # Lines that may be crossed, widened by one so that the exact
                # comparisons below (the ones `_strips_on_line` makes) decide.
                edge_a = start + near_edge * along_step
                edge_b = start + far_edge * along_step
                first_line = int(np.floor(min(edge_a, edge_b, 2 * start - edge_a, 2 * start - edge_b))) - 1
                last_line = int(np.ceil(max(edge_a, edge_b, 2 * start - edge_a, 2 * start - edge_b))) + 1
                lines = np.arange(max(first_line, 0), min(last_line, line_count - 1) + 1)
                distance = (lines - start) / along_step
                on_positive = (distance >= near_edge) & (distance <= far_edge)
                on_negative = (distance <= -near_edge) & (distance >= -far_edge)
                trail_lines = on_positive | on_negative
                centers = across + distance * across_step
                _paint(raster, lines[trail_lines], centers[trail_lines], reach)
                zero_lines = np.arange(
                    max(int(np.floor(start - reach)) - 1, 0),
                    min(int(np.ceil(start + reach)) + 1, line_count - 1) + 1,
                )
                zero_lines = zero_lines[np.abs(zero_lines - start) <= reach]
                _paint(raster, zero_lines, np.full(zero_lines.size, across), reach)
        self._rasters[key] = raster
        return raster


def _paint(raster: np.ndarray, lines: np.ndarray, centers: np.ndarray, reach: float) -> None:
    """Mark the pixels within ``reach`` of each center.

    A pixel is marked when its index is at or above ``center - reach`` and at
    or below ``center + reach``, as `NeighborTrails.blocked_intervals` tests
    it.

    Parameters
    ----------
    raster : `numpy.ndarray`
        Boolean, shape ``(lines, pixels across)``. Changed in place.
    lines : `numpy.ndarray`
        The line indexes to mark on, all inside the raster.
    centers : `numpy.ndarray`
        Where the strip is centered on each of those lines.
    reach : `float`
        The strip's half-width.
    """
    if lines.size == 0:
        return
    lowest = np.maximum(np.ceil(centers - reach).astype(int), 0)
    highest = np.minimum(np.floor(centers + reach).astype(int), raster.shape[1] - 1)
    widths = np.maximum(highest - lowest + 1, 0)
    if int(widths.max()) == 0:
        return
    across = lowest[:, None] + np.arange(int(widths.max()))[None, :]
    inside = across <= highest[:, None]
    raster[np.broadcast_to(lines[:, None], across.shape)[inside], across[inside]] = True


def peak_over_noise(
    trail_signal_to_noise: float,
    trail_width_px: float,
    box_half_width_px: float,
    box_count: float,
) -> float:
    """Give a trail's peak over the noise of one pixel, from its S/N ratio.

    See the module docstring for the derivation.

    Parameters
    ----------
    trail_signal_to_noise : `float`
        The trail signal-to-noise ratio of the placement step.
    trail_width_px : `float`
        The trail's width across (FWHM), in pixels.
    box_half_width_px : `float`
        The half-width of the boxes that estimate read.
    box_count : `float`
        How many boxes that estimate read along the trail.

    Returns
    -------
    ratio : `float`
        The peak of the trail's cross-section over the noise of one pixel.
    """
    sigma_px = trail_width_px / FWHM_PER_SIGMA
    per_box = trail_signal_to_noise / math.sqrt(box_count)
    return per_box * math.sqrt(2.0 * box_half_width_px) / (math.sqrt(2.0 * math.pi) * sigma_px)


def wing_half_width_px(peak_to_noise: float, trail_width_px: float) -> float:
    """Give how far from its center a trail stays above the pixel noise.

    The cross-section is a Moffat profile with the trail's FWHM and
    `SKY_NEIGHBOR_WING_POWER` (see the module docstring).

    Parameters
    ----------
    peak_to_noise : `float`
        The trail's peak over the noise of one pixel (`peak_over_noise`).
    trail_width_px : `float`
        The trail's width across (FWHM), in pixels.

    Returns
    -------
    half_width_px : `float`
        The distance from the center where the profile falls to the noise.
        0 for a trail whose peak is not above the noise.
    """
    power = float(held_value(SKY_NEIGHBOR_WING_POWER))
    scale_px = trail_width_px / (2.0 * math.sqrt(2.0 ** (1.0 / power) - 1.0))
    if peak_to_noise <= 1.0:
        return 0.0
    return scale_px * math.sqrt(peak_to_noise ** (1.0 / power) - 1.0)


def build_neighbor_trails(
    placed_stars: Iterable[tuple[tuple[float, float], float | None]],
    dispersion_vector: tuple[float, float],
    first_order_offset_px: float,
    trail_length_px: float,
    dispersion_offset_px: tuple[float, float],
    box_half_width_px: float,
    box_count: float,
    trail_width_px: float | None = None,
) -> NeighborTrails | None:
    """Choose the neighbors to keep out of the sky bands and size their strips.

    Parameters
    ----------
    placed_stars : `~collections.abc.Iterable` [`tuple`]
        Each placed star as its zero order ``(x, y)`` and its trail
        signal-to-noise ratio, or `None` for a star with no estimate (it is
        not kept out).
    dispersion_vector : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along a trail.
    first_order_offset_px : `float`
        How far the positive first order starts from the zero order.
    trail_length_px : `float`
        How long a first-order trail is.
    dispersion_offset_px : `tuple` [`float`, `float`]
        The fine-tuning shift ``(x, y)`` the extraction adds to a star's
        position.
    box_half_width_px : `float`
        The half-width of the boxes of the trail estimate (the configured
        extraction radius).
    box_count : `float`
        How many boxes that estimate read along a trail.
    trail_width_px : `float`, optional
        The trail's width across (FWHM). Left out, the run's trail width (or
        the reference setup's) is used.

    Returns
    -------
    neighbors : `NeighborTrails` or `None`
        The neighbors at or above `SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE`,
        or `None` when there is none.
    """
    gate = float(held_value(SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE))
    margin_px = float(held_value(SKY_NEIGHBOR_MASK_MARGIN_PX))
    if trail_width_px is None:
        trail_width_px = _current_trail_width_px()
    kept_positions: list[tuple[float, float]] = []
    kept_half_widths: list[float] = []
    for (x_px, y_px), signal_to_noise in placed_stars:
        if signal_to_noise is None or not math.isfinite(signal_to_noise) or signal_to_noise < gate:
            continue
        ratio = peak_over_noise(signal_to_noise, trail_width_px, box_half_width_px, box_count)
        kept_positions.append((x_px + dispersion_offset_px[0], y_px + dispersion_offset_px[1]))
        kept_half_widths.append(wing_half_width_px(ratio, trail_width_px))
    if not kept_positions:
        return None
    return NeighborTrails(
        zero_orders_px=np.asarray(kept_positions, dtype=float),
        half_widths_px=np.asarray(kept_half_widths, dtype=float),
        dispersion_vector=(float(dispersion_vector[0]), float(dispersion_vector[1])),
        first_order_offset_px=float(first_order_offset_px),
        trail_length_px=float(trail_length_px),
        margin_px=margin_px,
    )


def _current_trail_width_px() -> float:
    """Give the trail width of the run, or of the reference setup.

    Returns
    -------
    trail_width_px : `float`
        The recorded run's trail width (FWHM), in pixels.
    """
    return float(run_basis_value(RunBasis.TRAIL_WIDTH_PX) or REFERENCE_SETUP_BASES[RunBasis.TRAIL_WIDTH_PX])
