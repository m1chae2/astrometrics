"""Purpose: Say which catalog galaxies, nebulae and groups a stack shows.

Description: The OpenNGC files on the disk and SIMBAD list the galaxies and
nebulae inside a stack's pixels (`pipelines/shared/field_object_catalog.py`;
each object records its ``source``). An outline in the catalog is
not a sighting: most listed objects are too faint for the stack. This module
runs the "seen" test on each one and keeps the ones that pass, so the viewers
draw an object only when the stack shows it.

1. **The outline in pixels.** The catalog's ellipse (major and minor axis, and
   the position angle east of north) goes through the plate solution
   (`catalog_ellipse_in_pixels`), so a mirrored picture and the sky's
   rotation are right. When the catalog gives no minor axis or no angle, the
   outline is a circle of the major axis and the result says so.
2. **Extended detections.** The star finder's point-source test drops every
   detection that is wider than a star (the saved ``<stack>_detections.json``
   lists them). A kept detection that matches no catalog star is also an
   extended source in disguise (a galaxy's core, a knot). Together they are
   the extended detections.
3. **The brightness test** runs on every object (`brightness_test`): the
   mean of the pixels inside the outline against the median of a ring around
   it, with the catalog-matched stars masked (except those on the object's
   own core, see `CORE_UNMASKED_SCALE`), in units of the scatter of the same
   measurement made on empty apertures of the same shape placed on the sky.
   Each empty aperture has its own sky ring (same scales, same star mask, same
   usable-ring rule) and its excess is its mean minus its ring's median, so
   the sky's slow gradient across the frame cancels in both the object and
   the noise. An object whose ring does not fit in the frame is "not
   measurable" by it.
4. **The count test** also runs on every object (`count_test`): the expected
   number of extended detections is the local density, measured in an
   elliptical ring around the object, times the outline's area, and the
   Poisson chance of the count or more must be under
   `FIELD_OBJECT_CHANCE_PROBABILITY`. One detection in a large outline is
   chance, so the count test counts only for a small object (major axis
   under `SMALL_OBJECT_MAJOR_AXIS_ARCMIN`).
5. **Seen** means the brightness test passed, or the object is small and the
   count test passed, or the object's outline contains the frame's center and
   is larger than the frame (``method`` is ``"fills the frame"``: no sky
   ring fits, and the frame is the object). Both tests' results are kept,
   and ``method`` says which test (or ``"both"``) made the object seen.
6. **A group** of galaxies is seen when any of its members is seen.

SIMBAD being unreachable is a status, not an error. When OpenNGC answered,
`find_field_objects` still tests its objects and records in the result's flags
that SIMBAD was not reached (``simbad_reached``); a group is then not seen,
because only SIMBAD gives its members (status ``members_unreachable``). When
neither catalog answered it returns no objects and says why. Spectral
stacks are skipped, and a
field where the point-source test dropped an unusually large share of the
detections is flagged in the result (the count test is less reliable there).

Pixel positions are 1-based like `FieldStar` (the center of the first pixel is
1, 1). The ellipse axes are full lengths in pixels, and the angle is in the
pixel frame, in degrees from +x toward +y.
"""

import logging
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.stats import mad_std
from astropy.wcs import WCS
from photutils.aperture import ApertureStats, EllipticalAnnulus, EllipticalAperture, SkyEllipticalAperture
from scipy.stats import poisson

from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib.foundation.offline import network_is_offline
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.processing.simbad_matching import naming_circle
from astrometricslib.pipelines.shared.field_object_catalog import (
    GROUP_TYPES,
    MESSAGE_GROUP_MEMBERS_UNREACHABLE,
    SOURCE_SIMBAD,
    FieldObjectCandidate,
    GroupMembers,
    clean_field_objects,
    find_field_candidates,
    footprint_circle,
    query_group_members,
)
from astrometricslib.pipelines.shared.simbad_object_types import without_name_prefix

__all__ = [
    "BrightnessTestResult",
    "CountTestResult",
    "FieldObjectResult",
    "FieldObjectSearch",
    "PixelEllipse",
    "brightness_test",
    "catalog_ellipse_in_pixels",
    "count_test",
    "find_field_objects",
    "points_inside_ellipse",
]

logger = logging.getLogger(__name__)

# What the search did. "measured": the catalog answered and every object was
# tested. "skipped_spectrum": a spectral stack, no search made. "offline" and
# "unreachable": neither OpenNGC nor SIMBAD could be asked or answered (a
# status, not an error). "members_unreachable": the objects were tested but
# SIMBAD did not give the members of the groups.
STATUS_MEASURED = "measured"
STATUS_SKIPPED_SPECTRUM = "skipped_spectrum"
STATUS_OFFLINE = "offline"
STATUS_UNREACHABLE = "unreachable"
STATUS_MEMBERS_UNREACHABLE = "members_unreachable"

# The statuses that mean the search finished, so the result may be kept.
_FINISHED_STATUSES = frozenset({STATUS_MEASURED, STATUS_SKIPPED_SPECTRUM})

# --- The seen test ----------------------------------------------------------

# The catalog major axis, in arcminutes, below which the count test may make
# an object seen (the brightness test counts for every object). Derivation:
# NGC 7331 has about 0.068 extended detections per square arcminute, so the
# outline of a 3 arcminute object (a circle of about 7 square arcminutes)
# expects about 0.5 by chance. A count test has power there (three or more is
# rare). Above it the expected count passes one, so one or two detections
# inside prove nothing and only the brightness counts.
SMALL_OBJECT_MAJOR_AXIS_ARCMIN = TunedParameter(
    name="astrometry.field_object_small_major_axis",
    default=3.0,
    unit="arcmin",
    description="Catalog major axis below which a passed count test also makes an object seen.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The chance, under "only chance puts these detections here", at which a small
# object counts as seen. Derivation: a field lists a few dozen small catalog
# objects, and at 1 percent about one in three fields has one false object.
# NGC 7331 (Stephan's Quintet members hold three to five detections against an
# expected 0.1 to 0.5) is the only field looked at so far.
FIELD_OBJECT_CHANCE_PROBABILITY = TunedParameter(
    name="astrometry.field_object_chance_probability",
    default=0.01,
    unit="probability",
    description="Largest Poisson chance of a count of extended detections for an object to be seen.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331",),
)

# The outer edge of the ring that measures the local density of extended
# detections, in outline sizes (the ring starts at the outline). Derivation:
# six times the outline of a 3 arcminute object reaches a radius of 9
# arcminutes, about 250 square arcminutes, which holds about 17 detections at
# the density of NGC 7331, enough for a density good to about 25 percent.
COUNT_RING_OUTER_SCALE = TunedParameter(
    name="astrometry.field_object_count_ring_outer_scale",
    default=6.0,
    unit="outline sizes",
    description="Outer edge of the ring that measures the local density, in outline sizes.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The fewest detections the density ring must hold; a ring with fewer falls
# back to the whole frame. Derivation: a Poisson count of 5 has a relative
# scatter of about 45 percent, the loosest density that still makes the
# expected count more useful than the frame's average.
MINIMUM_RING_DETECTIONS = TunedParameter(
    name="astrometry.field_object_minimum_ring_detections",
    default=5,
    unit="detections",
    description="Fewest extended detections the density ring must hold before the whole frame is used.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The sky ring of the brightness test, in outline sizes. The inner edge stands
# off the outline so the object's own halo is not in the sky (the outline is
# the catalog's isophote, and a halo reaches beyond it); the outer edge keeps
# the ring local so a gradient across the frame averages out. Design choice.
SKY_RING_INNER_SCALE = TunedParameter(
    name="astrometry.field_object_sky_ring_inner_scale",
    default=1.2,
    unit="outline sizes",
    description="Inner edge of the sky ring around an object, in outline sizes.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)
SKY_RING_OUTER_SCALE = TunedParameter(
    name="astrometry.field_object_sky_ring_outer_scale",
    default=1.8,
    unit="outline sizes",
    description="Outer edge of the sky ring around an object, in outline sizes.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The share of the sky ring that must lie inside the frame (and off the masked
# stars) for the sky to be measured. Derivation: a quarter of a ring still
# spans a side of the object; less is one edge of the frame and a gradient
# could be mistaken for the object.
MINIMUM_SKY_RING_FRACTION = TunedParameter(
    name="astrometry.field_object_minimum_sky_ring_fraction",
    default=0.25,
    unit="fraction",
    description="Smallest share of the sky ring that must be usable for an object to be measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# How far the object's mean light must stand above the sky, in sigma of the
# scatter of the same measurement (mean minus ring median) on empty apertures.
# Measured 2026-12-19 on the empty apertures of the field's own galaxy shapes
# (10 placements of 30 apertures per shape, stars masked, apertures near the
# catalog galaxies left out) on M 51, M 106, M 101, M 81, NGC 2903, NGC 2403,
# NGC 4438 and NGC 7331. The sky's tails are heavy (nebulosity, the halos of
# bright stars and faint galaxies the catalog does not list), so an empty
# aperture reaches 5 sigma in 1.0 to 2.7 percent of the places on most
# stacks (4 to 7 percent on NGC 7331 and NGC 2903, where the fields are
# dusty or crowded) and 10 sigma in 0.4 to 0.9 percent of them. A Gaussian
# would give 0.00003 percent at 5 sigma. Raising the limit would not remove
# these places, because the tail falls slowly, so 5 sigma is kept. The real
# galaxies in the same fields are 6 to 670 sigma, most above 20. M 31 has no
# empty places in its field and was not measured.
BRIGHTNESS_EXCESS_SIGMA = TunedParameter(
    name="astrometry.field_object_brightness_excess_sigma",
    default=5.0,
    unit="sigma",
    description="Excess of an object's mean light over the sky, in noise sigma, to count as seen.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 51", "M 106", "M 101", "M 81", "NGC 2903", "NGC 2403", "NGC 4438", "NGC 7331"),
)

# The radius of the circle masked around each catalog-matched star, in pixels.
# Derivation: about three times the half-width of a typical star in the stacks
# (a FWHM of 3 to 4 px), enough to cover the core and the first part of the
# wings. The sky and the aperture are medians and means of what is left, so
# fainter wings do not move them much.
STAR_MASK_RADIUS_PX = TunedParameter(
    name="astrometry.field_object_star_mask_radius",
    default=8.0,
    unit="px",
    description="Radius of the circle masked around each catalog-matched star in the brightness test.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The inner part of an object's outline, in outline sizes, where catalog-
# matched stars are not masked in the brightness test. Derivation: Gaia lists
# the star-like core of many small galaxies as a point source, so a "matched
# star" can sit on the galaxy's center, and its 8 px mask covers most of a
# 0.7 arcminute galaxy (about 22 px long at 1.9 arcsec per pixel). Only the
# very center is spared, because a foreground star spared by a wider core
# makes empty sky look like a galaxy. Measured on NGC 7331 with 150 empty
# outlines of 0.8 by 0.5 and 1.5 by 0.8 arcminutes each: a core of 0.5 gave 4
# and 9 false sightings at 5 sigma; 0.15, 0.25 and no core at all gave 0 and 2
# (both beside 9th magnitude stars). Every one of the 16 field galaxies was
# seen at each of these scales. The number spared is recorded per object
# (``core_stars_unmasked``).
CORE_UNMASKED_SCALE = TunedParameter(
    name="astrometry.field_object_core_unmasked_scale",
    default=0.15,
    unit="outline sizes",
    description="Part of an object's outline, in outline sizes, where matched stars are not masked.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 7331",),
)

# The number of empty apertures that measure the noise. Derivation: the
# scatter of a standard deviation from 30 samples is about 13 percent.
EMPTY_APERTURE_COUNT = TunedParameter(
    name="astrometry.field_object_empty_aperture_count",
    default=30,
    unit="apertures",
    description="Number of empty apertures placed on the sky to measure the noise of an object.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The fewest empty apertures that give a noise estimate (about 30 percent
# scatter on the standard deviation). With fewer the object is not measurable.
MINIMUM_EMPTY_APERTURES = TunedParameter(
    name="astrometry.field_object_minimum_empty_apertures",
    default=10,
    unit="apertures",
    description="Fewest empty apertures that must fit on the sky for an object to be measured.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
)

# The share of the detections the point-source test dropped above which the
# field is flagged. Derivation: NGC 7331 drops 361 of a few thousand (under 20
# percent). Half dropped means the finder called most sources extended (a
# bad focus or a field full of nebulosity), and the density of extended
# detections is then a density of everything.
HIGH_DROPPED_FRACTION = TunedParameter(
    name="astrometry.field_object_high_dropped_fraction",
    default=0.5,
    unit="fraction",
    description="Share of detections dropped as extended above which a field is flagged.",
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)

# The share of an empty aperture that must be usable (inside the frame, off
# masked stars) for it to count. Plumbing: an aperture mostly off the frame
# says nothing about the sky.
_MINIMUM_USABLE_APERTURE_FRACTION = 0.5

# How many placements are tried per empty aperture before giving up.
_PLACEMENT_ATTEMPTS_PER_APERTURE = 40

# The seed of the random placement of the empty apertures, so a rerun gives
# the same answer.
_EMPTY_APERTURE_SEED = 7331

# The distance, in outline sizes, between the centers of the object's own
# outline and an empty aperture of the same shape: two make the two touch and
# no more. Geometry of two same-shaped ellipses.
_TOUCHING_DISTANCE_SCALE = 2.0


# The ``method`` of an object so large that it covers the whole frame: no sky
# ring fits, so the brightness test cannot run, but the frame is the object.
METHOD_FILLS_FRAME = "fills the frame"


@dataclass(frozen=True)
class PixelEllipse:
    """An ellipse on the stack, in 1-based pixels.

    Attributes
    ----------
    x, y : `float`
        The center in 1-based pixels (the center of the first pixel is 1, 1).
    major_axis_px, minor_axis_px : `float`
        The full lengths of the axes, in pixels.
    angle_deg : `float`
        The angle of the major axis, in degrees from +x toward +y.
    """

    x: float
    y: float
    major_axis_px: float
    minor_axis_px: float
    angle_deg: float

    def scaled(self, scale: float) -> PixelEllipse:
        """Give the same ellipse with both axes multiplied.

        Parameters
        ----------
        scale : `float`
            The factor.

        Returns
        -------
        ellipse : `PixelEllipse`
            The scaled ellipse, with the same center and angle.
        """
        return PixelEllipse(
            self.x, self.y, self.major_axis_px * scale, self.minor_axis_px * scale, self.angle_deg
        )

    def aperture(self) -> EllipticalAperture:
        """Give the ellipse as a photutils aperture (0-based pixels).

        Returns
        -------
        aperture : `photutils.aperture.EllipticalAperture`
            The aperture.
        """
        return EllipticalAperture(
            (self.x - 1.0, self.y - 1.0),
            a=0.5 * self.major_axis_px,
            b=0.5 * self.minor_axis_px,
            theta=math.radians(self.angle_deg),
        )


@dataclass(frozen=True)
class CountTestResult:
    """What the count test found for one object.

    Attributes
    ----------
    count : `int`
        The extended detections inside the outline.
    expected : `float`
        The count expected by chance: the local density times the area of the
        outline inside the frame.
    probability : `float`
        The Poisson chance of ``count`` or more when ``expected`` is the mean.
    density_source : `str`
        ``"ring"`` or ``"frame"``: where the density was measured.
    seen : `bool`
        True when ``probability`` is under the chance limit.
    """

    count: int
    expected: float
    probability: float
    density_source: str
    seen: bool


@dataclass(frozen=True)
class BrightnessTestResult:
    """What the brightness test found for one object.

    Attributes
    ----------
    measurable : `bool`
        False when no sky ring or too few empty apertures fit in the frame.
    reason : `str`
        Why it is not measurable; empty when it is.
    excess : `float`
        The mean inside the outline minus the sky, in pixel units.
    sigma : `float`
        The excess in units of the empty apertures' scatter.
    noise : `float`
        The scatter (one standard deviation) of the empty apertures' excesses
        (each the aperture's mean minus its own ring's median).
    empty_apertures : `int`
        How many empty apertures gave the noise.
    seen : `bool`
        True when measurable and ``sigma`` is at the excess limit or above.
    core_stars_unmasked : `int`
        How many catalog-matched stars on the object's core were left
        unmasked (see `CORE_UNMASKED_SCALE`).
    """

    measurable: bool
    reason: str
    excess: float
    sigma: float
    noise: float
    empty_apertures: int
    seen: bool
    core_stars_unmasked: int = 0


@dataclass
class FieldObjectResult:
    """One catalog object and what the seen test said about it.

    Attributes
    ----------
    name, simbad_id, kind : `str`
        The shown name, SIMBAD's main identifier, and ``"galaxy"``,
        ``"nebula"`` or ``"group"``.
    x, y, major_axis_px, minor_axis_px, angle_deg : `float`
        The outline in the stack's pixels (see `PixelEllipse`).
    ra_deg, dec_deg : `float`
        The catalog position.
    major_axis_arcmin, minor_axis_arcmin : `float`
        The catalog's axes; the minor axis equals the major when assumed.
    size_band, size_quality : `str` or `None`
        The band and quality letter of the catalog size.
    shape_assumed : `bool`
        True when the outline is a circle for want of a minor axis or angle.
    method : `str`
        The test that made the object seen: ``"brightness"``, ``"count"`` or
        ``"both"``; ``"fills the frame"`` for an outline that covers the whole
        frame; ``"none"`` when it is not seen; ``"members"`` for a group.
    numbers : `dict` [`str`, `Any`]
        Both tests' numbers: ``small`` (whether the count test counts),
        ``brightness`` (``measurable``, ``reason``, ``excess``, ``sigma``,
        ``noise``, ``empty_apertures``, ``core_stars_unmasked``, ``passed``,
        ``fills_frame``)
        and ``count`` (``count``, ``expected``, ``probability``,
        ``density_source``, ``passed``). For a group, ``listed_members`` and
        ``seen_members``.
    seen : `bool`
        Whether the stack shows the object.
    members : `list` [`str`]
        For a group, the names of its seen members.
    source : `str`
        The catalog that listed the object: ``"OpenNGC"`` or ``"SIMBAD"``.
    """

    name: str
    simbad_id: str
    kind: str
    x: float
    y: float
    major_axis_px: float
    minor_axis_px: float
    angle_deg: float
    ra_deg: float
    dec_deg: float
    major_axis_arcmin: float
    minor_axis_arcmin: float
    size_band: str | None
    size_quality: str | None
    shape_assumed: bool
    method: str
    numbers: dict[str, Any]
    seen: bool = False
    members: list[str] = field(default_factory=list)
    source: str = SOURCE_SIMBAD

    def to_record(self) -> dict[str, Any]:
        """Give the object as the plain dictionary the labels file keeps.

        Returns
        -------
        record : `dict`
            Every field, with plain Python numbers.
        """
        return asdict(self)


@dataclass
class FieldObjectSearch:
    """The result of looking for the objects of one stack.

    Attributes
    ----------
    status : `str`
        ``"measured"``, ``"skipped_spectrum"``, ``"offline"``,
        ``"unreachable"`` or ``"members_unreachable"``.
    results : `list` [`FieldObjectResult`]
        Every catalog object tested, seen or not.
    flags : `dict` [`str`, `Any`]
        Facts about the run: the extended detection counts, whether the
        dropped list was available, the dropped fraction, and whether it is
        high.
    """

    status: str
    results: list[FieldObjectResult] = field(default_factory=list)
    flags: dict[str, Any] = field(default_factory=dict)

    @property
    def finished(self) -> bool:
        """Say whether the search ran to its end.

        Returns
        -------
        finished : `bool`
            False when SIMBAD could not be reached (or gave no group
            members), so a later run should look again.
        """
        return self.status in _FINISHED_STATUSES

    @property
    def seen_objects(self) -> list[FieldObjectResult]:
        """List the objects the stack shows.

        Returns
        -------
        seen : `list` [`FieldObjectResult`]
            The results with ``seen`` set.
        """
        return [result for result in self.results if result.seen]

    def to_record(self) -> dict[str, Any]:
        """Give what the labels file keeps: a header and the seen objects.

        Returns
        -------
        record : `dict`
            ``object_search`` (the status, the method parameters and the
            flags) and ``objects`` (the seen objects only).
        """
        return {
            "object_search": {
                "status": self.status,
                "parameters": _parameter_values(),
                **self.flags,
            },
            "objects": [result.to_record() for result in self.seen_objects],
        }


def _parameter_values() -> dict[str, float]:
    """Read the values the seen test is using now.

    Returns
    -------
    values : `dict` [`str`, `float`]
        Each parameter's value by its name, as recorded in the labels file.
    """
    parameters = (
        SMALL_OBJECT_MAJOR_AXIS_ARCMIN,
        FIELD_OBJECT_CHANCE_PROBABILITY,
        COUNT_RING_OUTER_SCALE,
        MINIMUM_RING_DETECTIONS,
        SKY_RING_INNER_SCALE,
        SKY_RING_OUTER_SCALE,
        MINIMUM_SKY_RING_FRACTION,
        BRIGHTNESS_EXCESS_SIGMA,
        STAR_MASK_RADIUS_PX,
        CORE_UNMASKED_SCALE,
        EMPTY_APERTURE_COUNT,
        MINIMUM_EMPTY_APERTURES,
        HIGH_DROPPED_FRACTION,
    )
    return {parameter.name: float(resolve(parameter).value) for parameter in parameters}  # type: ignore[arg-type]


def catalog_ellipse_in_pixels(
    ra_deg: float,
    dec_deg: float,
    major_axis_arcmin: float,
    minor_axis_arcmin: float | None,
    position_angle_deg: float | None,
    wcs: WCS,
) -> PixelEllipse:
    """Project a catalog ellipse onto the stack's pixels.

    The outline goes through the plate solution (photutils'
    `SkyEllipticalAperture.to_pixel`), so the angle follows the picture's
    rotation, and a mirrored picture turns the angle the other way.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The catalog center.
    major_axis_arcmin : `float`
        The catalog's full major axis.
    minor_axis_arcmin : `float` or `None`
        The catalog's full minor axis. `None` (or an angle that is `None`)
        gives a circle of the major axis.
    position_angle_deg : `float` or `None`
        The angle of the major axis, in degrees east of north, as SIMBAD
        gives it.
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.

    Returns
    -------
    ellipse : `PixelEllipse`
        The outline in 1-based pixels, with full axes and the angle from +x
        toward +y.
    """
    shape_known = minor_axis_arcmin is not None and position_angle_deg is not None
    semi_major = 0.5 * major_axis_arcmin
    semi_minor = min(0.5 * float(minor_axis_arcmin), semi_major) if shape_known else semi_major  # type: ignore[arg-type]
    sky_aperture = SkyEllipticalAperture(
        SkyCoord(ra=ra_deg * u.deg, dec=dec_deg * u.deg),
        a=semi_major * u.arcmin,
        b=semi_minor * u.arcmin,
        theta=(float(position_angle_deg) if shape_known else 0.0) * u.deg,  # type: ignore[arg-type]
    )
    pixel_aperture = sky_aperture.to_pixel(wcs)
    column, row = (float(value) for value in np.asarray(pixel_aperture.positions).reshape(2))
    return PixelEllipse(
        x=column + 1.0,
        y=row + 1.0,
        major_axis_px=2.0 * float(pixel_aperture.a),
        minor_axis_px=2.0 * float(pixel_aperture.b),
        angle_deg=float(u.Quantity(pixel_aperture.theta, u.deg).value) % 180.0,
    )


def points_inside_ellipse(ellipse: PixelEllipse, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Say which points lie inside an ellipse.

    Parameters
    ----------
    ellipse : `PixelEllipse`
        The ellipse.
    x, y : `numpy.ndarray`
        The points in 1-based pixels.

    Returns
    -------
    inside : `numpy.ndarray` of `bool`
        True where the point is on or inside the ellipse.
    """
    angle = math.radians(ellipse.angle_deg)
    delta_x = np.asarray(x, dtype=float) - ellipse.x
    delta_y = np.asarray(y, dtype=float) - ellipse.y
    along = delta_x * math.cos(angle) + delta_y * math.sin(angle)
    across = -delta_x * math.sin(angle) + delta_y * math.cos(angle)
    return (along / (0.5 * ellipse.major_axis_px)) ** 2 + (across / (0.5 * ellipse.minor_axis_px)) ** 2 <= 1.0


def _usable_area(aperture: Any, shape: tuple[int, int], mask: np.ndarray | None = None) -> np.ndarray:
    """Measure how much of an aperture lies in the frame and off the mask.

    Parameters
    ----------
    aperture : `photutils.aperture.Aperture`
        An elliptical aperture or annulus (one or more positions).
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.
    mask : `numpy.ndarray` of `bool`, optional
        Pixels that do not count.

    Returns
    -------
    area : `numpy.ndarray`
        The usable area in square pixels, one value per position.
    """
    frame = np.broadcast_to(np.float32(0.0), shape)
    return np.atleast_1d(np.asarray(aperture.area_overlap(frame, mask=mask), dtype=float))


def count_test(
    ellipse: PixelEllipse,
    detection_x: np.ndarray,
    detection_y: np.ndarray,
    shape: tuple[int, int],
) -> CountTestResult:
    """Test an object by counting the extended detections in its outline.

    The expected count is the local density times the outline's area inside
    the frame. The density comes from an elliptical ring around the object
    (outline sizes `COUNT_RING_OUTER_SCALE`); a ring holding fewer than
    `MINIMUM_RING_DETECTIONS` falls back to the whole frame.

    Parameters
    ----------
    ellipse : `PixelEllipse`
        The object's outline.
    detection_x, detection_y : `numpy.ndarray`
        The extended detections, in 1-based pixels.
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.

    Returns
    -------
    result : `CountTestResult`
        The count, the expected count, the chance and whether it passes.
    """
    inside = points_inside_ellipse(ellipse, detection_x, detection_y)
    count = int(inside.sum())
    outer = ellipse.scaled(float(resolve(COUNT_RING_OUTER_SCALE).value))  # type: ignore[arg-type]
    in_ring = points_inside_ellipse(outer, detection_x, detection_y) & ~inside
    outline_area = float(_usable_area(ellipse.aperture(), shape)[0])
    ring_area = float(_usable_area(outer.aperture(), shape)[0]) - outline_area
    minimum = int(resolve(MINIMUM_RING_DETECTIONS).value)  # type: ignore[arg-type]
    if int(in_ring.sum()) >= minimum and ring_area > 0.0:
        density, source = float(in_ring.sum()) / ring_area, "ring"
    else:
        density, source = len(detection_x) / float(shape[0] * shape[1]), "frame"
    expected = density * outline_area
    probability = float(poisson.sf(count - 1, expected)) if count > 0 else 1.0
    return CountTestResult(
        count=count,
        expected=float(expected),
        probability=probability,
        density_source=source,
        seen=probability < float(resolve(FIELD_OBJECT_CHANCE_PROBABILITY).value),  # type: ignore[arg-type]
    )


def _star_mask(
    shape: tuple[int, int], star_x: np.ndarray, star_y: np.ndarray, data: np.ndarray, radius: float
) -> np.ndarray:
    """Mask the stars and the pixels that are not numbers.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.
    star_x, star_y : `numpy.ndarray`
        The catalog-matched stars, in 1-based pixels.
    data : `numpy.ndarray`
        The image.
    radius : `float`
        The radius of the circle masked around each star, in pixels.

    Returns
    -------
    mask : `numpy.ndarray` of `bool`
        True where a pixel must not count.
    """
    mask = ~np.isfinite(data)
    reach = math.ceil(radius)
    offsets = np.arange(-reach, reach + 1)
    offset_y, offset_x = np.meshgrid(offsets, offsets, indexing="ij")
    in_circle = offset_x**2 + offset_y**2 <= radius**2
    column_offsets, row_offsets = offset_x[in_circle], offset_y[in_circle]
    columns = np.rint(np.asarray(star_x, dtype=float) - 1.0).astype(int)[:, None] + column_offsets[None, :]
    rows = np.rint(np.asarray(star_y, dtype=float) - 1.0).astype(int)[:, None] + row_offsets[None, :]
    valid = (columns >= 0) & (columns < shape[1]) & (rows >= 0) & (rows < shape[0])
    mask[rows[valid], columns[valid]] = True
    return mask


def _outline_mask(shape: tuple[int, int], ellipse: PixelEllipse) -> np.ndarray:
    """Mark the pixels inside an object's outline.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.
    ellipse : `PixelEllipse`
        The outline in 1-based pixels.

    Returns
    -------
    inside : `numpy.ndarray` of `bool`
        True for each pixel whose center lies inside the outline.
    """
    inside = np.zeros(shape, dtype=bool)
    reach = 0.5 * max(ellipse.major_axis_px, ellipse.minor_axis_px)
    first_column = max(math.floor(ellipse.x - 1.0 - reach), 0)
    last_column = min(math.ceil(ellipse.x - 1.0 + reach) + 1, shape[1])
    first_row = max(math.floor(ellipse.y - 1.0 - reach), 0)
    last_row = min(math.ceil(ellipse.y - 1.0 + reach) + 1, shape[0])
    if first_column >= last_column or first_row >= last_row:
        return inside
    rows, columns = np.mgrid[first_row:last_row, first_column:last_column]
    inside[first_row:last_row, first_column:last_column] = points_inside_ellipse(
        ellipse, columns + 1.0, rows + 1.0
    )
    return inside


def _empty_aperture_centers(
    ellipse: PixelEllipse, shape: tuple[int, int], rng: np.random.Generator
) -> np.ndarray:
    """Pick places for apertures of the object's shape that hold only sky.

    A center is accepted when its aperture lies wholly inside the frame and
    does not touch the object's outline (two same-shaped ellipses touch when
    their centers are two outline sizes apart in the ellipse's own frame).

    Parameters
    ----------
    ellipse : `PixelEllipse`
        The object's outline, which gives the shape.
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.
    rng : `numpy.random.Generator`
        The random numbers (seeded, so a rerun repeats).

    Returns
    -------
    centers : `numpy.ndarray`
        Up to `EMPTY_APERTURE_COUNT` centers in 0-based pixels, shape (n, 2).
    """
    angle = math.radians(ellipse.angle_deg)
    semi_major, semi_minor = 0.5 * ellipse.major_axis_px, 0.5 * ellipse.minor_axis_px
    half_width = math.hypot(semi_major * math.cos(angle), semi_minor * math.sin(angle))
    half_height = math.hypot(semi_major * math.sin(angle), semi_minor * math.cos(angle))
    wanted = int(resolve(EMPTY_APERTURE_COUNT).value)  # type: ignore[arg-type]
    low_x, high_x = half_width, shape[1] - 1.0 - half_width
    low_y, high_y = half_height, shape[0] - 1.0 - half_height
    if high_x <= low_x or high_y <= low_y:
        return np.empty((0, 2))
    attempts = wanted * _PLACEMENT_ATTEMPTS_PER_APERTURE
    candidates = np.column_stack((rng.uniform(low_x, high_x, attempts), rng.uniform(low_y, high_y, attempts)))
    distance_in_outlines = np.hypot(
        (
            (candidates[:, 0] + 1.0 - ellipse.x) * math.cos(angle)
            + (candidates[:, 1] + 1.0 - ellipse.y) * math.sin(angle)
        )
        / semi_major,
        (
            -(candidates[:, 0] + 1.0 - ellipse.x) * math.sin(angle)
            + (candidates[:, 1] + 1.0 - ellipse.y) * math.cos(angle)
        )
        / semi_minor,
    )
    return candidates[distance_in_outlines >= _TOUCHING_DISTANCE_SCALE][:wanted]


def _empty_aperture_excesses(
    data: np.ndarray, ellipse: PixelEllipse, mask: np.ndarray, rng: np.random.Generator
) -> np.ndarray | None:
    """Measure the object's statistic on empty places of the sky.

    Each empty aperture has the object's shape and its own elliptical sky ring
    with the same inner and outer scales, the same star mask and the same
    usable-ring rule. Its excess is its mean minus its ring's median, which is
    the same statistic as the object's own excess, so the scatter of these
    values is the noise of that statistic, with the sky's large-scale gradient
    taken out by the ring. The object's outline is masked in the rings,
    because an empty aperture two outline sizes away has a ring that reaches
    back toward the object.

    Parameters
    ----------
    data : `numpy.ndarray`
        The stack's pixels, 2-D.
    ellipse : `PixelEllipse`
        The object's outline, which gives the shape.
    mask : `numpy.ndarray` of `bool`
        The pixels that do not count (stars, pixels that are not numbers).
    rng : `numpy.random.Generator`
        The random numbers that place the empty apertures.

    Returns
    -------
    excesses : `numpy.ndarray` or `None`
        The excess of each usable empty aperture, in pixel units; `None` when
        no empty aperture fits in the frame.
    """
    shape = (int(data.shape[0]), int(data.shape[1]))
    centers = _empty_aperture_centers(ellipse, shape, rng)
    if len(centers) == 0:
        return None
    inner_scale = float(resolve(SKY_RING_INNER_SCALE).value)  # type: ignore[arg-type]
    outer_scale = float(resolve(SKY_RING_OUTER_SCALE).value)  # type: ignore[arg-type]
    semi_major, semi_minor = 0.5 * ellipse.major_axis_px, 0.5 * ellipse.minor_axis_px
    empty_mask = mask | _outline_mask(shape, ellipse)
    theta = math.radians(ellipse.angle_deg)
    empty = EllipticalAperture(centers, a=semi_major, b=semi_minor, theta=theta)
    empty_rings = EllipticalAnnulus(
        centers,
        a_in=semi_major * inner_scale,
        a_out=semi_major * outer_scale,
        b_in=semi_minor * inner_scale,
        b_out=semi_minor * outer_scale,
        theta=theta,
    )
    usable = (
        _usable_area(empty, shape, mask) >= _MINIMUM_USABLE_APERTURE_FRACTION * float(np.ravel(empty.area)[0])
    ) & (
        _usable_area(empty_rings, shape, empty_mask)
        >= float(resolve(MINIMUM_SKY_RING_FRACTION).value) * float(np.ravel(empty_rings.area)[0])  # type: ignore[arg-type]
    )
    means = np.atleast_1d(ApertureStats(data, empty, mask=mask).mean)
    ring_medians = np.atleast_1d(ApertureStats(data, empty_rings, mask=empty_mask).median)
    excesses = (means - ring_medians)[usable]
    return excesses[np.isfinite(excesses)]


def brightness_test(
    data: np.ndarray, ellipse: PixelEllipse, star_x: np.ndarray, star_y: np.ndarray
) -> BrightnessTestResult:
    """Test an object, large or small, by its light against the sky around it.

    The mean of the pixels inside the outline is compared with the median of
    an elliptical ring (outline sizes `SKY_RING_INNER_SCALE` to
    `SKY_RING_OUTER_SCALE`). Stars are masked with circles of radius
    `STAR_MASK_RADIUS_PX`, which is simpler than a segmentation map and
    enough because the sky is a median. A matched star on the object's own
    core (inside `CORE_UNMASKED_SCALE` of the outline) is not masked: it is
    most often the galaxy's core, which Gaia lists as a point source, and
    masking it would hide the object. The noise is the scatter of the same
    statistic (mean minus ring median) on empty apertures of the same shape,
    each with its own ring, placed where this object is not, so it includes
    the sky's own structure but not its slow gradient. The part of the
    outline outside the frame is left out.

    Parameters
    ----------
    data : `numpy.ndarray`
        The stack's pixels as loaded (no background removed), 2-D.
    ellipse : `PixelEllipse`
        The object's outline in 1-based pixels.
    star_x, star_y : `numpy.ndarray`
        The catalog-matched stars to mask, in 1-based pixels.

    Returns
    -------
    result : `BrightnessTestResult`
        The excess, its size in noise sigma and whether it passes. An object
        with no usable sky ring, or room for too few empty apertures, is not
        measurable.
    """
    shape = (int(data.shape[0]), int(data.shape[1]))
    star_x, star_y = np.asarray(star_x, dtype=float), np.asarray(star_y, dtype=float)
    core = ellipse.scaled(float(resolve(CORE_UNMASKED_SCALE).value))  # type: ignore[arg-type]
    on_core = (
        points_inside_ellipse(core, star_x, star_y)
        if len(star_x) and core.minor_axis_px > 0.0
        else np.zeros(len(star_x), dtype=bool)
    )
    core_stars = int(on_core.sum())
    mask = _star_mask(
        shape,
        star_x[~on_core],
        star_y[~on_core],
        data,
        float(resolve(STAR_MASK_RADIUS_PX).value),  # type: ignore[arg-type]
    )

    def not_measurable(reason: str, noise: float, empty: int) -> BrightnessTestResult:
        """Build the result of an object that cannot be measured.

        Parameters
        ----------
        reason : `str`
            Why it cannot be measured.
        noise : `float`
            The noise, when known.
        empty : `int`
            How many empty apertures were usable.

        Returns
        -------
        result : `BrightnessTestResult`
            A result that is not seen.
        """
        return BrightnessTestResult(False, reason, 0.0, 0.0, noise, empty, False, core_stars)

    inner_scale = float(resolve(SKY_RING_INNER_SCALE).value)  # type: ignore[arg-type]
    outer_scale = float(resolve(SKY_RING_OUTER_SCALE).value)  # type: ignore[arg-type]
    semi_major, semi_minor = 0.5 * ellipse.major_axis_px, 0.5 * ellipse.minor_axis_px
    ring = EllipticalAnnulus(
        (ellipse.x - 1.0, ellipse.y - 1.0),
        a_in=semi_major * inner_scale,
        a_out=semi_major * outer_scale,
        b_in=semi_minor * inner_scale,
        b_out=semi_minor * outer_scale,
        theta=math.radians(ellipse.angle_deg),
    )
    ring_usable = float(_usable_area(ring, shape, mask)[0])
    if ring_usable < float(resolve(MINIMUM_SKY_RING_FRACTION).value) * float(ring.area):  # type: ignore[arg-type]
        return not_measurable("no sky ring fits in the frame", 0.0, 0)
    aperture = ellipse.aperture()
    if float(_usable_area(aperture, shape, mask)[0]) < 1.0:
        return not_measurable("the outline holds no usable pixels", 0.0, 0)
    sky = float(ApertureStats(data, ring, mask=mask).median[()])
    inside = float(ApertureStats(data, aperture, mask=mask).mean[()])

    excesses = _empty_aperture_excesses(data, ellipse, mask, np.random.default_rng(_EMPTY_APERTURE_SEED))
    if excesses is None:
        return not_measurable("no room for empty apertures", 0.0, 0)
    if len(excesses) < int(resolve(MINIMUM_EMPTY_APERTURES).value):  # type: ignore[arg-type]
        return not_measurable("too few empty apertures fit on the sky", 0.0, len(excesses))
    noise = float(mad_std(excesses))
    excess = inside - sky
    sigma = excess / noise if noise > 0.0 else (math.inf if excess > 0.0 else 0.0)
    return BrightnessTestResult(
        measurable=True,
        reason="",
        excess=float(excess),
        sigma=float(sigma),
        noise=noise,
        empty_apertures=len(excesses),
        seen=sigma >= float(resolve(BRIGHTNESS_EXCESS_SIGMA).value),  # type: ignore[arg-type]
        core_stars_unmasked=core_stars,
    )


def _fills_frame(ellipse: PixelEllipse, shape: tuple[int, int]) -> bool:
    """Say whether an outline contains the frame's center and spans the frame.

    The outline spans the frame when its extent along each axis of the picture
    is longer than the frame is. An object that only partly overlaps the frame
    does not qualify.

    Parameters
    ----------
    ellipse : `PixelEllipse`
        The object's outline in 1-based pixels.
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.

    Returns
    -------
    fills : `bool`
        True when the outline contains the frame's center and is larger than
        the frame both across and up and down.
    """
    angle = math.radians(ellipse.angle_deg)
    semi_major, semi_minor = 0.5 * ellipse.major_axis_px, 0.5 * ellipse.minor_axis_px
    width = 2.0 * math.hypot(semi_major * math.cos(angle), semi_minor * math.sin(angle))
    height = 2.0 * math.hypot(semi_major * math.sin(angle), semi_minor * math.cos(angle))
    center_x, center_y = 0.5 * (shape[1] + 1.0), 0.5 * (shape[0] + 1.0)
    contains_center = bool(points_inside_ellipse(ellipse, np.array([center_x]), np.array([center_y]))[0])
    return contains_center and width > shape[1] and height > shape[0]


def _test_object(
    candidate: FieldObjectCandidate,
    ellipse: PixelEllipse,
    *,
    extended_x: np.ndarray,
    extended_y: np.ndarray,
    shape: tuple[int, int],
    load_image: Callable[[], np.ndarray],
    star_x: np.ndarray,
    star_y: np.ndarray,
) -> tuple[str, dict[str, Any], bool]:
    """Run both tests on one object and say whether it is seen.

    The object is seen when the brightness test passes, when it is small
    (major axis under `SMALL_OBJECT_MAJOR_AXIS_ARCMIN`) and the count test
    passes, or when its outline contains the frame's center and is larger
    than the frame (no sky ring fits, so the brightness test cannot run, and
    the frame is the object).

    Parameters
    ----------
    candidate : `FieldObjectCandidate`
        The object.
    ellipse : `PixelEllipse`
        Its outline.
    extended_x, extended_y : `numpy.ndarray`
        The extended detections.
    shape : `tuple` [`int`, `int`]
        The frame's rows and columns.
    load_image : `Callable`
        Gives the stack's pixels.
    star_x, star_y : `numpy.ndarray`
        The catalog-matched stars to mask.

    Returns
    -------
    method : `str`
        ``"brightness"``, ``"count"`` or ``"both"`` (the tests that made it
        seen), `METHOD_FILLS_FRAME`, or ``"none"``.
    numbers : `dict`
        ``small`` and the numbers of both tests (see `FieldObjectResult`).
    seen : `bool`
        Whether the object is seen.
    """
    major_arcmin = float(candidate.choice.major_axis_arcmin or 0.0)
    small = major_arcmin < float(resolve(SMALL_OBJECT_MAJOR_AXIS_ARCMIN).value)  # type: ignore[arg-type]
    counted = count_test(ellipse, extended_x, extended_y, shape)
    measured = brightness_test(load_image(), ellipse, star_x, star_y)
    by_count = small and counted.seen
    by_brightness = measured.seen
    fills = not measured.measurable and _fills_frame(ellipse, shape)
    if by_brightness and by_count:
        method = "both"
    elif by_brightness:
        method = "brightness"
    elif by_count:
        method = "count"
    elif fills:
        method = METHOD_FILLS_FRAME
    else:
        method = "none"
    numbers = {
        "small": small,
        "brightness": {
            "measurable": measured.measurable,
            "reason": measured.reason,
            "excess": measured.excess,
            "sigma": measured.sigma,
            "noise": measured.noise,
            "empty_apertures": measured.empty_apertures,
            "core_stars_unmasked": measured.core_stars_unmasked,
            "passed": measured.seen,
            "fills_frame": fills,
        },
        "count": {
            "count": counted.count,
            "expected": counted.expected,
            "probability": counted.probability,
            "density_source": counted.density_source,
            "passed": counted.seen,
        },
    }
    return method, numbers, by_brightness or by_count or fills


def _positions(records: Iterable[Any]) -> tuple[np.ndarray, np.ndarray]:
    """Split positions into x and y arrays.

    Parameters
    ----------
    records : `Iterable`
        Each a dict with ``x`` and ``y``, or an ``(x, y)`` pair.

    Returns
    -------
    x, y : `numpy.ndarray`
        The positions as floats.
    """
    pairs = [
        (float(r["x"]), float(r["y"])) if isinstance(r, dict) else (float(r[0]), float(r[1])) for r in records
    ]
    array = np.asarray(pairs, dtype=float).reshape(-1, 2)
    return array[:, 0], array[:, 1]


def find_field_objects(
    simbad: SimbadDriver,
    wcs: WCS,
    width: int,
    height: int,
    *,
    dropped_detections: Sequence[dict[str, Any]] | None,
    unmatched_detections: Sequence[tuple[float, float]],
    matched_stars: Sequence[tuple[float, float]],
    kept_detection_count: int,
    load_image: Callable[[], np.ndarray],
    is_spectrum: bool = False,
) -> FieldObjectSearch:
    """Find the catalog objects a stack shows (see the module text).

    SIMBAD not answering is a status of the result, never an exception.

    Parameters
    ----------
    simbad : `SimbadDriver`
        The SIMBAD driver (its stored answers are used).
    wcs : `astropy.wcs.WCS`
        The stack's plate solution.
    width, height : `int`
        The stack's size in pixels.
    dropped_detections : `Sequence` [`dict`] or `None`
        The point-source test's dropped detections (``x``, ``y`` in 1-based
        pixels), or `None` when there is no saved list (then only the
        unmatched kept detections count, and the result says so).
    unmatched_detections : `Sequence` [`tuple` [`float`, `float`]]
        The kept detections that match no catalog star, in 1-based pixels.
    matched_stars : `Sequence` [`tuple` [`float`, `float`]]
        The detections matched to catalog stars, in 1-based pixels; they are
        masked in the brightness test.
    kept_detection_count : `int`
        How many detections the finder kept (every kept star, matched or
        not), for the dropped fraction.
    load_image : `Callable`
        Gives the stack's pixels as loaded, 2-D; called at most once, and
        only when there is an object other than a group to test.
    is_spectrum : `bool`, optional
        True for a spectral stack, which is skipped.

    Returns
    -------
    search : `FieldObjectSearch`
        Every object tested, with the status and the run's flags.
    """
    if is_spectrum:
        return FieldObjectSearch(STATUS_SKIPPED_SPECTRUM)
    offline = network_is_offline()
    found = find_field_candidates(
        simbad,
        wcs,
        width,
        height,
        footprint_circle(*naming_circle(wcs, width, height)),
        ask_simbad=not offline,
    )
    if not found.answered:
        return FieldObjectSearch(STATUS_OFFLINE if offline else STATUS_UNREACHABLE)
    cleaned = clean_field_objects(found.candidates, found.common_names)
    shape = (int(height), int(width))

    dropped_x, dropped_y = _positions(dropped_detections or [])
    unmatched_x, unmatched_y = _positions(unmatched_detections)
    extended_x, extended_y = (
        np.concatenate((dropped_x, unmatched_x)),
        np.concatenate((dropped_y, unmatched_y)),
    )
    star_x, star_y = _positions(matched_stars)
    dropped_count = len(dropped_x)
    total = dropped_count + kept_detection_count
    dropped_fraction = dropped_count / total if total > 0 else 0.0
    flags: dict[str, Any] = {
        "dropped_list_available": dropped_detections is not None,
        "dropped_detections": dropped_count,
        "unmatched_kept_detections": len(unmatched_x),
        "dropped_fraction": dropped_fraction,
        "dropped_fraction_high": dropped_fraction > float(resolve(HIGH_DROPPED_FRACTION).value),  # type: ignore[arg-type]
        "simbad_reached": found.simbad_reached,
    }

    loaded: list[np.ndarray] = []

    def load_once() -> np.ndarray:
        """Load the image the first time it is needed.

        Returns
        -------
        data : `numpy.ndarray`
            The stack's pixels.
        """
        if not loaded:
            loaded.append(np.asarray(load_image(), dtype=float))
        return loaded[0]

    results: list[FieldObjectResult] = []
    for candidate in cleaned:
        major_arcmin = candidate.choice.major_axis_arcmin
        if major_arcmin is None:
            continue
        ellipse = catalog_ellipse_in_pixels(
            candidate.choice.ra_deg,
            candidate.choice.dec_deg,
            major_arcmin,
            candidate.minor_axis_arcmin,
            candidate.position_angle_deg,
            wcs,
        )
        is_group = candidate.choice.object_type in GROUP_TYPES
        if is_group:
            method, numbers, seen = "members", {}, False
        else:
            method, numbers, seen = _test_object(
                candidate,
                ellipse,
                extended_x=extended_x,
                extended_y=extended_y,
                shape=shape,
                load_image=load_once,
                star_x=star_x,
                star_y=star_y,
            )
        results.append(
            FieldObjectResult(
                name=candidate.display_name or candidate.choice.simbad_id,
                simbad_id=candidate.main_identifier or candidate.choice.simbad_id,
                kind="group" if is_group else str(candidate.choice.category),
                x=ellipse.x,
                y=ellipse.y,
                major_axis_px=ellipse.major_axis_px,
                minor_axis_px=ellipse.minor_axis_px,
                angle_deg=ellipse.angle_deg,
                ra_deg=float(candidate.choice.ra_deg),
                dec_deg=float(candidate.choice.dec_deg),
                major_axis_arcmin=float(major_arcmin),
                minor_axis_arcmin=float(
                    candidate.minor_axis_arcmin
                    if candidate.minor_axis_arcmin is not None and not candidate.shape_assumed
                    else major_arcmin
                ),
                size_band=candidate.size_band,
                size_quality=candidate.size_quality,
                shape_assumed=candidate.shape_assumed,
                method=method,
                numbers=numbers,
                seen=seen,
                source=candidate.source,
            )
        )

    status = _see_groups_through_members(simbad, cleaned, results, found.simbad_reached)
    return FieldObjectSearch(status, results, flags)


def _see_groups_through_members(
    simbad: SimbadDriver,
    cleaned: list[FieldObjectCandidate],
    results: list[FieldObjectResult],
    simbad_reached: bool = True,
) -> str:
    """Mark each group seen when one of its members is, and list those members.

    Parameters
    ----------
    simbad : `SimbadDriver`
        The SIMBAD driver.
    cleaned : `list` [`FieldObjectCandidate`]
        The catalog objects of the field.
    results : `list` [`FieldObjectResult`]
        The tested objects; the groups among them are changed in place.
    simbad_reached : `bool`, optional
        False when SIMBAD gave no objects, so no group has members to ask for.

    Returns
    -------
    status : `str`
        ``"measured"``, or ``"members_unreachable"`` when SIMBAD gave no
        members for the groups.
    """
    groups = [c for c in cleaned if c.choice.object_type in GROUP_TYPES]
    if not groups:
        return STATUS_MEASURED
    if simbad_reached:
        group_members = query_group_members(simbad, groups)
    else:
        group_members = GroupMembers(members={}, message=MESSAGE_GROUP_MEMBERS_UNREACHABLE)
    members_by_group = {without_name_prefix(group): names for group, names in group_members.members.items()}
    seen_by_name = {
        without_name_prefix(name): result
        for result in results
        if result.seen and result.kind != "group"
        for name in (result.name, result.simbad_id)
    }
    for result in results:
        if result.kind != "group":
            continue
        listed = members_by_group.get(without_name_prefix(result.simbad_id), [])
        seen_members = [
            seen_by_name[without_name_prefix(member)].name
            for member in listed
            if without_name_prefix(member) in seen_by_name
        ]
        result.members = sorted(set(seen_members))
        result.seen = bool(result.members)
        result.numbers = {"listed_members": len(listed), "seen_members": len(result.members)}
    return STATUS_MEMBERS_UNREACHABLE if group_members.message else STATUS_MEASURED
