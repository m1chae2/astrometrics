"""Purpose: Tell an extended object from a star by how wide its trail is.

Description: A star's spectrum is a thin streak, as wide as the star's own
blur. A nebula or a cluster is larger than the blur, so its streak is much
wider, and its light must be read with a wider box. The catalog's object type
does not decide this: the trail we measure does.

`measure_trail_width_px` measures how wide one dot's trail is, before any
spectrum is read. `find_extended_placements` compares each dot's width with the
widths of the other dots of the same image (the blur of the stars) and
returns the dots whose trail is much wider, with the radius a reading box
needs for each.
"""

import logging
import math
from collections.abc import Sequence

import numpy as np
from scipy.ndimage import map_coordinates

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import SpectralPlacement
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import DispersionGeometry

logger = logging.getLogger(__name__)

__all__ = [
    "EXTENDED_APERTURE_SIGMAS",
    "EXTENDED_MINIMUM_REFERENCE_STARS",
    "EXTENDED_TRAIL_WIDTH_RATIO",
    "find_extended_placements",
    "measure_trail_width_px",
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
    if net[peak_index] <= 0:
        return None
    lower_edge = _half_maximum_edge(net, peak_index, -1)
    upper_edge = _half_maximum_edge(net, peak_index, 1)
    if lower_edge is None or upper_edge is None:
        return None
    return float((upper_edge - lower_edge) / _FWHM_PER_SIGMA)


def find_extended_placements(
    plane: np.ndarray, placements: Sequence[SpectralPlacement], geometry: DispersionGeometry
) -> dict[str, int]:
    """Find the dots whose trail is much wider than the other stars' trails.

    Each dot's trail width is measured. The star blur against which a dot is
    judged is the median width of all the other dots, so the dot itself, and
    any other extended object, hardly moves it. A dot is extended when its
    width is more than `EXTENDED_TRAIL_WIDTH_RATIO` times that blur, and the
    blur is known from at least `EXTENDED_MINIMUM_REFERENCE_STARS` others.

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
    radii : `dict` [`str`, `int`]
        The reading-box radius, in pixels, of each extended dot by star id:
        `EXTENDED_APERTURE_SIGMAS` times its trail width, and at least the
        configured radius. Empty when no dot is extended.
    """
    widths = {
        placement.star_id: width
        for placement in placements
        if (width := measure_trail_width_px(plane, placement.position, geometry)) is not None
    }
    ratio = float(resolve(EXTENDED_TRAIL_WIDTH_RATIO).value)
    minimum_references = int(resolve(EXTENDED_MINIMUM_REFERENCE_STARS).value)
    sigmas = float(resolve(EXTENDED_APERTURE_SIGMAS).value)
    radii: dict[str, int] = {}
    for star_id, width in widths.items():
        others = [other for other_id, other in widths.items() if other_id != star_id]
        if len(others) < minimum_references:
            continue
        blur = float(np.median(others))
        if blur > 0 and width > ratio * blur:
            radii[star_id] = max(math.ceil(sigmas * width), math.ceil(geometry.extraction_radius))
            logger.info(
                "%s is an extended object: its trail is %.1f px wide against a star blur of %.1f px.",
                star_id,
                width,
                blur,
            )
    return radii
