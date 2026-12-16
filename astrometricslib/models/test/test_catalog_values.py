"""Purpose: Test the catalog values record and its legacy converter.

Description: Uses synthetic stars only. Checks construction, the JSON round
trip, equality, the move to another epoch and `_from_legacy`.
"""

from __future__ import annotations

import astropy.units as u
import pytest
from astropy.coordinates import Angle, SkyCoord
from astropy.time import Time

from astrometricslib.models.catalog_values import (
    CatalogMatch,
    CatalogValues,
    CatalogVariability,
    VsxEntry,
    _from_legacy,
    _sky_at_epoch,
)
from astrometricslib.models.known_variability import KnownVariability
from astrometricslib.models.quality.astrometry_quality import CatalogMatchQuality
from astrometricslib.models.spectral_cross_checks import ReddeningRecord
from astrometricslib.models.stellar_source import StellarObject


def _make_values() -> CatalogValues:
    """Build a record with every field set.

    Returns
    -------
    values : `CatalogValues`
        A synthetic record.
    """
    return CatalogValues(
        source="Gaia DR3",
        job_id="job-1",
        sky=SkyCoord(
            10.0 * u.deg,
            20.0 * u.deg,
            pm_ra_cosdec=100.0 * u.mas / u.yr,
            pm_dec=-50.0 * u.mas / u.yr,
            obstime=Time(2016.0, format="jyear"),
        ),
        aliases=["HD 1"],
        spectral_type="A0V",
        object_types=["*", "EB*"],
        mag=5.0,
        band="G",
        b_minus_v=0.1,
        gaia_source_id=123456789012345678,
        reddening_ebv=0.02,
        variability=CatalogVariability(
            verdict=KnownVariability.KNOWN_VARIABLE,
            catalogs=["SIMBAD", "VSX"],
            gaia_flag=None,
            vsx=VsxEntry(type="EA", bright_mag=2.1, faint_mag=3.4, period_days=2.87, range_checked=True),
        ),
        quality=CatalogMatch(separation=Angle(1.5, u.arcsec), matched_via="gaia"),
    )


def _make_legacy_star(**overrides: object) -> StellarObject:
    """Build a realistic SIMBAD-identified legacy star.

    Parameters
    ----------
    **overrides : `object`
        Field values to change.

    Returns
    -------
    star : `StellarObject`
        The legacy star.
    """
    fields: dict[str, object] = {
        "id": "HD 1",
        "name": "Algol",
        "aliases": ["HD 19356", "HIP 14576"],
        "right_ascension": 47.04,
        "declination": 40.96,
        "magnitude": 2.1,
        "b_minus_v": -0.05,
        "spectral_type": "B8V",
        "is_catalog_identified": True,
        "simbad_object_types": "*|**|EB*|SB*|V*",
        "gaia_variable_flag": "NO_GAIA_MATCH",
        "vsx_variability_type": "EA/SD",
        "vsx_bright_magnitude": 2.1,
        "vsx_faint_magnitude": 3.4,
        "vsx_period_days": 2.867,
        "vsx_magnitude_band": "V",
        "vsx_range_checked": True,
        "catalog_match_quality": CatalogMatchQuality(
            matchedVia="simbad", separationArcsec=2.5, isAmbiguous=True, generatedByJobId="job-9"
        ),
    }
    fields.update(overrides)
    return StellarObject(**fields)


def test_the_record_survives_a_json_round_trip() -> None:
    """The dumped JSON rebuilds an equal record, with the epoch and motion."""
    values = _make_values()
    rebuilt = CatalogValues.model_validate(values.model_dump(mode="json"))
    assert rebuilt == values
    assert rebuilt.sky.obstime.jyear == pytest.approx(2016.0)
    assert rebuilt.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(100.0)


def test_records_with_different_values_are_not_equal() -> None:
    """A changed field makes two records unequal."""
    other = _make_values().model_copy(update={"mag": 6.0})
    assert other != _make_values()


def test_sky_moves_by_the_proper_motion() -> None:
    """Ten years of motion shifts right ascension by about 1 arcsecond."""
    values = _make_values()
    moved = _sky_at_epoch(values.sky, Time(2026.0, format="jyear"))
    shift = (moved.ra - values.sky.ra).to_value(u.arcsec) * 0.9396
    assert shift == pytest.approx(1.0, abs=0.01)
    assert moved.obstime.jyear == pytest.approx(2026.0)


def test_sky_without_proper_motion_only_changes_its_date() -> None:
    """A position with no proper motion keeps its coordinates."""
    sky = SkyCoord(10.0 * u.deg, 20.0 * u.deg, obstime=Time(2000.0, format="jyear"))
    moved = _sky_at_epoch(sky, Time(2026.0, format="jyear"))
    assert moved.ra.deg == pytest.approx(10.0)
    assert moved.obstime.jyear == pytest.approx(2026.0)


def test_a_simbad_star_converts() -> None:
    """A realistic SIMBAD star fills every group of the record."""
    catalog = _from_legacy(_make_legacy_star())
    assert catalog is not None
    assert catalog.source == "SIMBAD"
    assert catalog.job_id == "job-9"
    assert catalog.sky.ra.deg == pytest.approx(47.04)
    assert catalog.object_types == ["*", "**", "EB*", "SB*", "V*"]
    assert (catalog.mag, catalog.band, catalog.spectral_type) == (2.1, "V", "B8V")
    assert catalog.aliases == ["HD 19356", "HIP 14576"]
    assert catalog.variability is not None
    assert catalog.variability.verdict is KnownVariability.KNOWN_VARIABLE
    assert catalog.variability.catalogs == ["SIMBAD", "Gaia DR3", "VSX"]
    assert catalog.variability.vsx is not None
    assert catalog.variability.vsx.period_days == pytest.approx(2.867)
    assert catalog.quality is not None
    assert catalog.quality.separation.to_value(u.arcsec) == pytest.approx(2.5)
    assert catalog.quality.is_ambiguous


def test_a_gaia_star_has_the_gaia_epoch_and_band() -> None:
    """A Gaia star reads G magnitude, J2016.0 and Gaia's reddening."""
    star = _make_legacy_star(
        name="Gaia DR3 1",
        simbad_object_types="",
        gaia_variable_flag="",
        vsx_variability_type="",
        catalog_match_quality=CatalogMatchQuality(matchedVia="gaia", separationArcsec=0.4),
        gaia_dr3_source_id=1,
    )
    star.spectroscopy.reddening = ReddeningRecord(ebv=0.05, ebvSource="Gaia DR3 GSP-Phot E(BP-RP) / 1.339")
    catalog = _from_legacy(star)
    assert catalog is not None
    assert (catalog.source, catalog.band, catalog.gaia_source_id) == ("Gaia DR3", "G", 1)
    assert catalog.sky.obstime.jyear == pytest.approx(2016.0)
    assert catalog.reddening_ebv == pytest.approx(0.05)
    assert catalog.variability is None


def test_a_star_without_catalog_identification_gives_none() -> None:
    """A position-only star has no catalog values."""
    assert _from_legacy(StellarObject(name="FIELD_J1")) is None


def test_missing_magnitude_and_type_become_none() -> None:
    """The old zero magnitude and "Unknown" type mean "none given"."""
    catalog = _from_legacy(_make_legacy_star(magnitude=0, spectral_type="Unknown"))
    assert catalog is not None
    assert catalog.mag is None
    assert catalog.band is None
    assert catalog.spectral_type is None


def test_converted_record_round_trips() -> None:
    """The converted record also survives JSON."""
    catalog = _from_legacy(_make_legacy_star())
    assert catalog is not None
    assert CatalogValues.model_validate(catalog.model_dump(mode="json")) == catalog
