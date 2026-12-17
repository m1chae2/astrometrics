"""Tests that a catalog match keeps our position and stores the catalog's.

A match used to replace the star's position with the catalog's. Now the star
keeps the position we measured through the plate solution (``sky``), and the
catalog position (with the proper motion when the row has one) and the match
quality go into the star's `catalog` values (#239).
"""

from unittest.mock import MagicMock

import astropy.units as u
import pytest
from astropy.table import Column, MaskedColumn, Table
from astropy.time import Time
from astropy.wcs import WCS

from astrometricslib.models.stellar_source import StellarObject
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
        "otype": Column(["*"], dtype=object),
        "V": MaskedColumn([0.03], mask=[False]),
        "B": MaskedColumn([0.03], mask=[False]),
    }
    if with_motion:
        columns["pmra"] = Column([200.94])
        columns["pmdec"] = Column([286.23])
    return Table(columns)


def test_simbad_match_stores_the_catalog_position_and_the_match_quality() -> None:
    """catalog.sky is SIMBAD's, with its epoch, motion and match quality."""
    star = StellarObject()
    _identifier()._apply_simbad_match(star, _simbad_row(True)[0], *CATALOG, 0.42, is_ambiguous=True)
    catalog = star.catalog
    assert catalog is not None
    assert catalog.source == "SIMBAD"
    assert catalog.sky.ra.deg == pytest.approx(CATALOG[0])
    assert catalog.sky.obstime == Time(2000.0, format="jyear")
    assert catalog.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(200.94)
    assert catalog.spectral_type == "A0Va"
    assert catalog.band == "V"
    assert catalog.mag == pytest.approx(0.03)
    assert catalog.quality is not None
    assert catalog.quality.matched_via == "simbad"
    assert catalog.quality.separation.to_value(u.arcsec) == pytest.approx(0.42)
    assert catalog.quality.is_ambiguous is True


def test_simbad_match_does_not_touch_our_measured_position() -> None:
    """A match leaves ``sky`` alone, so the star keeps what we measured."""
    identifier = _identifier()
    star = identifier._build_stellar_objects_from_sources([{"xcentroid": 1.0, "ycentroid": 2.0}])[0]
    identifier._set_measured_sky(star, *MEASURED)

    identifier._apply_simbad_match(star, _simbad_row(False)[0], *CATALOG, 0.1)

    assert star.sky.ra.deg == pytest.approx(MEASURED[0])
    assert star.sky.dec.deg == pytest.approx(MEASURED[1])


def test_simbad_match_without_motion_columns_has_no_proper_motion() -> None:
    """A SIMBAD answer that does not carry the motion leaves it out."""
    star = StellarObject()
    _identifier()._apply_simbad_match(star, _simbad_row(False)[0], *CATALOG, 0.1)
    assert star.catalog is not None
    assert not star.catalog.sky.frame.data.differentials


def test_simbad_match_gives_the_catalog_variability_of_its_object_types() -> None:
    """A SIMBAD eclipsing-binary type gives the verdict "known variable"."""
    table = _simbad_row(False)
    table["otype"] = Column(["*"], dtype=object)
    table["otypes"] = Column(["*|EB*|V*"], dtype=object)
    star = StellarObject()

    _identifier()._apply_simbad_match(star, table[0], *CATALOG, 0.1)

    assert star.catalog.variability is not None
    assert star.catalog.variability.verdict == "known_variable"
    assert star.catalog.variability.catalogs == ["SIMBAD"]


def test_the_measured_position_has_the_stack_time_and_the_solvers_error() -> None:
    """``sky`` has the stack's mid-time; ``sky_err`` is the fit residual."""
    identifier = _identifier()
    identifier.stack_mid_time = Time("2026-10-02T04:30:00", scale="utc")
    identifier.plate_solve_fit_residual_rms_arcsec = 0.8
    star = StellarObject()

    identifier._set_measured_sky(star, *MEASURED)

    assert star.sky.ra.deg == pytest.approx(MEASURED[0])
    assert star.sky.obstime == identifier.stack_mid_time
    assert star.sky_err.to_value(u.arcsec) == pytest.approx(0.8)


def test_the_position_error_stays_unknown_when_the_solver_gave_none() -> None:
    """With no fit residual (a header sky map) there is no ``sky_err``."""
    identifier = _identifier()
    star = StellarObject()

    identifier._set_measured_sky(star, *MEASURED)

    assert star.sky_err is None
    assert star.sky.obstime is None


def test_projecting_the_stars_places_each_one_on_the_sky() -> None:
    """Each star that projects gets ``sky`` from its pixel position."""
    identifier = _identifier()
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [MEASURED[0], MEASURED[1]]
    wcs.wcs.crpix = [1.0, 1.0]
    wcs.wcs.cdelt = [-0.001, 0.001]
    stars = identifier._build_stellar_objects_from_sources([
        {"xcentroid": 0.0, "ycentroid": 0.0, "flux": 10.0},
        {"xcentroid": 100.0, "ycentroid": 0.0, "flux": 5.0},
        {"flux": 1.0},
    ])

    positions, *_ = identifier._project_stars_to_sky(stars, wcs, MEASURED[0], MEASURED[1])

    assert len(positions) == 2
    assert stars[0].sky.ra.deg == pytest.approx(MEASURED[0])
    assert stars[1].sky.ra.deg < MEASURED[0]
    assert stars[2].sky is None


def test_gaia_match_stores_the_2016_position_and_the_match_quality() -> None:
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
    _identifier()._apply_gaia_match(star, table[0], 250.76004, 36.72002, 0.7)
    catalog = star.catalog
    assert catalog is not None
    assert (star.id, star.name) == ("Gaia DR3 1234567890", "Gaia DR3 1234567890")
    assert catalog.source == "Gaia DR3"
    assert catalog.sky.ra.deg == pytest.approx(250.76)
    assert catalog.sky.obstime == Time(2016.0, format="jyear")
    assert catalog.sky.pm_dec.to_value(u.mas / u.yr) == pytest.approx(-5.0)
    assert catalog.band == "G"
    assert catalog.gaia_source_id == 1234567890
    assert catalog.quality.matched_via == "gaia"
    assert catalog.quality.is_ambiguous is False


def test_the_stack_mid_time_is_halfway_between_the_first_and_last_frame() -> None:
    """A stack's middle is halfway from ``DATE-OBS`` to ``DATE-END``."""
    from astropy.io import fits

    from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import read_stack_mid_time

    stack = fits.Header({
        "DATE-OBS": "2026-10-02T04:00:00",
        "DATE-END": "2026-10-02T06:00:00",
        "STACKCNT": 20,
    })
    frame = fits.Header({"DATE-OBS": "2026-10-02T04:00:00", "EXPTIME": 60.0})
    undated = fits.Header({"EXPTIME": 60.0})

    assert (read_stack_mid_time(stack) - Time("2026-10-02T05:00:00", scale="utc")).sec == pytest.approx(
        0.0, abs=1e-3
    )
    assert (read_stack_mid_time(frame) - Time("2026-10-02T04:00:30", scale="utc")).sec == pytest.approx(
        0.0, abs=1e-3
    )
    assert read_stack_mid_time(undated) is None
    assert read_stack_mid_time(None) is None
