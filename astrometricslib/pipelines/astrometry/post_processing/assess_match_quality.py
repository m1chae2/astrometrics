"""Build a star's `CatalogMatch` from its own catalog match.

The logic here does nothing SIMBAD/Gaia matching didn't already compute
-- it just wraps that computation's own separation/ambiguity signal in a
real, typed object instead of letting it evaporate into a batch average
or a silent tie-break. See `CatalogMatch`'s own docstring. The record goes
on the star's catalog values (``star.catalog.quality``).
"""

import astropy.units as u
from astropy.coordinates import Angle

from astrometricslib.models.catalog_values import CatalogMatch


def assess_match_quality(
    matched_via: str, separation_arcsec: float, is_ambiguous: bool = False
) -> CatalogMatch:
    """Wrap one star's catalog-match separation and ambiguity into a record.

    Parameters
    ----------
    matched_via : `str`
        Which catalog resolved this star: ``"simbad"`` or ``"gaia"``.
    separation_arcsec : `float`
        How far this star's detected position sits from the catalog
        entry it was matched to, in arcseconds.
    is_ambiguous : `bool`, optional
        Whether two or more catalog entries were too close together to
        tell apart, and the brightest was chosen. Default `False`.

    Returns
    -------
    match_quality : `CatalogMatch`
        The per-star record to store as ``StellarObject.catalog.quality``.
    """
    return CatalogMatch(
        separation=Angle(separation_arcsec, u.arcsec),
        matched_via=matched_via,
        is_ambiguous=is_ambiguous,
    )
