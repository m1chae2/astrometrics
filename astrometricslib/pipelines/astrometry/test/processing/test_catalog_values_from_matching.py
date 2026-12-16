"""Tests that a catalog match keeps our position and stores the catalog's.

A match used to replace the star's position with the catalog's. Now the star
keeps the position we measured through the plate solution, and the catalog
position (with the proper motion when the row has one) goes into the star's
`catalog` values (#239, step 3f).
"""

from unittest.mock import MagicMock

import astropy.units as u
import pytest
from astropy.table import Column, MaskedColumn, Table
from astropy.time import Time

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import read_proper_motion
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier

MEASURED = (279.2350, 38.7840)
CATALOG = (279.23473, 38.78369)


def _identifier() -> StarIdentifier:
    """Build a star identifier with a mocked configuration.

    Returns
    -------
    identifier : `StarIdentifier`
        The identifier.
    """
    config = MagicMock()
    config.get_value.return_value = None
    return StarIdentifier(config=config)


def _simbad_row(with_motion: bool) -> Table:
    """Build a one-row SIMBAD answer, with or without proper motion.

    Parameters
    ----------
    with_motion : `bool`
        Add the ``pmra`` and ``pmdec`` columns.

    Returns
    -------
    table : `astropy.table.Table`
        The answer.
    """
    columns = {
        "main_id": Column(["* alf Lyr"], dtype=object),
        "ids": Column(["NAME Vega|* alf Lyr"], dtype=object),
        "sp_type": MaskedColumn(["A0Va"], mask=[False], dtype=object),
        "V": MaskedColumn([0.03], mask=[False]),
        "B": MaskedColumn([0.03], mask=[False]),
    }
    if with_motion:
        columns["pmra"] = Column([200.94])
        columns["pmdec"] = Column([286.23])
    return Table(columns)


def test_simbad_match_keeps_our_position_and_stores_the_catalog_one() -> None:
    """The star keeps our position; catalog.sky is SIMBAD's."""
    star = StellarObject()
    _identifier()._apply_simbad_match(star, _simbad_row(True)[0], *CATALOG, measured_position=MEASURED)
    assert star.right_ascension == pytest.approx(MEASURED[0])
    assert star.declination == pytest.approx(MEASURED[1])
    assert star.is_catalog_identified is True
    catalog = star.catalog
    assert catalog is not None
    assert catalog.source == "SIMBAD"
    assert catalog.sky.ra.deg == pytest.approx(CATALOG[0])
    assert catalog.sky.obstime == Time(2000.0, format="jyear")
    assert catalog.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(200.94)
    assert catalog.spectral_type == "A0Va"
    assert catalog.band == "V"
    assert catalog.mag == pytest.approx(0.03)


def test_simbad_match_without_motion_columns_has_no_proper_motion() -> None:
    """A SIMBAD answer that does not carry the motion leaves it out."""
    star = StellarObject()
    _identifier()._apply_simbad_match(star, _simbad_row(False)[0], *CATALOG, measured_position=MEASURED)
    assert star.catalog is not None
    assert not star.catalog.sky.frame.data.differentials


def test_a_match_with_no_measured_position_takes_the_catalog_one() -> None:
    """A caller that gives no measured position gets the old behavior."""
    star = StellarObject()
    _identifier()._apply_simbad_match(star, _simbad_row(False)[0], *CATALOG)
    assert star.right_ascension == pytest.approx(CATALOG[0])


def test_gaia_match_keeps_our_position_and_stores_the_2016_position() -> None:
    """The Gaia position is stored for epoch 2016.0 with the proper motion."""
    table = Table({
        "designation": Column(["Gaia DR3 1234567890"], dtype=object),
        "phot_g_mean_mag": MaskedColumn([12.5], mask=[False]),
        "ra": Column([250.7600]),
        "dec": Column([36.7200]),
        "pmra": Column([10.0]),
        "pmdec": Column([-5.0]),
    })
    star = StellarObject()
    _identifier()._apply_gaia_match(
        star, table[0], 250.76004, 36.72002, measured_position=(250.7601, 36.7203)
    )
    assert star.right_ascension == pytest.approx(250.7601)
    catalog = star.catalog
    assert catalog is not None
    assert catalog.source == "Gaia DR3"
    assert catalog.sky.ra.deg == pytest.approx(250.76)
    assert catalog.sky.obstime == Time(2016.0, format="jyear")
    assert catalog.sky.pm_dec.to_value(u.mas / u.yr) == pytest.approx(-5.0)
    assert catalog.band == "G"


def test_read_proper_motion_needs_both_finite_values() -> None:
    """Only a row with both motions as numbers gives a proper motion."""
    both = Table({"pmra": [1.0], "pmdec": [2.0]})[0]
    assert read_proper_motion(both) == (1.0, 2.0)
    assert read_proper_motion(Table({"pmra": [1.0]})[0]) == (None, None)
    assert read_proper_motion(Table({"pmra": [1.0], "pmdec": [float("nan")]})[0]) == (None, None)
