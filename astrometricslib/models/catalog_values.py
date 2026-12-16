"""Purpose: Hold what the star catalogs say about one star.

Description: `CatalogValues` is the one place for catalog values: the star's
position in SIMBAD or Gaia DR3, its other names, spectral type, object types,
magnitude, color, Gaia source id, Gaia's dust reddening and whether the
catalogs call it a variable star. Our own measurements never go in here.
When a script compares the catalog position with a position we measured, it
first moves the catalog position to the epoch of our measurement
(`_sky_at_epoch`), because a star with a large proper motion (how fast it
drifts across the sky) moves between the two dates.

`_from_legacy` builds the record from today's `StellarObject` fields, so the
new record can be filled from old data while the old fields still exist.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import astropy.units as u
from astropy.coordinates import Angle, SkyCoord
from astropy.time import Time
from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.models.astropy_fields import AngleField, AstropyRecord, SkyCoordField
from astrometricslib.models.known_variability import KnownVariability, catalogs_consulted

if TYPE_CHECKING:
    from astrometricslib.models.stellar_source import StellarObject

# The epoch of Gaia DR3 positions. Gaia DR3 gives every position at the
# reference epoch J2016.0 (the middle of the survey), together with a proper
# motion to move it to any other date.
_GAIA_EPOCH = Time(2016.0, format="jyear")

# The epoch of SIMBAD positions. SIMBAD gives ICRS coordinates at epoch
# J2000.0 (its own proper motions move them to other dates).
_SIMBAD_EPOCH = Time(2000.0, format="jyear")

# SIMBAD names a star "Unknown" in the legacy record when the catalog gave
# no spectral type. The new record uses `None` instead.
_NO_SPECTRAL_TYPE_TEXT = "Unknown"

# VSX text values that say "no entry", not a variable type.
_VSX_NO_ENTRY_TEXT = frozenset({"", "NOT_IN_VSX"})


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


def _build_vsx_entry(star: StellarObject) -> VsxEntry | None:
    """Read the VSX fields of a legacy star.

    Parameters
    ----------
    star : `StellarObject`
        The legacy star record.

    Returns
    -------
    entry : `VsxEntry`, optional
        The entry, `None` when VSX was never asked or lists no such star.
    """
    if star.vsx_variability_type in _VSX_NO_ENTRY_TEXT:
        return None
    return VsxEntry(
        type=star.vsx_variability_type,
        bright_mag=star.vsx_bright_magnitude,
        faint_mag=star.vsx_faint_magnitude,
        amplitude_mag=star.vsx_amplitude_mag,
        period_days=star.vsx_period_days,
        band=star.vsx_magnitude_band,
        range_checked=star.vsx_range_checked,
    )


def _build_variability(star: StellarObject) -> CatalogVariability | None:
    """Read the variability fields of a legacy star.

    Parameters
    ----------
    star : `StellarObject`
        The legacy star record.

    Returns
    -------
    variability : `CatalogVariability`, optional
        `None` when no catalog was asked.
    """
    if star.known_variability is KnownVariability.UNKNOWN:
        return None
    return CatalogVariability(
        verdict=star.known_variability,
        catalogs=catalogs_consulted(
            star.simbad_object_types, star.gaia_variable_flag, star.vsx_variability_type
        ),
        gaia_flag=star.gaia_variable_flag or None,
        vsx=_build_vsx_entry(star),
    )


def _gaia_reddening(star: StellarObject) -> float | None:
    """Read Gaia's reddening from a legacy star's spectroscopy result.

    Parameters
    ----------
    star : `StellarObject`
        The legacy star record.

    Returns
    -------
    ebv : `float`, optional
        E(B-V) in magnitudes, `None` when there is none or it did not come
        from Gaia.
    """
    reddening = getattr(star.spectroscopy, "reddening", None)
    if reddening is None or "gaia" not in reddening.ebv_source.lower():
        return None
    return float(reddening.ebv)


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


def _is_gaia_star(star: StellarObject) -> bool:
    """Say whether a legacy star was named from Gaia DR3.

    Parameters
    ----------
    star : `StellarObject`
        The legacy star record.

    Returns
    -------
    is_gaia : `bool`
        `True` when the catalog match went through Gaia (or, with no match
        record, the star's name is a Gaia DR3 name).
    """
    quality_old: Any = star.catalog_match_quality
    matched_via = quality_old.matched_via if quality_old is not None else None
    return matched_via == "gaia" or (matched_via is None and star.name.startswith("Gaia DR3"))


def _from_legacy(star: StellarObject, catalog_sky: SkyCoord | None = None) -> CatalogValues | None:
    """Build the catalog record from a legacy star's fields.

    Parameters
    ----------
    star : `StellarObject`
        The legacy star record. For a catalog-identified star its
        ``right_ascension`` and ``declination`` are the catalog's position.
    catalog_sky : `astropy.coordinates.SkyCoord`, optional
        The catalog position, already built with the right epoch. A caller
        that converts many stars builds all the positions in one batch and
        passes each one here, which is much faster than building one per
        star.

    Returns
    -------
    catalog : `CatalogValues`, optional
        The record, `None` when the star has no catalog identification or no
        position.
    """
    if not star.is_catalog_identified or star.right_ascension is None or star.declination is None:
        return None
    quality_old: Any = star.catalog_match_quality
    matched_via = quality_old.matched_via if quality_old is not None else None
    is_gaia = _is_gaia_star(star)
    epoch = _GAIA_EPOCH if is_gaia else _SIMBAD_EPOCH
    # Today's record keeps no proper motion, so a Gaia position carries only
    # its epoch.
    sky = catalog_sky
    if sky is None:
        sky = SkyCoord(float(star.right_ascension) * u.deg, float(star.declination) * u.deg, obstime=epoch)
    has_magnitude = isinstance(star.magnitude, int | float) and not isinstance(star.magnitude, bool)
    magnitude = float(star.magnitude) if has_magnitude and star.magnitude != 0 else None
    spectral_type = star.spectral_type.strip()
    quality = None
    if quality_old is not None and quality_old.separation_arcsec is not None:
        quality = CatalogMatch(
            separation=Angle(quality_old.separation_arcsec, u.arcsec),
            matched_via=matched_via,
            is_ambiguous=quality_old.is_ambiguous,
        )
    return CatalogValues(
        source="Gaia DR3" if is_gaia else "SIMBAD",
        job_id=(quality_old.generated_by_job_id if quality_old is not None else None) or "",
        sky=sky,
        aliases=list(star.aliases),
        spectral_type=None if spectral_type in {"", _NO_SPECTRAL_TYPE_TEXT} else spectral_type,
        object_types=[text for text in star.simbad_object_types.split("|") if text],
        mag=magnitude,
        band=("G" if is_gaia else "V") if magnitude is not None else None,
        b_minus_v=star.b_minus_v,
        gaia_source_id=star.gaia_dr3_source_id,
        reddening_ebv=_gaia_reddening(star),
        variability=_build_variability(star),
        quality=quality,
    )
