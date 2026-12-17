"""Purpose: Hold what the star catalogs say about one star.

Description: `CatalogValues` is the one place for catalog values: the star's
position in SIMBAD or Gaia DR3, its other names, spectral type, object types,
magnitude, color, Gaia source id, Gaia's dust reddening and whether the
catalogs call it a variable star. Our own measurements never go in here.
When a script compares the catalog position with a position we measured, it
first moves the catalog position to the epoch of our measurement
(`_sky_at_epoch`), because a star with a large proper motion (how fast it
drifts across the sky) moves between the two dates.

The astrometry pipeline builds the record from one row of a SIMBAD or Gaia
answer with `catalog_values_from_simbad` and `catalog_values_from_gaia` (in
`astrometricslib.pipelines.shared.catalog_values_from_rows`, because they use
the pipelines' naming rules).
"""

from __future__ import annotations

import math

import astropy.units as u
from astropy.coordinates import SkyCoord
from astropy.time import Time
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.astropy_fields import AngleField, AstropyRecord, SkyCoordField
from astrometricslib.models.known_variability import KnownVariability

# The epoch of Gaia DR3 positions. Gaia DR3 gives every position at the
# reference epoch J2016.0 (the middle of the survey), together with a proper
# motion to move it to any other date.
_GAIA_EPOCH = Time(2016.0, format="jyear")

# The epoch of SIMBAD positions. SIMBAD gives ICRS coordinates at epoch
# J2000.0 (its own proper motions move them to other dates).
_SIMBAD_EPOCH = Time(2000.0, format="jyear")

# SIMBAD names a star "Unknown" when the catalog gave no spectral type. The
# record uses `None` instead.
_NO_SPECTRAL_TYPE_TEXT = "Unknown"


class VsxEntry(BaseModel):
    """What the AAVSO Variable Star Index (VSX) lists for one star.

    These are catalog values, not measurements: VSX often lists them for one
    band and from old data. A missing number is `None`.

    Attributes
    ----------
    type : `str`
        The VSX variability type, such as ``"EA/SD"`` or ``"DCEP"``, or
        ``"CST"`` for a star checked and found constant.
    bright_mag : `float`, optional
        Magnitude at maximum light (the smaller number).
    faint_mag : `float`, optional
        Magnitude at minimum light (the larger number).
    amplitude_mag : `float`, optional
        Size of the brightness range, in magnitudes.
    period_days : `float`, optional
        Period of the variation, in days.
    band : `str`
        The band VSX gives the range in, empty when it names none.
    range_checked : `bool`
        True once the range was looked up. False means it was never looked
        up, so the `None` values mean "not asked", not "VSX lists none".
    """

    model_config = ConfigDict(populate_by_name=True)

    type: str
    bright_mag: float | None = None
    faint_mag: float | None = None
    amplitude_mag: float | None = None
    period_days: float | None = None
    band: str = ""
    range_checked: bool = False


class CatalogVariability(BaseModel):
    """What the catalogs say about the star being a variable star.

    This describes the catalogs' records, not the sky: a star that no catalog
    lists may still vary.

    Attributes
    ----------
    verdict : `KnownVariability`
        The combined answer of SIMBAD, Gaia DR3 and VSX.
    catalogs : `list` [`str`]
        The catalogs that were asked (any of ``"SIMBAD"``, ``"Gaia DR3"``,
        ``"VSX"``).
    gaia_flag : `str`, optional
        Gaia's own flag (``"VARIABLE"``, ``"CONSTANT"``, ``"NOT_AVAILABLE"``
        or ``"NO_GAIA_MATCH"``), `None` when Gaia was never asked.
    vsx : `VsxEntry`, optional
        The VSX entry, `None` when VSX was never asked or lists no such star.
    """

    model_config = ConfigDict(populate_by_name=True)

    verdict: KnownVariability
    catalogs: list[str] = Field(default_factory=list)
    gaia_flag: str | None = None
    vsx: VsxEntry | None = None


class CatalogMatch(AstropyRecord):
    """How well the star matched its catalog entry.

    Attributes
    ----------
    separation : `astropy.coordinates.Angle`
        The distance between where our plate solution put the star and where
        the catalog says it is. A large value means a poor match.
    matched_via : `str`, optional
        ``"simbad"`` or ``"gaia"``.
    is_ambiguous : `bool`
        True when two or more catalog entries sat close to the star and the
        brightest was chosen.
    """

    separation: AngleField
    matched_via: str | None = None
    is_ambiguous: bool = False


class CatalogValues(AstropyRecord):
    """Everything the star catalogs say about one star.

    Attributes
    ----------
    source : `str`
        The catalog that named the star: ``"SIMBAD"`` or ``"Gaia DR3"``.
    job_id : `str`
        The job that matched the star. Empty when the stored star did not
        record it.
    sky : `astropy.coordinates.SkyCoord`
        The catalog position. A Gaia position has ``obstime`` J2016.0 and,
        when known, the proper motion. Move it to the epoch of our own
        measurement before comparing the two.
    aliases : `list` [`str`]
        Other names of the star, most familiar first.
    spectral_type : `str`, optional
        The catalog spectral type, such as ``"A0V"``.
    object_types : `list` [`str`]
        The SIMBAD object type codes, such as ``["*", "**", "EB*"]``.
    mag : `float`, optional
        The catalog magnitude (lower is brighter), in `band`.
    band : `str`, optional
        ``"V"`` for SIMBAD or ``"G"`` for Gaia DR3.
    b_minus_v : `float`, optional
        The catalog color, blue magnitude minus visual magnitude.
    gaia_source_id : `int`, optional
        The Gaia DR3 source id.
    reddening_ebv : `float`, optional
        Gaia's dust reddening E(B-V), in magnitudes. Used only for the check
        across all stars.
    variability : `CatalogVariability`, optional
        What the catalogs say about variability. `None` when no catalog was
        asked.
    quality : `CatalogMatch`, optional
        How well the star matched its entry. `None` when not recorded.
    """

    source: str
    job_id: str
    sky: SkyCoordField
    aliases: list[str] = Field(default_factory=list)
    spectral_type: str | None = None
    object_types: list[str] = Field(default_factory=list)
    mag: float | None = None
    band: str | None = None
    b_minus_v: float | None = None
    gaia_source_id: int | None = None
    reddening_ebv: float | None = None
    variability: CatalogVariability | None = None
    quality: CatalogMatch | None = None


def _sky_at_epoch(catalog_sky: SkyCoord, epoch: Time) -> SkyCoord:
    """Move a catalog position to another date.

    Parameters
    ----------
    catalog_sky : `astropy.coordinates.SkyCoord`
        The catalog position, with its ``obstime`` and, when known, proper
        motion.
    epoch : `astropy.time.Time`
        The date to move it to, such as the mid-exposure time of our stack.

    Returns
    -------
    moved : `astropy.coordinates.SkyCoord`
        The position at `epoch`. Without a proper motion the star cannot
        drift, so only the date label changes.
    """
    if catalog_sky.obstime is None or not catalog_sky.frame.data.differentials:
        return SkyCoord(catalog_sky.ra, catalog_sky.dec, frame=catalog_sky.frame.name, obstime=epoch)
    return catalog_sky.apply_space_motion(new_obstime=epoch)


def _catalog_sky(
    ra_deg: float,
    dec_deg: float,
    epoch: Time,
    pm_ra_cosdec_mas_yr: float | None = None,
    pm_dec_mas_yr: float | None = None,
) -> SkyCoord:
    """Build a catalog position with its epoch and, when known, proper motion.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The catalog position at ``epoch``, in degrees (ICRS).
    epoch : `astropy.time.Time`
        The date the catalog gives the position for.
    pm_ra_cosdec_mas_yr : `float`, optional
        Proper motion along right ascension (already multiplied by the cosine
        of the declination, as Gaia gives it), in milliarcseconds per year.
    pm_dec_mas_yr : `float`, optional
        Proper motion along declination, in milliarcseconds per year.

    Returns
    -------
    sky : `astropy.coordinates.SkyCoord`
        The position. It carries the proper motion only when both values
        are finite numbers.
    """
    has_motion = (
        pm_ra_cosdec_mas_yr is not None
        and pm_dec_mas_yr is not None
        and math.isfinite(pm_ra_cosdec_mas_yr)
        and math.isfinite(pm_dec_mas_yr)
    )
    if not has_motion:
        return SkyCoord(ra_deg * u.deg, dec_deg * u.deg, obstime=epoch)
    return SkyCoord(
        ra_deg * u.deg,
        dec_deg * u.deg,
        pm_ra_cosdec=pm_ra_cosdec_mas_yr * u.mas / u.yr,
        pm_dec=pm_dec_mas_yr * u.mas / u.yr,
        obstime=epoch,
    )
