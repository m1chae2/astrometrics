"""Purpose: Test the catalog values record.

Description: Uses synthetic stars only. Checks construction, the JSON round
trip, equality, the move to another epoch.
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
    _sky_at_epoch,
)
from astrometricslib.models.known_variability import KnownVariability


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
