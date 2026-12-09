"""Tools to check if a photo is too bright (overexposed).

This counts how many pixels are completely maxed out (pure white). The
photo isn't thrown away just because a few stars are too bright, but
a warning flag is left so later steps know those specific stars can't
be measured accurately.

`resolve_saturation_threshold` finds the level at which a raw frame's pixels
count as saturated, from the camera's profile. The raw frame check and the
spectral frame check both use it, so they agree on the level.

`clip_and_linearity_levels` gives the two levels the target-clipping check
counts pixels against: the clip ceiling (less a small tolerance) and the
photometric linearity limit.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np

from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.camera_profile import CameraProfile, ProvenanceKind
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

SATURATION_ADU = TunedParameter(
    name="shared.saturation_adu",
    default=65000,
    unit="ADU",
    description="Count at which a pixel counts as saturated when no camera profile is available.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="STK-D41",
)
"""Pixels at or above this value count as saturated when no camera profile
gives a level (16-bit frames). See `resolve_saturation_threshold`."""

# A stack has no fixed saturation level: Siril rescales it, so a saturated
# star can sit anywhere below 1.0 and an unsaturated stack also tops out at
# 1.0. So the level is found from the stack's own pixels.
#
# In the Vega session's group
# stacks the saturated pixels sit at a ceiling that differs from group to
# group (about 1.0 for the 0.5-2 s groups but 0.81-0.82 for the 3 s and 5 s
# groups, because Siril's normalization rescales each stack), and the 5 s
# group's ceiling lies below 0.95, so its saturated trail was used as if it
# were a measurement. That made the combined spectrum too red (measured
# 2026-09-21, see
# documentation/evidence/stack_exposure_groups_20260920.json). So each group's
# ceiling is measured from its own pixels: the median of its brightest
# SATURATION_CEILING_SAMPLE_PIXELS pixels. Saturated pixels pile up there, so
# it is a ceiling only if at least SATURATION_PLATEAU_MINIMUM_PIXELS pixels lie
# within SATURATION_PLATEAU_TOLERANCE of it. On Vega the saturated groups had
# 571-828 such pixels and 101-576 for the 0.5-2 s groups; a real, unsaturated
# peak has only a handful. The counts 25, 50 and 3% were chosen from those
# numbers and have not been tested on other stars. Pixels above
# SATURATION_MASK_FRACTION_OF_CEILING times the ceiling are masked, because the
# plateau is ragged (0.79-0.85 in the 3 s group) and the last few percent
# below it are already clipped by some frames in the average.
SATURATION_CEILING_SAMPLE_PIXELS = TunedParameter(
    name="shared.saturation_ceiling_sample_pixels",
    default=25,
    unit="pixels",
    description="Number of brightest pixels used to find the ceiling of a frame.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D42",
)
SATURATION_PLATEAU_MINIMUM_PIXELS = TunedParameter(
    name="shared.saturation_plateau_minimum_pixels",
    default=50,
    unit="pixels",
    description="Fewest pixels sharing the ceiling value for it to count as a saturation plateau.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="STK-D42",
)
SATURATION_PLATEAU_TOLERANCE = TunedParameter(
    name="shared.saturation_plateau_tolerance",
    default=0.03,
    unit="fraction",
    description="Relative distance below the ceiling within which a pixel is on the plateau.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D42",
)
SATURATION_MASK_FRACTION_OF_CEILING = TunedParameter(
    name="shared.saturation_mask_fraction_of_ceiling",
    default=0.9,
    unit="fraction",
    description="Fraction of the ceiling above which a pixel is masked as saturated.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D42",
)

# The pile-up test alone is fooled by a stack with no bright star: the
# brightest pixels of plain sky noise also bunch together (the top 25 of a
# 10,000-pixel noise field sit within 3% of each other). A real saturation
# ceiling stands far above the sky, so it must be at least this many times the
# stack's median. The M 13 stacks have ceilings of 1.0 against medians of
# 0.004-0.005 (a ratio near 200) and the Vega group ceilings of 0.8 lie far
# above their sky. The 10 was chosen well below those and well above noise
# (a ratio near 1.5); it has not been tested on other stars.
SATURATION_CEILING_MINIMUM_OVER_MEDIAN = TunedParameter(
    name="shared.saturation_ceiling_minimum_over_median",
    default=10.0,
    unit="× median",
    description="Multiple of the frame median the ceiling must exceed to be real.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D42",
)


def compute_saturated_pixel_fraction(data: np.ndarray, saturation_threshold: float) -> float:
    """Calculate what percentage of the image is completely blown out.

    Parameters
    ----------
    data : `numpy.ndarray`
        The actual pixels of the image.
    saturation_threshold : `float`
        The brightness level that counts as 'maxed out'. This changes
        depending on which camera took the picture.

    Returns
    -------
    saturated_fraction : `float`
        The percentage of pixels that are too bright (from 0.0 to 1.0).
    """
    if data.size == 0:
        return 0.0
    return float(np.count_nonzero(data >= saturation_threshold) / data.size)


# The share of saturated pixels (0.1%) above which a frame or stack is flagged.
# A guess so far: it has not been checked against real stacks.
DEFAULT_SATURATION_FLAG_THRESHOLD = TunedParameter(
    name="shared.default_saturation_flag_threshold",
    default=0.001,
    unit="fraction",
    description="Share of saturated pixels above which a frame is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D04",
)


def is_saturation_significant(saturated_fraction: float, flag_threshold: float | None = None) -> bool:
    """Decide if there are enough overexposed pixels to warn the user about it.

    Parameters
    ----------
    saturated_fraction : `float`
        The percentage of maxed-out pixels found.
    flag_threshold : `float`, optional
        How much overexposure is 'too much'. Defaults to
        `DEFAULT_SATURATION_FLAG_THRESHOLD` (0.1%). (Note: this
        is just a guess right now and might need to be adjusted later).

    Returns
    -------
    is_significant : `bool`
        True if the image is too bright, False if it's fine.
    """
    if flag_threshold is None:
        flag_threshold = resolve(DEFAULT_SATURATION_FLAG_THRESHOLD).value
    return saturated_fraction >= flag_threshold


# The FITS bit depth Siril gives a floating-point stack (32-bit float). Raw
# camera frames are integers (positive BITPIX).
FLOAT_STACK_BITPIX = -32


def is_normalised_stack_scale(header: Any) -> bool:
    """Tell a Siril stack (fractions of full scale) from a raw frame in ADU.

    The header says which it is. The brightest pixel does not: registration
    and stacking can push a bright star above 1.0 (Navi's stack tops out at
    1.22, Alcor's at 3.5), so a test on the pixel values misreads some stacks.

    Parameters
    ----------
    header : `astropy.io.fits.Header` or `dict` or `None`
        The header of the image, or `None` when the image has none.

    Returns
    -------
    is_normalised : `bool`
        True if the image is stored as floating point (``BITPIX`` of -32),
        which is how Siril writes a stack. A raw camera frame is stored as
        integers.
    """
    if header is None:
        return False
    try:
        return int(header.get("BITPIX", 0) or 0) == FLOAT_STACK_BITPIX
    except TypeError, ValueError:
        return False


def find_saturation_plateau_ceiling(image: np.ndarray) -> float | None:
    """Find the value at which a stack's saturated pixels pile up, if they do.

    Parameters
    ----------
    image : `numpy.ndarray`
        A stacked image.

    Returns
    -------
    ceiling : `float` or `None`
        The median of the brightest SATURATION_CEILING_SAMPLE_PIXELS pixels
        when at least SATURATION_PLATEAU_MINIMUM_PIXELS pixels lie within
        SATURATION_PLATEAU_TOLERANCE of it and it is at least
        SATURATION_CEILING_MINIMUM_OVER_MEDIAN times the stack's median;
        `None` when there is no such pile (the stack is not saturated).
    """
    flat = np.asarray(image, dtype=np.float64).ravel()
    flat = flat[np.isfinite(flat)]
    if flat.size < resolve(SATURATION_PLATEAU_MINIMUM_PIXELS).value:
        return None
    sample_pixels = resolve(SATURATION_CEILING_SAMPLE_PIXELS).value
    brightest = np.partition(flat, -sample_pixels)[-sample_pixels:]
    ceiling = float(np.median(brightest))
    if ceiling <= 0 or ceiling < resolve(SATURATION_CEILING_MINIMUM_OVER_MEDIAN).value * float(
        np.median(flat)
    ):
        return None
    pixels_near_ceiling = int(
        np.count_nonzero(flat >= ceiling * (1.0 - resolve(SATURATION_PLATEAU_TOLERANCE).value))
    )
    if pixels_near_ceiling < resolve(SATURATION_PLATEAU_MINIMUM_PIXELS).value:
        return None
    return ceiling


def compute_stack_saturated_pixel_fraction(
    data: np.ndarray, region: np.ndarray | None = None, ceiling: float | None = None
) -> float:
    """Calculate the fraction of a stack's pixels that are saturated.

    The ceiling is found from the whole stack, then pixels at or above
    SATURATION_MASK_FRACTION_OF_CEILING times it are counted, the same
    level the exposure-group stacking masks.

    Parameters
    ----------
    data : `numpy.ndarray`
        The whole stacked image, used to find the ceiling.
    region : `numpy.ndarray`, optional
        A cut-out of `data` to count in. Defaults to all of `data`.
    ceiling : `float`, optional
        The stack's plateau ceiling, when the caller already found it with
        `find_saturation_plateau_ceiling`. A caller that counts many cut-outs
        of one stack passes it so the whole stack is searched once, not for
        every cut-out. Left out, the ceiling is searched for here. A caller
        whose search found no plateau does not call this function: the
        answer is 0.0.

    Returns
    -------
    saturated_fraction : `float`
        The fraction of pixels (0.0 to 1.0) at the saturation plateau, or
        0.0 if the stack has no plateau.
    """
    if ceiling is None:
        ceiling = find_saturation_plateau_ceiling(data)
    if ceiling is None:
        return 0.0
    counted = data if region is None else region
    return compute_saturated_pixel_fraction(
        np.asarray(counted, dtype=float), ceiling * resolve(SATURATION_MASK_FRACTION_OF_CEILING).value
    )


def resolve_saturation_threshold(camera_name: str | None) -> tuple[float, str]:
    """Find the level at which this camera's pixels count as saturated.

    The level is the camera profile's `pixel_saturation_level_adu`: its
    saturation threshold, capped at the clip ceiling. A profile can list a
    threshold above the value a clipped pixel actually reaches (its
    clip ceiling), which would make saturation impossible to detect. In that
    case the clip ceiling is used instead, and the source text says so. The
    default `SATURATION_ADU` is used only when no profile can be read.

    Parameters
    ----------
    camera_name : `str` or `None`
        The camera that took the frame.

    Returns
    -------
    threshold_adu : `float`
        Pixels at or above this value count as saturated.
    source : `str`
        A sentence saying where the level came from.
    """
    from astrometricslib._internal.drivers.camera_profile_store import resolve_camera_profile

    try:
        profile = resolve_camera_profile(camera_name)
    except AstrometricsError as error:
        return float(
            resolve(SATURATION_ADU).value
        ), f"default {resolve(SATURATION_ADU).value:g} ADU (no camera profile could be read: {error})"
    threshold = float(profile.pixel_saturation_level_adu.value)
    if profile.is_generic_fallback:
        return (
            threshold,
            f"generic fallback camera profile, {threshold:g} ADU (camera {camera_name!r} is not listed)",
        )
    if not profile.saturation_threshold_can_be_reached:
        return threshold, (
            f"{profile.camera_name} profile clip ceiling, {threshold:g} ADU "
            "(its saturation threshold is above the ceiling and no pixel can reach it)"
        )
    return threshold, f"{profile.camera_name} profile saturation threshold, {threshold:g} ADU"


# A pixel is at the clip ceiling when it is within this fraction of it. Frames
# that saturate pile up at exactly one value, so a small tolerance only allows
# for the last count or two.
CLIP_CEILING_TOLERANCE_FRACTION = TunedParameter(
    name="shared.clip_ceiling_tolerance_fraction",
    default=0.02,
    unit="fraction",
    description="Relative distance below the ceiling at which a pixel counts as clipped.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D42",
)

# A star counts as saturated when at least this many connected pixels sit at
# the frame's ceiling. Single pixels at the ceiling are common and are not
# stars: a Nikon D5300 frame had 188 to 481 isolated ones, hot pixels. The
# saturated stars in the same frames had cores of 9 to over 1700 pixels
# (ASI533 frames of Vega, NGC 2403 and Arcturus; D5300 frames of NGC 2244 and
# M 42). Four pixels (2 x 2) is the smallest blob that is not one hot pixel.
SATURATED_BLOB_MINIMUM_PIXELS = TunedParameter(
    name="shared.saturated_blob_minimum_pixels",
    default=4,
    unit="pixels",
    description="Fewest connected pixels that make a saturated blob.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="WAY-D48",
)

# A frame is described as saturated when a star clips in at least this share of
# the frames sampled from an exposure group. One clipped frame in three can be
# a cosmic ray or a satellite trail; it is not a property of the exposure.
SATURATED_FRAME_FRACTION = TunedParameter(
    name="shared.saturated_frame_fraction",
    default=0.5,
    unit="fraction",
    description="Share of saturated stars above which the whole frame is called saturated.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="WAY-D48",
)


@dataclass(frozen=True)
class ClipAndLinearityLevels:
    """The two pixel levels a camera profile gives for the target check.

    Attributes
    ----------
    clip_level_adu : `float`
        A pixel at or above this value counts as clipped: the profile's clip
        ceiling less `CLIP_CEILING_TOLERANCE_FRACTION` of it.
    linearity_level_adu : `float` or `None`
        A pixel at or above this value is outside the sensor's linear range
        (the profile's photometric linearity limit), or `None` when the
        profile has none.
    notes : `tuple` of `str`
        A sentence for each number that is not a measured one, or for a
        profile that is the generic fallback. The rows built from these levels
        are assumed, not measured, when this is not empty.
    """

    clip_level_adu: float
    linearity_level_adu: float | None
    notes: tuple[str, ...]

    @property
    def is_assumed(self) -> bool:
        """`bool`: Whether any level rests on a non-measured number."""
        return bool(self.notes)


def clip_and_linearity_levels(profile: CameraProfile) -> ClipAndLinearityLevels:
    """Read the clip level and the linearity limit from a camera profile.

    Parameters
    ----------
    profile : `CameraProfile`
        The camera's profile.

    Returns
    -------
    levels : `ClipAndLinearityLevels`
        The clip level (the ceiling less the tolerance), the linearity limit
        and a note for every level that is a datasheet value or an assumption.
        The generic fallback profile (used for a camera that is not listed)
        adds a note, so rows built from it are assumed.
    """
    notes: list[str] = []
    if profile.is_generic_fallback:
        notes.append("the camera is not listed, so the generic fallback camera profile's levels are used")
    ceiling = profile.clip_ceiling_adu
    if ceiling.provenance.kind != ProvenanceKind.MEASURED:
        notes.append(f"the camera profile's clip ceiling is {ceiling.provenance.kind.value}, not measured")
    limit = profile.photometric_linearity_limit_adu
    linearity_level = None
    if limit is not None:
        linearity_level = float(limit.value)
        if limit.provenance.kind != ProvenanceKind.MEASURED:
            notes.append(
                f"the camera profile's linearity limit is {limit.provenance.kind.value}, not measured"
            )
    return ClipAndLinearityLevels(
        clip_level_adu=float(ceiling.value) * (1.0 - resolve(CLIP_CEILING_TOLERANCE_FRACTION).value),
        linearity_level_adu=linearity_level,
        notes=tuple(notes),
    )
