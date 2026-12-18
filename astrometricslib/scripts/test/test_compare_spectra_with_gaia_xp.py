"""Purpose: Tests for the script that compares stored spectra with Gaia XP.

Description: The script reads a target's stars from the catalog, compares each
stored response-corrected spectrum with its Gaia XP spectrum and prints a
table. These tests give it a catalog stand-in holding three stars made from a
Pickles template with a known tilt, a fake Gaia XP driver, and a star with no
Gaia id, and check the numbers in the table and the run summary. No catalog
database and no network are used.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.api.test.star_library_support import catalog_values
from astrometricslib.models.page import Page
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    InstrumentResponseRecord,
    SpectrumCalibration,
    build_stellar_spectrum,
)
from astrometricslib.models.target import Target
from astrometricslib.scripts import compare_spectra_with_gaia_xp as script
from astrometricslib.test.synthetic.gaia_xp_spectra import (
    CAMERA_NAME,
    FakeGaiaXpDriver,
    make_calibrated_spectrum,
    make_xp_spectrum,
)

TILT_PERCENT_PER_1000_ANGSTROM = 4.0


def make_star(star_id: str, tilt: float, source_id: int | None) -> StellarObject:
    """Build a catalog star with a stored, response-corrected spectrum.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    tilt : `float`
        The tilt put into the spectrum, in percent per 1000 Angstroms.
    source_id : `int` or `None`
        The star's stored Gaia DR3 source id.

    Returns
    -------
    star : `StellarObject`
        A star whose spectrum is a G2V template with that tilt.
    """
    wavelength, intensity = make_calibrated_spectrum("G2V", tilt_percent_per_1000_angstrom=tilt)
    spectrum = build_stellar_spectrum(
        wavelength,
        intensity,
        None,
        target_id="Test Target",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        calibration=SpectrumCalibration(instrument_response=InstrumentResponseRecord(is_applied=True)),
    )
    catalog = catalog_values(299.9, 22.7).model_copy(update={"gaia_source_id": source_id})
    return StellarObject(id=star_id, catalog=catalog, spectra=[spectrum])


class FakeCatalog:
    """A catalog stand-in holding a few stars.

    Parameters
    ----------
    stars : `list` [`StellarObject`]
        The stars it holds.
    """

    def __init__(self, stars: list[StellarObject]) -> None:
        """Keep the stars by id.

        Parameters
        ----------
        stars : `list` [`StellarObject`]
            The stars it holds.
        """
        self.stars = {star.id: star for star in stars}

    def query(self, **_arguments: object) -> Page[StellarObject]:
        """Give a row for every star, like `StellarCatalog.query`.

        The rows are whole stars here; the script reads only their ids.

        Returns
        -------
        page : `Page` [`StellarObject`]
            Every star it holds.
        """
        return Page[StellarObject].of(list(self.stars.values()))

    def get(self, star_id: str) -> StellarObject:
        """Give one whole star, like `StellarCatalog.get`.

        Parameters
        ----------
        star_id : `str`
            The star's id.

        Returns
        -------
        star : `StellarObject`
            The star with that id.
        """
        return self.stars[star_id]


def make_astrometrics(stars: list[StellarObject]) -> SimpleNamespace:
    """Build the part of `Astrometrics` the script uses.

    Returns
    -------
    astrometrics : `types.SimpleNamespace`
        With a catalog and a config that names the test camera.
    """
    return SimpleNamespace(
        stars=FakeCatalog(stars),
        targets=SimpleNamespace(get=lambda target_id, **_: Target(id=target_id)),
        config=SimpleNamespace(get_primary_camera_name=lambda: CAMERA_NAME),
    )


def test_each_star_is_compared_and_the_report_has_the_band_table() -> None:
    """The report lists each star's tilt and the median ratio per band."""
    stars = [make_star(f"HD {index}", TILT_PERCENT_PER_1000_ANGSTROM, 1000 + index) for index in range(3)]
    driver = FakeGaiaXpDriver({1000 + index: make_xp_spectrum("G2V") for index in range(3)})

    results = script.compare_target(make_astrometrics(stars), "Test Target", driver)

    assert [star_id for star_id, _comparison in results] == ["HD 0", "HD 1", "HD 2"]
    for _star_id, comparison in results:
        assert comparison.status == "compared"
        assert comparison.slope_pct_per_1000_angstrom == pytest.approx(
            TILT_PERCENT_PER_1000_ANGSTROM, abs=0.5
        )
    report = script.format_report(results)
    assert "4200-5000" in report
    assert "7000-8000" in report
    assert "Run summary over 3 compared star(s)" in report
    assert "median ratio" in report
    assert "Gate gaia_xp_agreement: failed" in report


def test_a_star_that_cannot_be_compared_says_why_and_stays_out_of_the_summary() -> None:
    """A star with no Gaia id is listed with its reason and not counted."""
    stars = [make_star("HD 1", 0.0, 1001), make_star("HD 2", 0.0, None)]
    driver = FakeGaiaXpDriver({1001: make_xp_spectrum("G2V")})

    results = script.compare_target(make_astrometrics(stars), "Test Target", driver)
    report = script.format_report(results)

    assert "no Gaia DR3 source id is known for this star" in report
    assert "Run summary over 1 compared star(s)" in report
    assert driver.requested_ids == [1001]
    assert "Gate gaia_xp_agreement: not_checked" in report


def test_a_target_with_no_comparable_star_reports_that() -> None:
    """With nothing compared the report says so; the gate is not checked."""
    results = script.compare_target(
        make_astrometrics([make_star("HD 2", 0.0, None)]), "Test Target", FakeGaiaXpDriver()
    )

    report = script.format_report(results)

    assert "No star could be compared with a Gaia XP spectrum." in report
    assert "Gate gaia_xp_agreement: not_checked" in report


def test_a_star_with_no_stored_spectrum_is_left_out() -> None:
    """A star without a spectrum gives no result at all."""
    star = StellarObject(id="HD 3")

    results = script.compare_target(make_astrometrics([star]), "Test Target", FakeGaiaXpDriver())

    assert results == []


def test_a_spectrum_without_a_response_correction_is_not_compared() -> None:
    """A spectrum with no response correction is not compared."""
    star = make_star("HD 4", 0.0, 1004)
    data = star.spectra[0].data
    data.meta["is_response_corrected"] = False

    comparison = script.compare_spectrum(star, star.spectra[0], FakeGaiaXpDriver(), None)

    assert comparison.status != "compared"
