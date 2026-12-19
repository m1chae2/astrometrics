"""Finds the samples of a spectrum that lie under another star's dot.

A star's spectrum is the light in a narrow box along its trail, minus the sky
read in two strips beside the box. When another star's bright dot (its zero
order) lies on the box, its light is added to the spectrum. When it lies on a
sky strip, its light is taken off as "sky", and the spectrum can swing far
below zero. Real case (Gaia DR3 1832983533889790848 on the M 27 spectral
stack): the brightness jumped to +228,000 and then -248,000 three samples
later, where it is normally 18,000, and the plot had one huge spike.

A dot only matters when it is bright next to the star's own light. A faint
dot (a magnitude 11 star beside a magnitude 3.6 trail) lies in a sky strip
for many samples and changes nothing. So a sample is blanked only when the
dots near it add at least a set share of the star's own light there.

A sample is near a dot when the dot's center lies within the dot radius of the
sample's box or of either sky strip. The radius is
`ZERO_ORDER_PEAK_HALF_WINDOW_PX` (about two star widths, the half-size of the
box the pipeline already uses to read a zero order's peak). Only the dots of
other stars count: the star's own zero order is not on its own trail.

The share of one dot at one sample:

* The dot's light is spread evenly over a square of side
  ``2 * _ZERO_ORDER_BOX_HALF_WIDTH_PX + 1`` pixels (the box its flux was
  measured in). The sample is a slice one step long (the spacing between
  samples) along the trail. The dot adds its light times the share of the
  square that lies inside the slice of the box.
* On a sky strip, the slice of the dot's light inside the strip raises the
  sky level by that light divided by the strip's pixels in the slice. The
  sky level is the mean of the two strips' medians, so half of that is used.
  The error in the box is this level change times the box's pixels in the
  slice. The strip's width cancels the slice length, leaving
  ``light_in_strip * box_width / strip_width / 2``. A median ignores a few
  bright pixels (and the strips are also sigma-clipped), so this error is
  an upper bound: the true error is smaller, never larger.
* The share is the dot's added light divided by the star's own light in the
  box at that sample. The shares of all dots at a sample add up.

This module changes no pixel and no brightness. The caller marks the samples
(see `SpectroscopyPipeline._mask_samples_under_other_dots`).
"""

import math
from dataclasses import dataclass

import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction import (
    _ZERO_ORDER_BOX_HALF_WIDTH_PX,
    StarTrace,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_frame_check import (
    ZERO_ORDER_PEAK_HALF_WINDOW_PX,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    SKY_BAND_GAP_PX,
    SKY_BAND_WIDTH_PX,
)


@dataclass(frozen=True)
class SamplesUnderOtherDots:
    """Which samples of one spectrum lie under another star's dot.

    Attributes
    ----------
    is_bad : `numpy.ndarray`
        Boolean, one value for each sample: `True` where the dots near the
        sample add at least `share_limit` of the star's own light.
    share : `numpy.ndarray`
        For each sample, the summed share of the dots near it (0.0 where no
        dot is near).
    dots : `list` [`dict`]
        The dots that caused at least one blanked sample, most samples first.
        Each has ``"x_px"`` and ``"y_px"`` (the dot's position on the image),
        ``"flux"`` (the dot's light), ``"sample_count"`` (how many samples
        were blanked because of it) and ``"largest_share"`` (its largest
        share at one sample).
    dots_below_limit : `list` [`dict`]
        The dots that were near at least one sample but caused no blanking,
        in the same form, with ``"sample_count"`` the number of samples they
        were near.
    dot_radius_px : `float`
        The radius that was used.
    share_limit : `float`
        The share at or above which a sample is blanked.
    """

    is_bad: np.ndarray
    share: np.ndarray
    dots: list[dict[str, float]]
    dots_below_limit: list[dict[str, float]]
    dot_radius_px: float
    share_limit: float


def _overlap_fraction(
    low: np.ndarray | float, high: np.ndarray | float, center: np.ndarray | float, side: float
) -> np.ndarray:
    """Give the share of a dot's length that falls inside an interval.

    Parameters
    ----------
    low, high : `numpy.ndarray` or `float`
        The ends of the interval.
    center : `numpy.ndarray` or `float`
        The middle of the dot, on the same axis.
    side : `float`
        The length of the dot's square.

    Returns
    -------
    fraction : `numpy.ndarray`
        The length of the dot inside the interval divided by `side`.
    """
    overlap = np.minimum(high, center + side / 2) - np.maximum(low, center - side / 2)
    return np.clip(overlap / side, 0.0, 1.0)


def find_samples_under_other_dots(
    trace: StarTrace,
    dispersion_vector: tuple[float, float],
    other_dots: list[tuple[float, float, float]],
    share_limit: float,
) -> SamplesUnderOtherDots:
    """Find the samples of one trail that another star's dot spoils.

    Parameters
    ----------
    trace : `StarTrace`
        Where each sample was read on the image, the half-width of its box
        and the star's own light in the box (`box_flux`).
    dispersion_vector : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along the trail.
    other_dots : `list` [`tuple`]
        The ``(x, y, flux)`` of every other star the run placed, with or
        without a spectrum: its zero-order position and the light of the dot
        (a dot with no light above the sky adds nothing).
    share_limit : `float`
        A sample is blanked when the dots near it add at least this share of
        the star's own light there.

    Returns
    -------
    samples : `SamplesUnderOtherDots`
        The flag and share of each sample and the dots responsible.
    """
    radius = float(resolve(ZERO_ORDER_PEAK_HALF_WINDOW_PX).value)
    gap = math.ceil(float(resolve(SKY_BAND_GAP_PX).value))
    band_width = float(resolve(SKY_BAND_WIDTH_PX).value)
    dot_side = 2.0 * _ZERO_ORDER_BOX_HALF_WIDTH_PX + 1.0
    box_edge = np.ceil(np.asarray(trace.box_half_width_px, dtype=float) - 0.5) + 0.5
    strip_near = box_edge + gap
    strip_far = strip_near + band_width
    box_width = 2.0 * box_edge
    # How far across the trail the outer edge of the sky strips reaches (the
    # same rule as `sky_band_ranges`: whole pixels of box, then the gap, then
    # the strip).
    reach = np.ceil(np.asarray(trace.box_half_width_px, dtype=float) - 0.5) + gap + band_width
    step = float(np.median(np.abs(np.diff(trace.distance_px)))) if trace.distance_px.size > 1 else 1.0
    step = step if step > 0 else 1.0
    own_light = np.abs(np.nan_to_num(np.asarray(trace.box_flux, dtype=float)))
    own_light = np.where(own_light > 0, own_light, np.inf)
    share = np.zeros(trace.x_px.size, dtype=float)
    touched_by_dot: list[tuple[float, float, float, np.ndarray, np.ndarray]] = []
    along_x, along_y = float(dispersion_vector[0]), float(dispersion_vector[1])
    for dot_x, dot_y, dot_flux in other_dots:
        offset_x = dot_x - trace.x_px
        offset_y = dot_y - trace.y_px
        along = offset_x * along_x + offset_y * along_y
        across = -offset_x * along_y + offset_y * along_x
        # Distance from the dot to the line of pixels that spans the box and
        # both strips at this sample.
        across_outside = across - np.clip(across, -reach, reach)
        touched = np.hypot(along, across_outside) <= radius
        if not touched.any():
            continue
        # Positions of the dot relative to the sample: along the slice and
        # across the trail (the slice spans `step` along, the dot `dot_side`).
        along_fraction = _overlap_fraction(-step / 2, step / 2, along, dot_side)
        in_box = _overlap_fraction(-box_edge, box_edge, across, dot_side)
        in_strips = _overlap_fraction(strip_near, strip_far, across, dot_side) + _overlap_fraction(
            -strip_far, -strip_near, across, dot_side
        )
        light_in_box = max(float(dot_flux), 0.0) * along_fraction * in_box
        light_in_strips = max(float(dot_flux), 0.0) * along_fraction * in_strips
        # Half, because the sky is the mean of the two strips' medians.
        added = light_in_box + 0.5 * light_in_strips * box_width / band_width
        dot_share = np.where(touched, added / own_light, 0.0)
        share += dot_share
        touched_by_dot.append((float(dot_x), float(dot_y), float(dot_flux), touched, dot_share))
    is_bad = share >= share_limit
    dots: list[dict[str, float]] = []
    dots_below_limit: list[dict[str, float]] = []
    for dot_x, dot_y, dot_flux, touched, dot_share in touched_by_dot:
        responsible = touched & is_bad & (dot_share > 0)
        record = {
            "x_px": dot_x,
            "y_px": dot_y,
            "flux": dot_flux,
            "sample_count": float(responsible.sum() if responsible.any() else touched.sum()),
            "largest_share": float(dot_share.max()),
        }
        (dots if responsible.any() else dots_below_limit).append(record)
    dots.sort(key=lambda dot: -dot["sample_count"])
    dots_below_limit.sort(key=lambda dot: -dot["largest_share"])
    return SamplesUnderOtherDots(
        is_bad=is_bad,
        share=share,
        dots=dots,
        dots_below_limit=dots_below_limit,
        dot_radius_px=radius,
        share_limit=share_limit,
    )
