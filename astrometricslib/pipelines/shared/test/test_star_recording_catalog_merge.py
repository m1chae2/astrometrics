"""Tests for the astrometry merge carrying a catalog match to a saved star.

Purpose: a star that is saved already and matched again must get the new
catalog values, and must keep the position we measured. Synthetic stars only.
"""

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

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
        id="HD 1", sky=SkyCoord(250.0 * u.deg, 36.0 * u.deg), catalog=_catalog_values(8.0, 250.0, 36.0)
    )
    updated = StellarObject(
        id="HD 1",
        sky=SkyCoord(_MEASURED_RA * u.deg, _MEASURED_DEC * u.deg),
        catalog=_catalog_values(7.5, 250.0002, 36.0002),
    )

    merged = merge_astrometry_stellar_object(saved, updated)

    assert merged is saved
    assert merged.catalog.mag == pytest.approx(7.5)
    assert merged.catalog.sky.ra.deg == pytest.approx(250.0002)
    assert (merged.sky.ra.deg, merged.sky.dec.deg) == pytest.approx((_MEASURED_RA, _MEASURED_DEC))


def test_a_position_only_saved_star_gets_the_catalog_values_of_a_match() -> None:
    """A saved star with no catalog gets the match's catalog values."""
    saved = StellarObject(id="HD 2", sky=SkyCoord(250.0 * u.deg, 36.0 * u.deg))
    updated = StellarObject(
        id="HD 2",
        sky=SkyCoord(_MEASURED_RA * u.deg, _MEASURED_DEC * u.deg),
        catalog=_catalog_values(9.0, 250.0, 36.0),
    )

    merged = merge_astrometry_stellar_object(saved, updated)

    assert merged.catalog is not None
    assert merged.catalog.mag == pytest.approx(9.0)


def test_an_update_with_no_match_keeps_the_saved_catalog() -> None:
    """A run that found no match does not erase an earlier catalog."""
    saved = StellarObject(id="HD 3", catalog=_catalog_values(8.0, 250.0, 36.0))

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="HD 3"))

    assert merged.catalog.mag == pytest.approx(8.0)


def _saved_simbad_values() -> CatalogValues:
    """Build the saved SIMBAD values of a star: type, object types, aliases.

    Returns
    -------
    values : `CatalogValues`
        SIMBAD values with a spectral type, object types, a magnitude and
        a reddening.
    """
    return CatalogValues(
        source="SIMBAD",
        job_id="old",
        sky=_catalog_sky(250.0, 36.0, _SIMBAD_EPOCH, None, None),
        aliases=["HD 7"],
        spectral_type="A0V",
        object_types=["*", "EB*"],
        mag=5.0,
        band="V",
        reddening_ebv=0.02,
    )


def _gaia_only_values() -> CatalogValues:
    """Build the Gaia-only values a run makes when SIMBAD cannot be reached.

    Returns
    -------
    values : `CatalogValues`
        Gaia values with no spectral type, object types or reddening.
    """
    return CatalogValues(
        source="Gaia DR3",
        job_id="new",
        sky=_catalog_sky(250.0002, 36.0002, _SIMBAD_EPOCH, None, None),
        mag=5.2,
        band="G",
        gaia_source_id=123,
    )


def test_a_gaia_only_update_keeps_the_saved_simbad_values() -> None:
    """Values SIMBAD gave stay when the new run could not reach SIMBAD."""
    saved = StellarObject(id="HD 7", name="Vega", catalog=_saved_simbad_values())
    updated = StellarObject(id="HD 7", name="HD 7", catalog=_gaia_only_values())

    merged = merge_astrometry_stellar_object(saved, updated)

    assert merged.name == "Vega"
    assert merged.catalog.spectral_type == "A0V"
    assert merged.catalog.object_types == ["*", "EB*"]
    assert merged.catalog.source == "SIMBAD + Gaia DR3"
    assert merged.catalog.reddening_ebv == pytest.approx(0.02)
    assert merged.catalog.gaia_source_id == 123
    assert merged.catalog.job_id == "new"


def test_new_real_values_replace_the_saved_ones() -> None:
    """A fresh answer with values still updates the star."""
    saved = StellarObject(id="HD 7", catalog=_saved_simbad_values())
    new_values = _gaia_only_values().model_copy(
        update={"spectral_type": "B9V", "object_types": ["*"], "reddening_ebv": 0.05}
    )

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="HD 7", catalog=new_values))

    assert merged.catalog.spectral_type == "B9V"
    assert merged.catalog.object_types == ["*"]
    assert merged.catalog.reddening_ebv == pytest.approx(0.05)
    assert merged.catalog.mag == pytest.approx(5.2)
    assert merged.catalog.band == "G"


def test_a_missing_magnitude_keeps_the_saved_magnitude_and_band() -> None:
    """A zero magnitude means the catalog gave none; the saved pair stays."""
    saved = StellarObject(id="HD 7", catalog=_saved_simbad_values())
    new_values = _gaia_only_values().model_copy(update={"mag": 0.0})

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="HD 7", catalog=new_values))

    assert (merged.catalog.mag, merged.catalog.band) == (5.0, "V")


def test_sources_combine_without_repeats() -> None:
    """The same catalog twice shows once; a new one is added after."""
    saved = StellarObject(
        id="HD 7", catalog=_saved_simbad_values().model_copy(update={"source": "Gaia DR3 + Skiff B/mk"})
    )
    new_values = _gaia_only_values().model_copy(update={"source": "Gaia DR3 + SIMBAD"})

    merged = merge_astrometry_stellar_object(saved, StellarObject(id="HD 7", catalog=new_values))

    assert merged.catalog.source == "Gaia DR3 + Skiff B/mk + SIMBAD"
