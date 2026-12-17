"""Purpose: Build a star's catalog values from one SIMBAD or Gaia row.

Description: When the astrometry pipeline matches a detected star to its
catalog entry, it calls `catalog_values_from_simbad` or
`catalog_values_from_gaia` with the matched row and the job's id. Each builds
the `CatalogValues` record: the catalog position with its epoch (and the
proper motion when the row has one), the names, spectral type, object types,
magnitude, color and Gaia source id. The builders read a row only. The
catalog's variability verdict and the match quality are filled by the caller.
The naming rules are the pipelines' (`name_simbad_star`), which is why this
module sits with the pipelines and not with the record in
`astrometricslib.models.catalog_values`.
"""

import math
from typing import Any

import numpy as np

from astrometricslib.models.catalog_values import (
    _GAIA_EPOCH,
    _NO_SPECTRAL_TYPE_TEXT,
    _SIMBAD_EPOCH,
    CatalogValues,
    _catalog_sky,
)
from astrometricslib.pipelines.shared.catalog_star_identity import name_simbad_star
from astrometricslib.pipelines.shared.simbad_object_types import (
    read_simbad_object_types,
    simbad_row_identifiers,
)

__all__ = ["catalog_values_from_gaia", "catalog_values_from_simbad"]

_SIMBAD_TYPE_COLUMNS = ("SP_TYPE", "sp_type")
"""The columns of a SIMBAD row that can hold the spectral type."""

_SIMBAD_VISUAL_COLUMNS = ("V", "FLUX_V", "flux_v", "flux(V)")
"""The columns of a SIMBAD row that can hold the V magnitude."""

_SIMBAD_BLUE_COLUMNS = ("B", "FLUX_B", "flux_b", "flux(B)")
"""The columns of a SIMBAD row that can hold the B magnitude."""

_GAIA_G_COLUMNS = ("phot_g_mean_mag", "PHOT_G_MEAN_MAG", "g_mag")
"""The columns of a Gaia row that can hold the G magnitude."""

_GAIA_SOURCE_COLUMNS = ("source_id", "SOURCE_ID", "DESIGNATION", "designation")
"""The columns of a Gaia row that can hold the Gaia DR3 source id."""

_GAIA_REDDENING_COLUMNS = ("ebv", "EBV", "reddening_ebv")
"""The columns of a row that can hold Gaia's dust reddening E(B-V)."""


def _cell(row: Any, names: tuple[str, ...]) -> Any:
    """Read the first usable cell of a catalog row among some column names.

    Parameters
    ----------
    row : `astropy.table.Row` or `~collections.abc.Mapping`
        One row of a SIMBAD or Gaia answer.
    names : `tuple` [`str`]
        The column names to try, in order.

    Returns
    -------
    value : `Any`
        The cell of the first named column that exists and is not masked
        or `None`, with bytes decoded to text; `None` when there is none.
    """
    available = row.colnames if hasattr(row, "colnames") else list(row)
    for name in names:
        if name not in available:
            continue
        value = row[name]
        if value is None or (hasattr(value, "mask") and bool(np.ma.getmaskarray(value).any())):
            continue
        return value.decode("utf-8") if isinstance(value, bytes) else value
    return None


def _finite_float(value: Any) -> float | None:
    """Read a catalog cell as a finite number.

    Parameters
    ----------
    value : `Any`
        A cell, or `None`.

    Returns
    -------
    number : `float` or `None`
        The number, `None` for a missing, masked or non-finite value.
    """
    if value is None or np.ma.is_masked(value):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def _row_position(row: Any, ra_deg: float | None, dec_deg: float | None) -> tuple[float, float]:
    """Find the catalog position of a row, in degrees.

    Parameters
    ----------
    row : `astropy.table.Row`
        The catalog row. Its ``ra`` and ``dec`` columns (any case) are read
        when they are numbers in degrees.
    ra_deg, dec_deg : `float`, optional
        The position when the caller has already read it from the row (a
        SIMBAD answer gives sexagesimal text, which the caller parses). It
        wins over the row.

    Returns
    -------
    ra_deg, dec_deg : `float`
        The position in degrees (ICRS).

    Raises
    ------
    ValueError
        If neither the arguments nor the row give a position.
    """
    if ra_deg is not None and dec_deg is not None:
        return float(ra_deg), float(dec_deg)
    columns = {name.lower(): name for name in row.colnames}
    ra = _finite_float(row[columns["ra"]]) if "ra" in columns else None
    dec = _finite_float(row[columns["dec"]]) if "dec" in columns else None
    if ra is None or dec is None:
        message = "The catalog row has no position in degrees and none was given."
        raise ValueError(message)
    return ra, dec


def _row_proper_motion(row: Any) -> tuple[float | None, float | None]:
    """Read a catalog row's proper motion in milliarcseconds per year.

    Parameters
    ----------
    row : `astropy.table.Row`
        The catalog row.

    Returns
    -------
    pm_ra_cosdec, pm_dec : `float` or `None`
        The motion along right ascension (with the cosine of the declination
        included) and along declination; both `None` unless the row has both
        as finite numbers.
    """
    columns = {name.lower(): name for name in row.colnames}
    if "pmra" not in columns or "pmdec" not in columns:
        return None, None
    pm_ra = _finite_float(row[columns["pmra"]])
    pm_dec = _finite_float(row[columns["pmdec"]])
    if pm_ra is None or pm_dec is None:
        return None, None
    return pm_ra, pm_dec


def catalog_values_from_simbad(
    row: Any, job_id: str, *, ra_deg: float | None = None, dec_deg: float | None = None
) -> CatalogValues:
    """Build the catalog values of a star from one SIMBAD row.

    The position is epoch J2000.0, with the proper motion when the row has
    one. The names come from the shared naming rule, so the aliases match the
    star's saved name. The catalog's variability verdict and the match
    quality are not in a SIMBAD row; the caller fills them (``variability``
    and ``quality``) after the other catalogs answer. A row with no position
    and no ``ra_deg`` and ``dec_deg`` makes the builder raise `ValueError`.

    Parameters
    ----------
    row : `astropy.table.Row`
        One row of a SIMBAD answer.
    job_id : `str`
        The job that matched the star.
    ra_deg, dec_deg : `float`, optional
        SIMBAD's position when the caller already parsed it from the row.
        Without them the row's ``ra`` and ``dec`` columns must be numbers in
        degrees.

    Returns
    -------
    catalog : `CatalogValues`
        The record, with ``source="SIMBAD"`` and ``band="V"``.
    """
    main_id, identifiers = simbad_row_identifiers(row)
    names = name_simbad_star(main_id or "Unknown", identifiers)
    spectral_type = _cell(row, _SIMBAD_TYPE_COLUMNS)
    spectral_text = str(spectral_type).strip() if spectral_type is not None else ""
    magnitude = _finite_float(_cell(row, _SIMBAD_VISUAL_COLUMNS))
    blue = _finite_float(_cell(row, _SIMBAD_BLUE_COLUMNS))
    ra, dec = _row_position(row, ra_deg, dec_deg)
    return CatalogValues(
        source="SIMBAD",
        job_id=job_id,
        sky=_catalog_sky(ra, dec, _SIMBAD_EPOCH, *_row_proper_motion(row)),
        aliases=list(names.aliases),
        spectral_type=None if spectral_text in {"", _NO_SPECTRAL_TYPE_TEXT} else spectral_text,
        object_types=[text for text in read_simbad_object_types(row).split("|") if text],
        mag=magnitude,
        band="V" if magnitude is not None else None,
        b_minus_v=blue - magnitude if blue is not None and magnitude is not None else None,
        gaia_source_id=names.gaia_source_id,
    )


def catalog_values_from_gaia(
    row: Any, job_id: str, *, ra_deg: float | None = None, dec_deg: float | None = None
) -> CatalogValues:
    """Build the catalog values of a star from one Gaia DR3 row.

    The position is epoch J2016.0 with the proper motion when the row has
    one. A row with no proper motion gives the position the caller passes,
    labeled J2016.0, with no motion. A row with no position and no ``ra_deg``
    and ``dec_deg`` makes the builder raise `ValueError`.

    Parameters
    ----------
    row : `astropy.table.Row`
        One row of a Gaia DR3 table.
    job_id : `str`
        The job that matched the star.
    ra_deg, dec_deg : `float`, optional
        The position to use when the row has no proper motion (the caller's
        position for the star at the image's date). Without them the row's
        ``ra`` and ``dec`` columns must be numbers in degrees.

    Returns
    -------
    catalog : `CatalogValues`
        The record, with ``source="Gaia DR3"`` and ``band="G"``.
    """
    pm_ra, pm_dec = _row_proper_motion(row)
    columns = {name.lower(): name for name in row.colnames}
    row_ra = _finite_float(row[columns["ra"]]) if "ra" in columns else None
    row_dec = _finite_float(row[columns["dec"]]) if "dec" in columns else None
    if pm_ra is not None and row_ra is not None and row_dec is not None:
        ra, dec = row_ra, row_dec
    else:
        ra, dec = _row_position(row, ra_deg, dec_deg)
        pm_ra = pm_dec = None
    source = _cell(row, _GAIA_SOURCE_COLUMNS)
    digits = "".join(character for character in str(source or "").split()[-1:][0] if character.isdigit())
    magnitude = _finite_float(_cell(row, _GAIA_G_COLUMNS))
    return CatalogValues(
        source="Gaia DR3",
        job_id=job_id,
        sky=_catalog_sky(ra, dec, _GAIA_EPOCH, pm_ra, pm_dec),
        mag=magnitude,
        band="G" if magnitude is not None else None,
        gaia_source_id=int(digits) if digits else None,
        reddening_ebv=_finite_float(_cell(row, _GAIA_REDDENING_COLUMNS)),
    )
