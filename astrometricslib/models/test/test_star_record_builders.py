"""Purpose: Test the builders that pipelines call to make a star's records.

Description: `build_light_curve` makes the light-curve table from arrays and a
frame table, `catalog_values_from_simbad` and `catalog_values_from_gaia` make
the catalog values from one catalog row, and `build_stellar_spectrum` makes
a spectrum record from arrays and the finished sub-records. The tests use
small synthetic rows and arrays only.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.table import Table
from astropy.time import Time

from astrometricslib.models.catalog_values import _GAIA_EPOCH, _SIMBAD_EPOCH
from astrometricslib.models.light_curve import LIGHT_CURVE_COLUMNS, build_light_curve
from astrometricslib.models.stellar_spectrum import (
    EXTRA_ARRAYS_KEY,
    SpectrumClassification,
    build_stellar_spectrum,
)
from astrometricslib.pipelines.shared.catalog_values_from_rows import (
    catalog_values_from_gaia,
    catalog_values_from_simbad,
)


def _arrays(count: int) -> dict[str, np.ndarray]:
    """Give the number arrays `build_light_curve` takes.

    Parameters
    ----------
    count : `int`
        The number of rows.

    Returns
    -------
    arrays : `dict` [`str`, `numpy.ndarray`]
        Each array, by keyword name.
    """
    return {
        "flux": np.array([100.0, 0.0, -3.0, 50.0])[:count],
        "flux_err": np.full(count, 2.0),
        "normalized_flux": np.ones(count),
        "normalized_flux_err": np.full(count, 0.01),
        "detrended_flux": np.ones(count),
        "detrended_flux_err": np.full(count, 0.01),
        "airmass": np.full(count, 1.3),
        "saturated": np.array([False, True, False, False])[:count],
    }


def test_build_light_curve_has_every_declared_column_with_its_unit() -> None:
    """The table has the columns of `LIGHT_CURVE_COLUMNS` and their units."""
    series = build_light_curve(
        Time(2460000.5 + np.arange(4), format="jd", scale="tdb"),
        {"time_basis": "BJD_TDB"},
        {"exposure_s": [60.0] * 4, "frame_path": list("abcd"), "nonlinear": [True, None, False, False]},
        **_arrays(4),
    )
    declared = [name for name, _, _ in LIGHT_CURVE_COLUMNS]
    assert series.colnames == ["time", *declared[1:]]
    for name, unit, _ in LIGHT_CURVE_COLUMNS[1:]:
        if unit:
            assert series[name].unit == u.Unit(unit)
    assert series["mag"][0].value == pytest.approx(-5.0)
    assert np.isnan(series["mag"][1].value) and np.isnan(series["mag"][2].value)
    assert series["mag_err"][0].value == pytest.approx(2.5 / np.log(10) * 2.0 / 100.0)
    assert list(series["frame_path"]) == list("abcd")
    assert list(np.ma.getmaskarray(series["nonlinear"])) == [False, True, False, False]
    assert series.meta["flux_unit"] == "adu / s"
    assert series.meta["mag_kind"] == "instrumental"


def test_build_light_curve_refuses_a_column_of_the_wrong_length() -> None:
    """A frame-table column or an array that is the wrong length is refused."""
    time = Time(2460000.5 + np.arange(4), format="jd", scale="tdb")
    with pytest.raises(ValueError, match="frame-table column"):
        build_light_curve(time, {}, {"frame_path": ["a"]}, **_arrays(4))
    with pytest.raises(ValueError, match="flux_err"):
        build_light_curve(time, {}, {}, **{**_arrays(4), "flux_err": np.ones(3)})


def test_catalog_values_from_a_simbad_row() -> None:
    """SIMBAD values: epoch J2000, V magnitude, B minus V, names and types."""
    row = Table(
        rows=[("HD 1", "HD 1|Gaia DR3 1328045433153485824|* bet Cyg", 10.0, -20.0, "A0V", 5.0, 5.5, "*|V*")],
        names=("main_id", "ids", "ra", "dec", "sp_type", "V", "B", "otypes"),
    )[0]
    values = catalog_values_from_simbad(row, "job-9")
    assert values.source == "SIMBAD"
    assert values.job_id == "job-9"
    assert values.band == "V" and values.mag == pytest.approx(5.0)
    assert values.b_minus_v == pytest.approx(0.5)
    assert values.spectral_type == "A0V"
    assert values.sky.obstime == _SIMBAD_EPOCH
    assert values.sky.ra.deg == pytest.approx(10.0)
    assert values.gaia_source_id == 1328045433153485824
    assert values.object_types == ["*", "V*"]
    assert values.variability is None and values.quality is None


def test_a_simbad_row_with_no_type_or_magnitude_leaves_them_empty() -> None:
    """A masked magnitude and an empty type read as `None`."""
    row = Table(
        rows=[("HD 2", "HD 2", "", np.ma.masked)], names=("main_id", "ids", "sp_type", "V"), masked=True
    )[0]
    values = catalog_values_from_simbad(row, "job", ra_deg=1.0, dec_deg=2.0)
    assert values.spectral_type is None
    assert values.mag is None and values.band is None
    assert values.sky.dec.deg == pytest.approx(2.0)
    with pytest.raises(ValueError, match="no position"):
        catalog_values_from_simbad(row, "job")


def test_catalog_values_from_a_gaia_row_carry_the_proper_motion() -> None:
    """Gaia values: epoch J2016, G magnitude, motion and source id."""
    row = Table(
        rows=[(1328045433153485824, 10.0, -20.0, 100.0, -50.0, 11.5)],
        names=("source_id", "ra", "dec", "pmra", "pmdec", "phot_g_mean_mag"),
    )[0]
    values = catalog_values_from_gaia(row, "job-3")
    assert values.source == "Gaia DR3" and values.band == "G"
    assert values.sky.obstime == _GAIA_EPOCH
    assert values.sky.pm_ra_cosdec.to_value(u.mas / u.yr) == pytest.approx(100.0)
    assert values.gaia_source_id == 1328045433153485824
    assert values.mag == pytest.approx(11.5)


def test_a_gaia_row_without_proper_motion_uses_the_given_position() -> None:
    """With no proper motion the given position is labeled J2016."""
    row = Table(rows=[(7, 11.5)], names=("source_id", "phot_g_mean_mag"))[0]
    values = catalog_values_from_gaia(row, "job", ra_deg=3.0, dec_deg=4.0)
    assert values.sky.ra.deg == pytest.approx(3.0)
    assert values.sky.obstime == _GAIA_EPOCH
    assert not values.sky.frame.data.differentials


def test_build_stellar_spectrum_makes_the_record_and_keeps_extra_arrays() -> None:
    """The record holds a specutils spectrum, its identity and records."""
    wavelength = np.linspace(4000.0, 7000.0, 5)
    flux = np.array([1.0, 1.1, np.nan, 0.9, 1.0])
    spectrum = build_stellar_spectrum(
        wavelength,
        flux,
        np.full(5, 0.05),
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        classification=SpectrumClassification(spectral_type="A0"),
        extra_arrays={"TRAIL_Y": np.arange(5.0)},
    )
    assert spectrum.data.spectral_axis.unit == u.AA
    assert list(spectrum.data.mask) == [False, False, True, False, False]
    assert spectrum.data.uncertainty.array[0] == pytest.approx(0.05)
    assert spectrum.data.meta[EXTRA_ARRAYS_KEY]["TRAIL_Y"][4] == pytest.approx(4.0)
    assert spectrum.classification.spectral_type == "A0"
    assert (spectrum.target_id, spectrum.configuration_id, spectrum.filter) == (
        "M 27",
        "setup-1",
        "Star Analyzer 200",
    )
    assert len(spectrum.features) == 0
    with pytest.raises(ValueError, match="extra array"):
        build_stellar_spectrum(
            wavelength,
            np.ones(5),
            None,
            target_id="t",
            configuration_id="c",
            filter="",
            job_id="j",
            extra_arrays={"TRAIL_Y": np.arange(3.0)},
        )
    with pytest.raises(ValueError, match="brightness"):
        build_stellar_spectrum(
            wavelength, np.ones(3), None, target_id="t", configuration_id="c", filter="", job_id="j"
        )
