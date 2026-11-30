"""A container for the data used during an image analysis session.

It holds the image itself, any objects (like stars) found in it, and the
mapping that connects image pixels to real sky coordinates (WCS).
"""

from dataclasses import dataclass, field
from typing import Any

from astropy.wcs import WCS

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.models.stellar_source import StellarObject


@dataclass(frozen=True)
class KnownTarget:
    """What the library's own record says about the target of an image.

    It is saved from SIMBAD when the target is first looked up, so it still
    answers when SIMBAD cannot be reached.

    Attributes
    ----------
    object_type : `str`
        SIMBAD's type code for the object, such as "PN".
    ra_deg, dec_deg : `float`
        The object's position in decimal degrees (ICRS, epoch J2000).
    major_axis_arcmin : `float` or `None`
        The object's major axis in arcminutes, if the record has one.
    """

    object_type: str
    ra_deg: float
    dec_deg: float
    major_axis_arcmin: float | None = None


@dataclass
class ExtendedSourceHint:
    """Where a large, non-stellar target (like a nebula) sits in an image.

    Astrometry finds this out by matching the target's name against
    SIMBAD and mapping its catalog size onto the image with the solved
    WCS. It doesn't know what to do with that information beyond
    reporting it -- turning it into a measurement region is specific
    to whichever pipeline needs one (spectroscopy sizes a dispersion
    box; a future pipeline might size something else), so this hint
    only carries the plain facts, not a ready-made region.
    """

    object_name: str
    otype: str
    extraction_center: tuple[float, float]
    extraction_radius_px: int


@dataclass
class AnalysisContext:
    """Everything one image's analysis pass builds up as it runs."""

    image: AstrometricsImage
    stellar_objects: list[StellarObject]
    wcs: WCS | None = None
    # True when `wcs` is the image header's own coordinate solution, used
    # because this pass found none. Such a solution is whatever the header
    # held (a commanded pointing, an earlier solve), not a solve of this pass.
    wcs_is_header_fallback: bool = False
    extended_target: StellarObject | None = None
    extended_source_hint: ExtendedSourceHint | None = None
    sources_detected: int = 0
    solve_attempted: bool = False
    catalog_match_separation_rms_arcsec: float | None = None
    plate_solve_fit_residual_rms_arcsec: float | None = None
    plate_solve_matched_star_count: int | None = None
    # The astrometry pipeline's `GaiaMatch` (the plate solution measured
    # against Gaia stars), or `None`. Typed `Any` because this shared module
    # does not import from one pipeline.
    gaia_match: Any = None
    # The peak over the background noise of each star the Gaia match used, in
    # the order the match listed them, from which the expected position error
    # is found. Empty when there is none; `gaia_match_signal_reason` says why.
    gaia_match_peak_over_noise: tuple[float, ...] = ()
    gaia_match_signal_reason: str = "no Gaia match was made"
    astrometry_flags: list[str] = field(default_factory=list)
    # How many detections the point-source test dropped as extended, and the
    # sentences about a limited or failed test, for the run's job warnings.
    extended_detections_dropped_count: int = 0
    point_source_warnings: list[str] = field(default_factory=list)
    # How many Gaia cache tiles lie under the image, and how many of them
    # were not complete to the query depth, so their detections got no Gaia
    # name. Both 0 when no field was solved.
    gaia_tiles_count: int = 0
    gaia_tiles_missing_count: int = 0
