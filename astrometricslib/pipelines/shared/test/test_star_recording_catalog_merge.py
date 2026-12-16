"""Tests for the astrometry merge carrying a catalog match to a saved star.

Purpose: a star that is saved already and matched again must get the new
catalog values, and must keep the position we measured. Synthetic stars only.
"""

import pytest

from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import merge_astrometry_stellar_object

_MEASURED_RA = 250.0001
_MEASURED_DEC = 36.0001


def _catalog_values(magnitude: float, ra_deg: float, dec_deg: float) -> CatalogValues:
    """Build SIMBAD catalog values for a synthetic star.

    Returns
    -------
    values : `CatalogValues`
        The values, with the given magnitude and catalog position.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="",
        sky=_catalog_sky(ra_deg, dec_deg, _SIMBAD_EPOCH, None, None),
        mag=magnitude,
        band="V",
    )


def test_rematching_a_saved_star_updates_its_catalog_and_keeps_our_position() -> None:
    """The new catalog values replace the old ones; the position stays ours."""
    saved = StellarObject(
        id="HD 1",
        right_ascension=250.0,
        declination=36.0,
        is_catalog_identified=True,
        catalog=_catalog_values(8.0, 250.0, 36.0),
    )
    updated = StellarObject(
        id="HD 1",
        right_ascension=_MEASURED_RA,
        declination=_MEASURED_DEC,
        is_catalog_identified=True,
        catalog=_catalog_values(7.5, 250.0002, 36.0002),
    )

    merged = merge_astrometry_stellar_object(saved, updated)

    assert merged is saved
    assert merged.catalog.mag == pytest.approx(7.5)
    assert merged.catalog.sky.ra.deg == pytest.approx(250.0002)
    assert (merged.right_ascension, merged.declination) == (_MEASURED_RA, _MEASURED_DEC)


def test_a_position_only_saved_star_becomes_identified_with_a_match() -> None:
    """A saved star with no catalog gets the match's catalog and its flag."""
    saved = StellarObject(id="HD 2", right_ascension=250.0, declination=36.0)
    updated = StellarObject(
        id="HD 2",
        right_ascension=_MEASURED_RA,
        declination=_MEASURED_DEC,
        is_catalog_identified=True,
        catalog=_catalog_values(9.0, 250.0, 36.0),
    )

    merged = merge_astrometry_stellar_object(saved, updated)

    assert merged.catalog is not None
    assert merged.is_catalog_identified


def test_an_update_with_no_match_keeps_the_saved_catalog() -> None:
    """A run that found no match does not erase an earlier catalog."""
    saved = StellarObject(id="HD 3", is_catalog_identified=True, catalog=_catalog_values(8.0, 250.0, 36.0))

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="HD 3"))

    assert merged.catalog.mag == pytest.approx(8.0)
    assert merged.is_catalog_identified
