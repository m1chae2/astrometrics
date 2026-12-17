"""Purpose: Read a star's position and catalog magnitude from its new records.

Description: A library star keeps where it is in the sky in two places: `sky`
(our own measurement, through the plate solution) and `catalog.sky` (the
position the catalog gives). The old single position held the catalog's value
once a catalog named the star, so `star_position_degrees` prefers the catalog
position and falls back to ours. The old single magnitude held the catalog's
value too, so `star_catalog_magnitude` reads `catalog.mag`.

Nothing here writes to a star.
"""

from typing import Any

import astropy.units as u
from astropy.coordinates import SkyCoord


def star_position_degrees(star: Any) -> tuple[float, float] | None:
    """Give a star's right ascension and declination in degrees.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Right ascension and declination in degrees: the catalog position
        when a catalog named the star, else our measured position. `None`
        when the star has no position.
    """
    catalog = getattr(star, "catalog", None)
    position = catalog.sky if catalog is not None else getattr(star, "sky", None)
    if position is None:
        return None
    return float(position.ra.deg), float(position.dec.deg)


def sky_from_degrees(ra_deg: float, dec_deg: float) -> SkyCoord:
    """Make a sky position for a star that a catalog or a user placed.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        Right ascension and declination in degrees.

    Returns
    -------
    sky : `astropy.coordinates.SkyCoord`
        The position, to give a `StellarObject` as its ``sky``.
    """
    return SkyCoord(ra_deg * u.deg, dec_deg * u.deg)


def star_catalog_magnitude(star: Any) -> float | None:
    """Give a star's catalog magnitude.

    Parameters
    ----------
    star : `StellarObject`
        The star.

    Returns
    -------
    magnitude : `float` or `None`
        The catalog magnitude (V from SIMBAD, G from Gaia DR3), or `None`
        when no catalog gave one.
    """
    catalog = getattr(star, "catalog", None)
    return None if catalog is None else catalog.mag
