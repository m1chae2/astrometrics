"""Purpose: Tell how a star id can be looked up, and read its position.

Description: Shared by the SIMBAD and variable-star backfill scripts so
neither script has to import the other.
"""

from enum import StrEnum

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.utilities.gaia_record_ids import GAIA_DR3_PREFIX

# The id given to a Gaia star with no source number: made from its position.
_SYNTHETIC_GAIA_PREFIX = f"{GAIA_DR3_PREFIX}J"
_POSITION_ONLY_PREFIX = "FIELD_J"


class StarKind(StrEnum):
    """How a star's id can be looked up in SIMBAD."""

    SIMBAD_NAME = "simbad_name"
    GAIA_SOURCE = "gaia_source"
    SKIPPED = "skipped"


def kind_of_star_id(star_id: str) -> StarKind:
    """Say how a star's id can be looked up in SIMBAD.

    Parameters
    ----------
    star_id : `str`
        The star's id in the catalog.

    Returns
    -------
    kind : `StarKind`
        ``GAIA_SOURCE`` for a Gaia DR3 source number, ``SKIPPED`` for ids that
        carry no identity (position-only and made-up Gaia ids), and
        ``SIMBAD_NAME`` for everything else.
    """
    if star_id.startswith(_POSITION_ONLY_PREFIX):
        return StarKind.SKIPPED
    if star_id.startswith(_SYNTHETIC_GAIA_PREFIX):
        return StarKind.SKIPPED
    if star_id.startswith(GAIA_DR3_PREFIX) and star_id[len(GAIA_DR3_PREFIX) :].isdigit():
        return StarKind.GAIA_SOURCE
    return StarKind.SIMBAD_NAME


def stored_position_degrees(star: StellarObject) -> tuple[float, float] | None:
    """Read the position we measured for a star, in degrees.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Right ascension and declination (ICRS) of ``star.sky``, or `None` if
        the star has no usable position.
    """
    sky = star.sky
    if sky is None:
        return None
    try:
        icrs = sky.icrs
        right_ascension = float(icrs.ra.deg)
        declination = float(icrs.dec.deg)
    except TypeError, ValueError, AttributeError:
        return None
    if right_ascension != right_ascension or declination != declination:  # NaN
        return None
    return right_ascension, declination


def position_only_star_id(right_ascension: float, declination: float) -> str:
    """Write the id of a star known only by its sky position.

    The same position always gives the same id, so a later run finds the same
    star, and the prefix shows that no catalog names it.

    Parameters
    ----------
    right_ascension : `float`
        The star's right ascension in decimal degrees.
    declination : `float`
        The star's declination in decimal degrees.

    Returns
    -------
    star_id : `str`
        The id, such as ``FIELD_J299.7668+22.6288``.
    """
    return f"{_POSITION_ONLY_PREFIX}{right_ascension:.4f}{declination:+.4f}"
