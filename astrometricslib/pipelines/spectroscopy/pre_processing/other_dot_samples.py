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

A sample is near a dot when the dot's measured footprint (see below) reaches
the sample's box or either sky strip. Only the dots of other stars count: the
star's own zero order is not on its own trail.

How big a dot is depends on how bright it is, so each dot is measured on the
image (`measure_dot_profile`). The image is read along the trail and across it
through the dot's center, in a strip a few pixels wide. Walking outward from
the center, the profile ends on each side where the light above the local sky
first falls to `DOT_EDGE_SIGMA` times the pixel noise. What is left is the
dot's footprint and the way its light is spread inside it. A bright dot has
wide wings and a faint one has none, so a fixed square would be too small for
the first and too big for the second. Real case (Gaia DR3
1563566664968677120 on the Alcor spectral stack): a magnitude 7.5 dot, about
6 pixels long and 16 pixels wide at the half-light edge, lay on a sky strip.
The old square (7 by 7 pixels) blanked 8 samples, and the real damage covered
twice as many.

The share of one dot at one sample:

* The dot's light is spread over its measured profile, along the trail and
  across it. The sample is a slice one step long (the spacing between
  samples) along the trail. The dot adds its light times the share of its
  profile that lies inside the slice of the box. The light is the dot's
  7 by 7 pixel flux (the box its flux was measured in) scaled up to the whole
  profile, so the profile and the measured flux agree.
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

The dots of stars the run did not place (`unlisted_dots`) follow three more
rules, because their light comes from a catalog magnitude:

* Only their light in the box counts. On 1,562 readings with such a dot 8 to
  17 pixels to the side (Navi, Schedar and M 57), the spectrum changed by
  0 to 14 percent of the dot's light, because the sky level ignores a few
  bright pixels. In the box, 80 to 113 percent of the predicted light was
  there.
* The dot must stand out: its light must reach
  `UNLISTED_DOT_MINIMUM_SIGNIFICANCE` times the noise of the samples under it.
* A bump that holds more than `UNEXPLAINED_BUMP_RATIO` times the light the
  dots can give is not theirs. It is the star's own, such as an emission line,
  and is kept.

When no image is given, every dot is a uniform square
``2 * _ZERO_ORDER_BOX_HALF_WIDTH_PX + 1`` pixels wide, as before.

This module changes no pixel and no brightness. The caller marks the samples
(see `SpectroscopyPipeline._mask_samples_under_other_dots`).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import map_coordinates, maximum_filter1d

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction import (
    _ZERO_ORDER_BOX_HALF_WIDTH_PX,
    StarTrace,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    SKY_BAND_GAP_PX,
    SKY_BAND_WIDTH_PX,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

# A dot's profile is cut where its light above the local sky first falls to
# this many times the pixel noise. At 3 sigma a single pixel is noise less than
# 0.3 percent of the time, so the walk outward from the dot's center stops at
# the true edge of the wings and not at a noise spike. A lower value reaches
# further into the wings but starts to follow the noise. Measured on one dot
# (HD 116798, magnitude 7.5, Alcor stack, 2026-12-19): the real damage to the
# star beside it covered the trail from 435 to 451 pixels along and the dot was
# about 16 pixels wide across. The profile reached 2 sigma: -10.5 to +11.5
# along and -17.5 to +10.5 across; 3 sigma: -9.5 to +10.5 and -16.5 to +8.5;
# 5 sigma: -7.5 to +8.5 and -14.5 to +7.5; 8 sigma: -6.5 to +7.5 and -7.5 to
# +6.5. Only 3 sigma or lower matches the real damage on both axes. One dot,
# so partly measured.
DOT_EDGE_SIGMA = TunedParameter(
    name="spectroscopy.dot_edge_sigma",
    default=3.0,
    unit="sigma",
    description="The dot's profile ends where its light above the sky falls to this many noise units.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D45",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
)

# How far from the dot's center the image is read to measure its profile and to
# find the local sky and noise (the sky is the median of the square cutout of
# this half-width). It must reach past the wings of a bright dot: the Alcor dot
# (magnitude 7.5) ended 16 pixels from its center across the trail. 30 pixels
# is about twice that. A dot whose wings reach further is cut here, so its
# footprint is a lower bound.
DOT_PROFILE_HALF_LENGTH_PX = TunedParameter(
    name="spectroscopy.dot_profile_half_length_px",
    default=30,
    unit="px",
    description="How far from a dot's center its profile is read.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D45",
)

# A bump on the trail that holds more than this many times the light predicted
# for the unlisted dots there is the star's own light. The prediction from a
# magnitude is good to 0.10 to 0.17 magnitudes (Navi, 2026-12-21), so a factor
# of 2 (0.75 magnitudes) is more than 4 times its scatter.
UNEXPLAINED_BUMP_RATIO = TunedParameter(
    name="spectroscopy.unexplained_bump_ratio",
    default=2.0,
    unit="ratio",
    description="A bump with more than this many times an unlisted dot's light is the star's own.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D45",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Navi",),
)

# An unlisted dot blanks samples only when its light in the box is at least
# this many times the noise of that sum. Measured on 2026-12-22 by adding dots
# to stored spectra. On 211 places with no found line, the line test called
# 1.4% of the dots of 1 times the noise a bump, 9.0% at 5 and 9 to 13% above.
# So from 5 on a dot is taken for a line as often as a much brighter one. A dot
# below 5 stays in: right on a found dip it moves the depth by about 4 times
# its error or less (the median of 331 dips). On 650 spectra of 5 stacks a
# limit of 3 blanks 45% more samples than 5 and changes 4 more verdicts of
# found lines. These numbers need error bars that match the real noise.
UNLISTED_DOT_MINIMUM_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.unlisted_dot_minimum_significance",
    default=5.0,
    unit="signal-to-noise",
    description="The least light, over its noise, for which an unlisted dot blanks samples.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D45",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Albireo", "M 13", "M 57", "Navi", "Schedar"),
)

# How many times its own noise a bump must reach to be called real light.
_BUMP_MINIMUM_SIGNIFICANCE = 3.0

# A measured profile that puts less than this share of an unlisted dot's light
# in the 7 by 7 box has followed something else, such as the trail or a line.
_MINIMUM_DOT_BOX_SHARE = 0.5

# How far the sky map can put an unlisted dot from its true place. The median
# distance was 1.3 pixels for the 378 placed stars of Navi (2026-12-21).
_UNLISTED_DOT_POSITION_ERROR_PX = 1.3

# The strip the profile is averaged over, as pixels on each side of the line
# through the dot's center. Three pixels wide (1 each side) keeps the profile
# at the dot's core and still averages some noise. Not varied.
_PROFILE_STRIP_HALF_WIDTH_PX = 1


@dataclass(frozen=True)
class DotProfile:
    """How one dot's light is spread along the trail and across it.

    Both profiles are cumulative: the share of the dot's light up to a
    position. The positions are pixels from the dot's center.

    Attributes
    ----------
    along_edges, across_edges : `numpy.ndarray`
        The pixel edges of the profile (each pixel is one step, centered on a
        whole number of pixels from the center).
    along_cumulative, across_cumulative : `numpy.ndarray`
        The share, 0 to 1, of the dot's light below each edge.
    box_share : `float`
        The share of the dot's light inside the 7 by 7 pixel box its flux was
        measured in.
    is_measured : `bool`
        `True` when the profile was read from the image, `False` for the
        uniform square used when no image was given or the dot's center is not
        above the sky.
    """

    along_edges: np.ndarray
    along_cumulative: np.ndarray
    across_edges: np.ndarray
    across_cumulative: np.ndarray
    box_share: float
    is_measured: bool

    @property
    def along_range(self) -> tuple[float, float]:
        """Give how far the dot reaches along the trail.

        Returns
        -------
        range : `tuple` [`float`, `float`]
            The lowest and highest position, in pixels from the center.
        """
        return float(self.along_edges[0]), float(self.along_edges[-1])

    @property
    def across_range(self) -> tuple[float, float]:
        """Give how far the dot reaches across the trail.

        Returns
        -------
        range : `tuple` [`float`, `float`]
            The lowest and highest position, in pixels from the center.
        """
        return float(self.across_edges[0]), float(self.across_edges[-1])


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
        ``"flux"`` (the dot's light), ``"along_extent_px"`` and
        ``"across_extent_px"`` (how far the measured dot reaches from its
        center along the trail and across it, the larger side),
        ``"sample_count"`` (how many samples were blanked because of it) and
        ``"largest_share"`` (its largest share at one sample).
    dots_below_limit : `list` [`dict`]
        The dots that were near at least one sample but caused no blanking,
        in the same form, with ``"sample_count"`` the number of samples they
        were near.
    dot_radius_px : `float`
        The largest distance from a dot's center to its edge among the dots
        that were near a sample (0.0 when none was near).
    share_limit : `float`
        The share at or above which a sample is blanked.
    """

    is_bad: np.ndarray
    share: np.ndarray
    dots: list[dict[str, float]]
    dots_below_limit: list[dict[str, float]]
    dot_radius_px: float
    share_limit: float


def _uniform_profile() -> DotProfile:
    """Give the profile of a uniform square the size of the flux box.

    Returns
    -------
    profile : `DotProfile`
        Light spread evenly over ``2 * _ZERO_ORDER_BOX_HALF_WIDTH_PX + 1``
        pixels along the trail and across it.
    """
    half_side = _ZERO_ORDER_BOX_HALF_WIDTH_PX + 0.5
    edges = np.array([-half_side, half_side])
    return DotProfile(edges, np.array([0.0, 1.0]), edges.copy(), np.array([0.0, 1.0]), 1.0, False)


def _share_between(
    edges: np.ndarray, cumulative: np.ndarray, low: np.ndarray | float, high: np.ndarray | float
) -> np.ndarray:
    """Give the share of a dot's light that falls inside an interval.

    Parameters
    ----------
    edges, cumulative : `numpy.ndarray`
        One of a `DotProfile`'s cumulative profiles.
    low, high : `numpy.ndarray` or `float`
        The ends of the interval, in pixels from the dot's center.

    Returns
    -------
    share : `numpy.ndarray`
        The share of the dot's light between `low` and `high`, 0 to 1.
    """
    return np.clip(np.interp(high, edges, cumulative) - np.interp(low, edges, cumulative), 0.0, 1.0)


def _profile_through(
    image_data: np.ndarray,
    center: tuple[float, float],
    direction: tuple[float, float],
    strip_direction: tuple[float, float],
    half_length: int,
) -> np.ndarray:
    """Read the image along a line through a point, averaged over a strip.

    Parameters
    ----------
    image_data : `numpy.ndarray`
        The image.
    center : `tuple` [`float`, `float`]
        The ``(x, y)`` the line goes through.
    direction : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along the line.
    strip_direction : `tuple` [`float`, `float`]
        The unit vector across the line, along which the strip is averaged.
    half_length : `int`
        The number of pixels read on each side of the center.

    Returns
    -------
    profile : `numpy.ndarray`
        The strip average at each whole pixel from ``-half_length`` to
        `half_length`, by linear interpolation of the image.
    """
    steps = np.arange(-half_length, half_length + 1, dtype=float)
    readings = []
    for strip_offset in range(-_PROFILE_STRIP_HALF_WIDTH_PX, _PROFILE_STRIP_HALF_WIDTH_PX + 1):
        columns = center[0] + steps * direction[0] + strip_offset * strip_direction[0]
        rows = center[1] + steps * direction[1] + strip_offset * strip_direction[1]
        readings.append(map_coordinates(image_data, [rows, columns], order=1, mode="nearest"))
    return np.mean(readings, axis=0)


def _cumulative_profile(excess: np.ndarray, threshold: float) -> tuple[np.ndarray, np.ndarray] | None:
    """Turn a profile into the cumulative light inside its measured edges.

    Parameters
    ----------
    excess : `numpy.ndarray`
        The light above the sky at each whole pixel from the center, with the
        center in the middle of the array.
    threshold : `float`
        The profile ends on each side before the first pixel that is not
        above this.

    Returns
    -------
    profile : `tuple` [`numpy.ndarray`, `numpy.ndarray`] or `None`
        The pixel edges and the cumulative share of the light, or `None` when
        the center pixel is not above the threshold.
    """
    center = excess.size // 2
    if not excess[center] > threshold:
        return None
    first = last = center
    while first > 0 and excess[first - 1] > threshold:
        first -= 1
    while last < excess.size - 1 and excess[last + 1] > threshold:
        last += 1
    weights = excess[first : last + 1]
    cumulative = np.concatenate(([0.0], np.cumsum(weights))) / float(np.sum(weights))
    edges = np.arange(first - center, last - center + 2, dtype=float) - 0.5
    return edges, cumulative


def measure_dot_profile(
    image_data: np.ndarray,
    x: float,
    y: float,
    dispersion_vector: tuple[float, float],
    *,
    is_on_trail: bool = False,
) -> DotProfile:
    """Measure how far a dot reaches along the trail and across it.

    The image is read through the dot's center along the trail and across it
    (see the module docstring). The local sky is the median of the cutout
    around the dot and the pixel noise is its robust spread. The profile on
    each side ends before the first pixel whose light above the sky is not
    above `DOT_EDGE_SIGMA` times the noise.

    Parameters
    ----------
    image_data : `numpy.ndarray`
        The image.
    x, y : `float`
        The dot's center, in pixels.
    dispersion_vector : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along the trail.
    is_on_trail : `bool`, optional
        Take the light of the trail under the dot off the profile along the
        trail (the median of that profile), so the walk outward does not
        follow the trail.

    Returns
    -------
    profile : `DotProfile`
        The measured profile. A dot whose center is not above the edge level,
        or one in an image with no measurable noise (a made-up image), gets the
        uniform square.
    """
    half_length = int(held_value(DOT_PROFILE_HALF_LENGTH_PX))
    column, row = round(x), round(y)
    cutout = image_data[
        max(row - half_length, 0) : row + half_length + 1,
        max(column - half_length, 0) : column + half_length + 1,
    ]
    if cutout.size == 0:
        return _uniform_profile()
    sky = float(np.nanmedian(cutout))
    noise = float(robust_sigma(cutout))
    if not np.isfinite(sky) or not noise > 0:
        return _uniform_profile()
    threshold = float(held_value(DOT_EDGE_SIGMA)) * noise
    along_x, along_y = float(dispersion_vector[0]), float(dispersion_vector[1])
    along = (along_x, along_y)
    across = (-along_y, along_x)
    along_light = _profile_through(image_data, (x, y), along, across, half_length) - sky
    if is_on_trail:
        along_light = along_light - max(float(np.nanmedian(along_light)), 0.0)
    along_profile = _cumulative_profile(along_light, threshold)
    across_profile = _cumulative_profile(
        _profile_through(image_data, (x, y), across, along, half_length) - sky, threshold
    )
    if along_profile is None or across_profile is None:
        return _uniform_profile()
    box_edge = _ZERO_ORDER_BOX_HALF_WIDTH_PX + 0.5
    box_share = float(
        _share_between(*along_profile, -box_edge, box_edge)
        * _share_between(*across_profile, -box_edge, box_edge)
    )
    return DotProfile(*along_profile, *across_profile, max(box_share, 0.0), True)


def _unlisted_dots_near(
    trace: StarTrace,
    dispersion_vector: tuple[float, float],
    unlisted_dots: Sequence[tuple[float, float, float]],
    image_data: np.ndarray | None,
) -> list[tuple[tuple[float, float, float], DotProfile]]:
    """Pick the unlisted dots that can reach the box, with their profiles.

    Parameters
    ----------
    trace : `StarTrace`
        Where each sample was read.
    dispersion_vector : `tuple` [`float`, `float`]
        The unit vector ``(x, y)`` along the trail.
    unlisted_dots : `Sequence` [`tuple`]
        The ``(x, y, flux)`` of each dot.
    image_data : `numpy.ndarray` or `None`
        The image.

    Returns
    -------
    near : `list` [`tuple`]
        Each near dot and its profile: the measured one when it reaches past
        the flux box and still holds most of its light there, else the
        uniform square.
    """
    if not len(unlisted_dots) or not trace.x_px.size:
        return []
    dots = np.asarray(unlisted_dots, dtype=float)
    margin = float(held_value(DOT_PROFILE_HALF_LENGTH_PX)) + float(np.max(trace.box_half_width_px)) + 1.0
    is_near = (
        (dots[:, 0] > trace.x_px.min() - margin)
        & (dots[:, 0] < trace.x_px.max() + margin)
        & (dots[:, 1] > trace.y_px.min() - margin)
        & (dots[:, 1] < trace.y_px.max() + margin)
    )
    near = []
    for dot_x, dot_y, dot_flux in dots[is_near].tolist():
        profile = _uniform_profile()
        if image_data is not None:
            measured = measure_dot_profile(image_data, dot_x, dot_y, dispersion_vector, is_on_trail=True)
            if _MINIMUM_DOT_BOX_SHARE <= measured.box_share < 1.0:
                profile = measured
        near.append(((dot_x, dot_y, dot_flux), profile))
    return near


def _light_over_noise(
    light: np.ndarray, sample_errors: np.ndarray, sample_correlation: Sequence[float]
) -> float:
    """Give a dot's light in the box over the noise of the samples under it.

    Parameters
    ----------
    light : `numpy.ndarray`
        The light the dot adds at each sample.
    sample_errors : `numpy.ndarray`
        The error of each sample's brightness.
    sample_correlation : `Sequence` [`float`]
        How much noise samples 1, 2, ... apart share (empty for none).

    Returns
    -------
    ratio : `float`
        The summed light over the error of that sum, 0.0 for no light and
        infinity when no error is known.
    """
    under = np.flatnonzero((light > 0) & np.isfinite(sample_errors))
    if not under.size:
        return math.inf if (light > 0).any() else 0.0
    shared = np.concatenate(([1.0], np.asarray(sample_correlation, dtype=float), [0.0]))
    apart = np.minimum(np.abs(under[:, None] - under), shared.size - 1)
    errors = sample_errors[under]
    noise = math.sqrt(float(errors @ shared[apart] @ errors))
    return float(light[under].sum()) / noise if noise > 0 else math.inf


def _has_unexplained_bump(box_flux: np.ndarray, is_under_dot: np.ndarray, dot_light: np.ndarray) -> bool:
    """Say whether a bump is too bright to be the light of the dots there.

    Parameters
    ----------
    box_flux : `numpy.ndarray`
        The star's light at each sample.
    is_under_dot : `numpy.ndarray`
        Boolean: the samples one dot would blank.
    dot_light : `numpy.ndarray`
        The light all unlisted dots add at each sample.

    Returns
    -------
    has_bump : `bool`
        `True` when the light above the samples on both sides is more than
        `UNEXPLAINED_BUMP_RATIO` times the dots' light and stands clear of the
        noise. `False` when a side has no samples to compare with.
    """
    under = np.flatnonzero(is_under_dot)
    first, last = int(under[0]), int(under[-1])
    side = last - first + 1
    before, after = box_flux[max(first - side, 0) : first], box_flux[last + 1 : last + 1 + side]
    if not np.isfinite(before).any() or not np.isfinite(after).any():
        return False
    beside = np.concatenate((before, after))
    level, scatter = float(np.nanmedian(beside)), float(robust_sigma(beside[np.isfinite(beside)]))
    bump = float(np.nansum(box_flux[under] - level))
    return bump > float(held_value(UNEXPLAINED_BUMP_RATIO)) * float(
        dot_light[under].sum()
    ) and bump > _BUMP_MINIMUM_SIGNIFICANCE * scatter * math.sqrt(under.size)


def find_samples_under_other_dots(
    trace: StarTrace,
    dispersion_vector: tuple[float, float],
    other_dots: list[tuple[float, float, float]],
    share_limit: float,
    image_data: np.ndarray | None = None,
    unlisted_dots: Sequence[tuple[float, float, float]] = (),
    sample_errors: np.ndarray | None = None,
    sample_correlation: Sequence[float] = (),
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
    image_data : `numpy.ndarray`, optional
        The image, to measure each dot's size and profile
        (`measure_dot_profile`). Without it every dot is a uniform square of
        7 by 7 pixels.
    unlisted_dots : `Sequence` [`tuple`], optional
        The ``(x, y, flux)`` of the dots of stars the run did not place (see
        `unlisted_dots.find_unlisted_dots`). One that blanks nothing is not
        recorded.
    sample_errors : `numpy.ndarray`, optional
        The error of each sample of `trace.box_flux`, to leave out unlisted
        dots that are lost in the noise. Without it none is left out.
    sample_correlation : `Sequence` [`float`], optional
        How much noise samples 1, 2, ... apart share.

    Returns
    -------
    samples : `SamplesUnderOtherDots`
        The flag and share of each sample and the dots responsible.
    """
    gap = math.ceil(float(resolve(SKY_BAND_GAP_PX).value))
    band_width = float(resolve(SKY_BAND_WIDTH_PX).value)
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
    touched_by_dot: list[tuple[float, float, float, DotProfile, np.ndarray, np.ndarray]] = []
    along_x, along_y = float(dispersion_vector[0]), float(dispersion_vector[1])
    listed = [
        (
            dot,
            _uniform_profile()
            if image_data is None
            else measure_dot_profile(image_data, dot[0], dot[1], (along_x, along_y)),
        )
        for dot in other_dots
    ]
    unlisted = _unlisted_dots_near(trace, (along_x, along_y), unlisted_dots, image_data)
    unlisted_light = np.zeros(trace.x_px.size, dtype=float)
    touched_by_unlisted_dot: list[tuple[float, float, float, DotProfile, np.ndarray, np.ndarray]] = []
    for dot_index, ((dot_x, dot_y, dot_flux), profile) in enumerate([*listed, *unlisted]):
        offset_x = dot_x - trace.x_px
        offset_y = dot_y - trace.y_px
        along = offset_x * along_x + offset_y * along_y
        across = -offset_x * along_y + offset_y * along_x
        # The dot touches a sample when its footprint reaches the slice of the
        # sample along the trail and the line of pixels that spans the box and
        # both strips across it.
        along_low, along_high = profile.along_range
        across_low, across_high = profile.across_range
        touched = (
            (along + along_high >= -step / 2)
            & (along + along_low <= step / 2)
            & (across + across_high >= -reach)
            & (across + across_low <= reach)
        )
        if not touched.any():
            continue
        # The share of the dot's light in the slice along the trail, and on
        # the box and the two strips across it. The positions are the
        # sample's, seen from the dot's center.
        along_fraction = _share_between(
            profile.along_edges, profile.along_cumulative, -step / 2 - along, step / 2 - along
        )
        in_box = _share_between(
            profile.across_edges, profile.across_cumulative, -box_edge - across, box_edge - across
        )
        in_strips = _share_between(
            profile.across_edges, profile.across_cumulative, strip_near - across, strip_far - across
        ) + _share_between(
            profile.across_edges, profile.across_cumulative, -strip_far - across, -strip_near - across
        )
        # The flux was measured in the 7 by 7 box; the whole profile holds
        # more.
        total_light = max(float(dot_flux), 0.0) / profile.box_share if profile.box_share > 0 else 0.0
        light_in_box = total_light * along_fraction * in_box
        if dot_index >= len(listed):
            # An unlisted dot: only its light in the box counts.
            unlisted_light += light_in_box
            if sample_errors is not None and _light_over_noise(
                light_in_box, sample_errors, sample_correlation
            ) < float(held_value(UNLISTED_DOT_MINIMUM_SIGNIFICANCE)):
                continue
            # The dot may sit a little to either side of its mapped place.
            shift = round(_UNLISTED_DOT_POSITION_ERROR_PX / step)
            dot_share = maximum_filter1d(light_in_box / own_light, 2 * shift + 1)
            touched_by_unlisted_dot.append((dot_x, dot_y, dot_flux, profile, touched, dot_share))
            continue
        light_in_strips = total_light * along_fraction * in_strips
        # Half, because the sky is the mean of the two strips' medians.
        added = light_in_box + 0.5 * light_in_strips * box_width / band_width
        dot_share = np.where(touched, added / own_light, 0.0)
        share += dot_share
        touched_by_dot.append((float(dot_x), float(dot_y), float(dot_flux), profile, touched, dot_share))
    for dot in touched_by_unlisted_dot:
        is_under_dot = dot[5] >= share_limit
        if is_under_dot.any() and not _has_unexplained_bump(
            np.asarray(trace.box_flux, dtype=float), is_under_dot, unlisted_light
        ):
            share += dot[5]
            touched_by_dot.append(dot)
    is_bad = share >= share_limit
    dots: list[dict[str, float]] = []
    dots_below_limit: list[dict[str, float]] = []
    radius = 0.0
    for dot_x, dot_y, dot_flux, profile, touched, dot_share in touched_by_dot:
        responsible = is_bad & (dot_share > 0)
        along_extent = max(abs(edge) for edge in profile.along_range)
        across_extent = max(abs(edge) for edge in profile.across_range)
        radius = max(radius, along_extent, across_extent)
        record = {
            "x_px": dot_x,
            "y_px": dot_y,
            "flux": dot_flux,
            "along_extent_px": along_extent,
            "across_extent_px": across_extent,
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
