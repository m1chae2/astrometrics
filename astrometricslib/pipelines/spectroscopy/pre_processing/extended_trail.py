"""Purpose: Tell an extended object from a star by how wide its trail is.

Description: A star's spectrum is a thin streak, as wide as the star's own
blur. A nebula or a cluster is larger than the blur, so its streak is much
wider, and its light must be read with a wider box. The catalog's object type
does not decide this: the trail we measure does.

`measure_trail_width_px` measures how wide one dot's trail is, before any
spectrum is read. It looks only a few star widths to each side, which is right
for a star but never reaches the edge of a nebula tens of pixels across.
`measure_wide_trail_width_px` looks much farther out, and keeps the light of
neighbor trails and field stars from fooling it. `find_extended_placements`
compares each dot's width with the widths of the other dots of the same image
(the blur of the stars) and returns the dots whose trail is much wider, with
the radius a reading box needs for each.
"""

import logging
import math
from collections.abc import Collection, Sequence

import numpy as np
from astropy.stats import sigma_clip
from scipy.ndimage import map_coordinates, median_filter

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    TARGET_SOURCE,
    SpectralPlacement,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import DispersionGeometry

logger = logging.getLogger(__name__)

__all__ = [
    "EXTENDED_APERTURE_SIGMAS",
    "EXTENDED_EDGE_MARGIN",
    "EXTENDED_MINIMUM_REFERENCE_STARS",
    "EXTENDED_SEARCH_HALF_WIDTH_PX",
    "EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO",
    "EXTENDED_TRAIL_WIDTH_RATIO",
    "EXTENDED_WIDE_MINIMUM_SIGNIFICANCE",
    "find_extended_placements",
    "measure_trail_width_px",
    "measure_wide_trail_width_px",
]

# How much wider than the other stars' blur a trail must be to mark an
# extended object. A star's measured trail width scatters by about 20% from
# star to star (focus and seeing change across the field), so a trail wider
# than 2.5 times the typical one is far outside that scatter and is not a
# star. A nebula such as the Ring Nebula is several times wider. A design
# estimate, not yet measured on real spectral stacks.
EXTENDED_TRAIL_WIDTH_RATIO = TunedParameter(
    name="spectroscopy.extended_trail_width_ratio",
    default=2.5,
    unit="× star blur",
    description="How much wider than the other stars' trails a trail must be to mark an extended object.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.DESIGN_ESTIMATE,
    allowed_range=(1.5, 8.0),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# How much wider than the other stars' blur the wide measurement of a target
# must be to mark it extended when its star-sized measurement is star-like (no
# wider than `EXTENDED_TRAIL_WIDTH_RATIO` blurs). A very bright star, Vega
# above all, has a saturated zero order and glare that spread far out, so the
# wide window sees a broad profile around a perfectly stellar core. Measured on
# the copy library on 2026-12-18 (wide width over the other dots' median blur,
# star-sized width over the same blur): Vega's 490-frame spectral stack 3.0
# (star-sized 0.9) and its 177-frame stack 2.9 (1.4); M 57 6.7 and M 27 16.3
# (no star-sized width: no peak on the dot's own line); M 13's cluster 13.
# 4.5 is the geometric mean of Vega's 3.0 and M 57's 6.7. A target whose
# star-sized width is also wide is judged by `EXTENDED_TRAIL_WIDTH_RATIO`
# alone, as before, and so is one with no star-sized width.
# PROVISIONAL: set between two groups with one nebula on the near side, to be
# revisited when more bright stars and nebulae are read.
EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO = TunedParameter(
    name="spectroscopy.extended_star_like_wide_trail_ratio",
    default=4.5,
    unit="× star blur",
    description="How wide a target with a star-like core must measure, against other stars, to be extended.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.PARTLY_MEASURED,  # provisional: set between Vega (3.0) and M 57 (6.7)
    measured_on=("Vega", "M 57", "M 27"),
    allowed_range=(2.5, 10.0),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# The fewest other dots whose trail widths must be measured before the star
# blur is trusted. The blur is their median, and a median of fewer than three
# values is one value or a mean of two.
EXTENDED_MINIMUM_REFERENCE_STARS = TunedParameter(
    name="spectroscopy.extended_minimum_reference_stars",
    default=3,
    unit="count",
    description="The fewest other trails that must be measured to know the star blur.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.DESIGN_ESTIMATE,
    allowed_range=(2, 10),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# How many trail widths (sigma) from the center the reading box of an
# extended object reaches. 3 sigma holds 99.7% of the light of a Gaussian
# profile. A design estimate.
EXTENDED_APERTURE_SIGMAS = TunedParameter(
    name="spectroscopy.extended_aperture_sigmas",
    default=3.0,
    unit="× trail sigma",
    description="The radius of an extended object's reading box, in trail widths.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.DESIGN_ESTIMATE,
    allowed_range=(2.0, 5.0),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# How far past the half-maximum edge of an extended object, found by the wide
# measurement, the reading box reaches, as a multiple of the object's
# half-maximum half-width. The emission-line test models every line as a box
# as wide as the reading box, so the box should match the object's image and
# not take in its faint wings, but its edge is not sharp: on the M 27 spectral
# stack the excess over the sky falls to half its peak at 44 px from the trail
# and to a fifth of it at 60 px (1.4 times as far). Swept on the copy
# library on 2026-12-17 (the strength of the strongest emission blend, in
# times its noise, for margins 1.1, 1.3 and 1.5): M 57 (box 29, 33 and 39 px)
# 9.9, 15.8 and 9.7; M 27 (box 97, 113 and 131 px) 2.0, 0.6 and 2.5, which is
# noise at every margin. 1.3 is the best for M 57, the one nebula the line
# test was set on.
# PROVISIONAL: chosen from this 3-point sweep on M 57 alone, to be revisited
# when more nebulae are read.
EXTENDED_EDGE_MARGIN = TunedParameter(
    name="spectroscopy.extended_edge_margin",
    default=1.3,
    unit="× half-maximum half-width",
    description="How far past the half-maximum edge of a wide extended object its reading box reaches.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.PARTLY_MEASURED,  # provisional: a 3-point sweep, set on M 57 alone
    measured_on=("M 57", "M 27"),
    allowed_range=(1.0, 2.5),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# How far to each side of a trail's line the wide measurement looks for the
# edge of an extended object. It must be more than half the object's width,
# and wider than the field it can reach without taking in other trails, which
# it then handles by the mirror rule in `measure_wide_trail_width_px`.
# Measured on the M 27 spectral stack (ZWO ASI 533MM Pro, 405 mm): the nebula
# is 100 px across (half-maximum width 105 px), so its edge lies near 55 px,
# and 120 px leaves 65 px of plain sky to read the background from. A nebula
# wider than this window is not measured and is read as a star would be.
EXTENDED_SEARCH_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.extended_search_half_width_px",
    default=120,
    unit="px",
    description="How far to each side of a trail the search for an extended object's edge reaches.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 27",),
    allowed_range=(40, 300),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# How many times its noise the wide profile's excess over the background must
# be before a wide trail counts. The nebula's light is only 2-4% of the sky
# on M 27 (0.0010-0.0014 against 0.0323 in stack units) and the profile noise
# beside it is 0.0001-0.0002, so a clear nebula stands 6 to 10 times above
# the noise. Five keeps out a chance bump of the sky.
EXTENDED_WIDE_MINIMUM_SIGNIFICANCE = TunedParameter(
    name="spectroscopy.extended_wide_minimum_significance",
    default=5.0,
    unit="× noise",
    description="How far above its noise the wide trail profile must stand to mark an extended object.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="SPE-D62",
    status=EvidenceStatus.DESIGN_ESTIMATE,
    allowed_range=(3.0, 10.0),
    minimum_sample=5,  # a sample is a spectral stack with a nebula or cluster target
)

# The spacing, in pixels, of the profiles taken along the trail. The trail is
# hundreds of pixels long and its width changes slowly, so one profile every
# 5 pixels holds the width and keeps the cost small.
_STEP_ALONG_TRAIL_PX = 5

# The profile reaches this many reading-box radii to each side of the trail's
# line, so a trail several times wider than a star still lies inside it with
# sky left on both sides to read the background from.
_PROFILE_HALF_WIDTH_RADII = 5

# The fewest profiles that must lie on the image for a width to be measured.
_MINIMUM_PROFILES = 5

# The outer fraction of the profile, on each side, that gives the background.
_BACKGROUND_FRACTION = 0.15

# Sigma clipping of the profiles at one offset across the trail: a value more
# than this many standard deviations from the middle is a neighbor trail or a
# field star crossing that part of the trail, and is left out. 3 keeps 99.7%
# of plain noise.
_CLIP_SIGMA = 3.0

# How far from the trail's line, in pixels, the peak of the narrow profile may
# lie and still be the dot's own trail. The zero order is centered to about a
# pixel and a trail bends by a few pixels along its length, so 5 px holds a
# star's own trail, which is only about 2 px wide in sigma.
_CENTER_SEARCH_PX = 5

# The wide profile is median filtered over this many pixels before its edge is
# found. A median ignores anything narrower than half the window, so the
# nebula's own central star (a trail about 6 px wide at half maximum) does
# not set the peak the half-maximum edge is measured against, and
# single-pixel noise does not move the crossing. A nebula wide enough to
# be told from a star (more than `EXTENDED_TRAIL_WIDTH_RATIO` star blurs,
# about 13 px at half maximum) is not much changed by it.
_SMOOTHING_PX = 15

# The noise of a median of n independent Gaussian values is this many times
# larger than the noise of their mean, sqrt(pi / 2).
_MEDIAN_NOISE_FACTOR = math.sqrt(math.pi / 2.0)

# The outer part of the wide profile, as a fraction of its half width, that
# gives the background and the noise.
_WIDE_BACKGROUND_FRACTION = 0.25

# One Gaussian standard deviation per full width at half maximum.
_FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))


def _half_maximum_edge(profile: np.ndarray, peak_index: int, direction: int) -> float | None:
    """Find where a profile falls to half its peak, on one side.

    Parameters
    ----------
    profile : `numpy.ndarray`
        The background-subtracted profile.
    peak_index : `int`
        The index of the peak.
    direction : `int`
        ``1`` to walk toward larger indexes, ``-1`` toward smaller ones.

    Returns
    -------
    edge : `float` or `None`
        The index where the profile crosses half the peak, interpolated, or
        `None` when it never falls that far before the profile ends.
    """
    half = profile[peak_index] / 2.0
    index = peak_index
    while 0 <= index + direction < profile.size:
        following = index + direction
        if profile[following] <= half:
            fraction = (profile[index] - half) / (profile[index] - profile[following])
            return index + direction * fraction
        index = following
    return None


def _has_close_neighbor_trail(
    placement: SpectralPlacement, placements: Sequence[SpectralPlacement], geometry: DispersionGeometry
) -> bool:
    """Tell whether another dot's trail lies inside this dot's narrow profile.

    Trails run side by side along the dispersion direction. Another dot whose
    trail overlaps this one along that direction and lies within the narrow
    profile's reach across it adds its light to this dot's profile, so a
    star close beside another looks wider than it is.

    Parameters
    ----------
    placement : `SpectralPlacement`
        The dot being judged.
    placements : `~collections.abc.Sequence` [`SpectralPlacement`]
        All the run's dots.
    geometry : `DispersionGeometry`
        The streak direction, start and length.

    Returns
    -------
    has_neighbor : `bool`
        `True` when another dot's trail is that close.
    """
    along = np.asarray(geometry.dispersion_vector, dtype=float)
    across = np.array([-along[1], along[0]])
    reach = _PROFILE_HALF_WIDTH_RADII * geometry.extraction_radius
    for other in placements:
        if other.star_id == placement.star_id:
            continue
        offset = np.subtract(other.position, placement.position)
        if abs(float(offset @ along)) < geometry.expected_length_px and abs(float(offset @ across)) < reach:
            return True
    return False


def measure_trail_width_px(
    plane: np.ndarray, position: tuple[float, float], geometry: DispersionGeometry
) -> float | None:
    """Measure how wide the trail of a dot is, before any spectrum is read.

    Profiles across the expected trail are taken every few pixels along it,
    added together, and the background is taken from their outer parts. The
    width is the full width at half maximum of the summed profile, as a
    Gaussian standard deviation.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    position : `tuple` [`float`, `float`]
        The dot's zero order, ``(x, y)``.
    geometry : `DispersionGeometry`
        The streak direction, start and length.

    Returns
    -------
    sigma_px : `float` or `None`
        The trail's width as a standard deviation in pixels, or `None` when
        too little of the trail lies on the image or the profile has no clear
        peak.
    """
    vector = geometry.dispersion_vector
    across = np.array([-vector[1], vector[0]], dtype=float)
    half_width = math.ceil(_PROFILE_HALF_WIDTH_RADII * geometry.extraction_radius)
    offsets = np.arange(-half_width, half_width + 1, dtype=float)
    height, width = plane.shape
    start = np.array([
        position[0] + geometry.dispersion_offset_px[0] + geometry.zero_order_offset_px * vector[0],
        position[1] + geometry.dispersion_offset_px[1] + geometry.zero_order_offset_px * vector[1],
    ])
    summed = np.zeros(offsets.size)
    profile_count = 0
    for step in range(0, int(geometry.expected_length_px), _STEP_ALONG_TRAIL_PX):
        center = start + step * np.asarray(vector, dtype=float)
        xs = center[0] + offsets * across[0]
        ys = center[1] + offsets * across[1]
        if xs.min() < 0 or ys.min() < 0 or xs.max() > width - 1 or ys.max() > height - 1:
            continue
        summed += map_coordinates(plane, [ys, xs], order=1)
        profile_count += 1
    if profile_count < _MINIMUM_PROFILES:
        return None
    edge_count = max(2, int(_BACKGROUND_FRACTION * offsets.size))
    background = float(np.median(np.concatenate([summed[:edge_count], summed[-edge_count:]])))
    net = summed - background
    peak_index = int(np.argmax(net))
    # The trail lies on the dot's own line. A peak farther from it than the
    # zero order's centering error is another star's trail beside this one
    # (a faint star next to a bright trail), not this star, so there is no
    # width to measure.
    if net[peak_index] <= 0 or abs(peak_index - half_width) > _CENTER_SEARCH_PX:
        return None
    lower_edge = _half_maximum_edge(net, peak_index, -1)
    upper_edge = _half_maximum_edge(net, peak_index, 1)
    if lower_edge is None or upper_edge is None:
        return None
    return float((upper_edge - lower_edge) / _FWHM_PER_SIGMA)


def measure_wide_trail_width_px(
    plane: np.ndarray, position: tuple[float, float], geometry: DispersionGeometry
) -> tuple[float, float] | None:
    """Measure the width of a wide trail, such as a nebula's.

    This reads the trail's profile out to `EXTENDED_SEARCH_HALF_WIDTH_PX` on
    each side, where `measure_trail_width_px` stops a few star widths out.
    Other stars' trails and zero orders cross that wide strip, so three
    things keep them out:

    1. At each distance from the trail's line, the profiles taken along the
       trail are sigma clipped (`astropy.stats.sigma_clip`) before their
       mean is taken, so a trail or star that crosses only part of the
       length does not count.
    2. The object is centered on the trail's line and so is the same on both
       sides, while another star's light only adds. At each distance the
       lower of the two sides is kept, so a bright neighbor on one side
       cannot make the object look wider.
    3. The background and noise come from the outer part of that profile.

    The width is the full width at half maximum of what is left, as a
    Gaussian standard deviation, like `measure_trail_width_px`.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    position : `tuple` [`float`, `float`]
        The dot's zero order, ``(x, y)``.
    geometry : `DispersionGeometry`
        The streak direction, start and length.

    Returns
    -------
    result : `tuple` [`float`, `float`] or `None`
        The trail's width as a standard deviation in pixels and how many
        times its noise the profile stands above the background. `None` when
        too little of the trail lies on the image, no clear peak stands out,
        or the profile never falls to half its peak inside the search.
    """
    vector = np.asarray(geometry.dispersion_vector, dtype=float)
    across = np.array([-vector[1], vector[0]], dtype=float)
    half_width = int(resolve(EXTENDED_SEARCH_HALF_WIDTH_PX).value)
    offsets = np.arange(-half_width, half_width + 1, dtype=float)
    height, width = plane.shape
    start = np.array([
        position[0] + geometry.dispersion_offset_px[0] + geometry.zero_order_offset_px * vector[0],
        position[1] + geometry.dispersion_offset_px[1] + geometry.zero_order_offset_px * vector[1],
    ])
    profiles = []
    for step in range(0, int(geometry.expected_length_px), _STEP_ALONG_TRAIL_PX):
        center = start + step * vector
        xs = center[0] + offsets * across[0]
        ys = center[1] + offsets * across[1]
        if xs.min() < 0 or ys.min() < 0 or xs.max() > width - 1 or ys.max() > height - 1:
            continue
        profiles.append(map_coordinates(plane, [ys, xs], order=1))
    if len(profiles) < _MINIMUM_PROFILES:
        return None
    clipped = sigma_clip(np.asarray(profiles), sigma=_CLIP_SIGMA, maxiters=3, axis=0)
    mean_profile = np.ma.mean(clipped, axis=0).filled(np.nan)
    if not np.isfinite(mean_profile).all():
        return None
    # The two sides, from the line outward; the lower one at each distance.
    lower_side = np.minimum(mean_profile[half_width:], mean_profile[half_width::-1])
    smooth = median_filter(lower_side, size=_SMOOTHING_PX, mode="mirror")
    outer = slice(int((1.0 - _WIDE_BACKGROUND_FRACTION) * half_width), None)
    background = float(np.median(smooth[outer]))
    net = smooth - background
    # The noise is the scatter of the unfiltered profile in the outer part,
    # reduced by the median over independent pixels.
    noise = _MEDIAN_NOISE_FACTOR * float(np.std(lower_side[outer])) / math.sqrt(_SMOOTHING_PX)
    peak_index = int(np.argmax(net))
    if noise <= 0 or net[peak_index] <= 0:
        return None
    significance = float(net[peak_index] / noise)
    if significance < float(resolve(EXTENDED_WIDE_MINIMUM_SIGNIFICANCE).value):
        return None
    edge = _half_maximum_edge(net, peak_index, 1)
    if edge is None:
        return None
    return float(2.0 * edge / _FWHM_PER_SIGMA), significance


def median_trail_width_px(
    plane: np.ndarray, placements: Sequence[SpectralPlacement], geometry: DispersionGeometry
) -> float | None:
    """Give the typical trail width of the dots, before any spectrum is read.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    placements : `~collections.abc.Sequence` [`SpectralPlacement`]
        The run's dots.
    geometry : `DispersionGeometry`
        The streak direction, start and length.

    Returns
    -------
    sigma_px : `float` or `None`
        The median of the dots' trail widths (`measure_trail_width_px`), as a
        standard deviation in pixels, or `None` when none could be measured.
    """
    widths = [
        width
        for placement in placements
        if (width := measure_trail_width_px(plane, placement.position, geometry)) is not None
    ]
    return float(np.median(widths)) if widths else None


def find_extended_placements(
    plane: np.ndarray,
    placements: Sequence[SpectralPlacement],
    geometry: DispersionGeometry,
    target_star_ids: Collection[str] = (),
) -> dict[str, int]:
    """Find the dots whose trail is much wider than the other stars' trails.

    Each dot's trail width is measured. The star blur against which a dot is
    judged is the median width of all the other dots, so the dot itself, and
    any other extended object, hardly moves it. A dot is extended when its
    width is more than `EXTENDED_TRAIL_WIDTH_RATIO` times that blur, and the
    blur is known from at least `EXTENDED_MINIMUM_REFERENCE_STARS` others.
    A dot whose brightest trail lies off its own line is a faint star beside
    a bright trail, and gets no width. A dot that is not the target and has
    another dot's trail within the reach of its profile is never marked: the
    neighbor's light widens it, and `pipeline._capped_extraction_radius_px`
    handles close pairs.

    The star-sized window of `measure_trail_width_px` cannot see the edge of
    a nebula tens of pixels across, and the nebula's own central star, or a
    neighbor's trail, can give it a star-like width. So the stack's target
    (and only the target: a nebula or cluster is what a spectral stack is
    pointed at) is also read by `measure_wide_trail_width_px`, whose width
    then decides, unless its star-sized width is star-like: then it must be
    `EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO` times the blur, because the glare of
    a very bright star (Vega) also reads wide. On a field of stars, the wide
    window of a faint star picks up the wings of neighbors, so it is not used
    on them.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    placements : `~collections.abc.Sequence` [`SpectralPlacement`]
        The run's dots.
    geometry : `DispersionGeometry`
        The streak direction, start and length.
    target_star_ids : `~collections.abc.Collection` [`str`], optional
        The ids of the stack's target dots, which get the wide measurement
        (a dot placed at the target's catalog position does too).

    Returns
    -------
    radii : `dict` [`str`, `int`]
        The reading-box radius, in pixels, of each extended dot by star id:
        `EXTENDED_APERTURE_SIGMAS` times its trail width (for the target, read
        by the wide window: `EXTENDED_EDGE_MARGIN` times its half-maximum
        half-width), and at least the configured radius. Empty when no dot is
        extended.
    """
    widths = {
        placement.star_id: width
        for placement in placements
        if (width := measure_trail_width_px(plane, placement.position, geometry)) is not None
    }
    ratio = float(resolve(EXTENDED_TRAIL_WIDTH_RATIO).value)
    minimum_references = int(resolve(EXTENDED_MINIMUM_REFERENCE_STARS).value)
    sigmas = float(resolve(EXTENDED_APERTURE_SIGMAS).value)
    edge_margin = float(resolve(EXTENDED_EDGE_MARGIN).value)
    star_like_ratio = float(resolve(EXTENDED_STAR_LIKE_WIDE_TRAIL_RATIO).value)
    radii: dict[str, int] = {}
    for placement in placements:
        star_id = placement.star_id
        others = [other for other_id, other in widths.items() if other_id != star_id]
        if len(others) < minimum_references:
            continue
        blur = float(np.median(others))
        if blur <= 0:
            continue
        width = widths.get(star_id)
        box_radius = math.ceil(sigmas * width) if width is not None else 0
        is_target = star_id in target_star_ids or placement.position_source == TARGET_SOURCE
        if not is_target and _has_close_neighbor_trail(placement, placements, geometry):
            continue
        limit = ratio * blur
        if is_target:
            wide = measure_wide_trail_width_px(plane, placement.position, geometry)
            if wide is not None:
                # A target with a star-like core, however wide its glare
                # measures, must be a good deal wider than that to count: a
                # very bright star is not a nebula.
                if width is not None and width <= limit:
                    limit = max(limit, star_like_ratio * blur)
                width = wide[0]
                box_radius = math.ceil(edge_margin * 0.5 * _FWHM_PER_SIGMA * width)
        if width is not None and width > limit:
            radii[star_id] = max(box_radius, math.ceil(geometry.extraction_radius))
            logger.info(
                "%s is an extended object: its trail is %.1f px wide against a star blur of %.1f px.",
                star_id,
                width,
                blur,
            )
    return radii
