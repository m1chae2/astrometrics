"""Tests for the star record the backend sends to the app.

The app reads one star shape (``ra``, ``magnitude``, ``photometry``,
``spectroscopy``, ``hasSpectra`` and so on). `star_to_transfer` fills that
shape from the approved records (``sky``, ``catalog``, ``light_curve``,
``variability`` and ``spectra``). These tests build a star with both the
older fields and the new records, and check that the transfer keeps the key
names of the older record and takes its values from the new ones.
"""

from datetime import UTC, datetime

import astropy.units as u
import pytest
from specutils import Spectrum

from astrometricslib import StellarObject
from astrometricslib.models.catalog_values import _from_legacy as catalog_from_legacy
from astrometricslib.models.light_curve import (
    _light_curve_from_legacy,
    _variability_from_legacy,
)
from astrometricslib.models.quality.astrometry_quality import CatalogMatchQuality
from astrometricslib.models.stellar_source import (
    PeriodogramResult,
    PhotometryResult,
    SessionPhotometrySummary,
    SpectroscopyResult,
)
from astrometricslib.models.stellar_spectrum import (
    LegacySpectrumContext,
)
from astrometricslib.models.stellar_spectrum import (
    _from_legacy as spectrum_from_legacy,
)
from backend.services.data.star_transfer import (
    StarTransfer,
    star_has_catalog_magnitude,
    star_position_degrees,
    star_spectral_type_text,
    star_to_transfer,
)
from backend.services.rpc_protocol import serialize_rpc_result

_STAMPS = [datetime(2026, 1, 1, 3, minute, tzinfo=UTC) for minute in range(10)]
"""Ten exposure start times, a minute apart."""


def _star(
    *, with_catalog: bool = True, with_light_curve: bool = True, with_spectrum: bool = True
) -> StellarObject:
    """Build a star that has both the older fields and the new records.

    Parameters
    ----------
    with_catalog : `bool`, optional
        Give the star a SIMBAD identification.
    with_light_curve : `bool`, optional
        Give the star ten light-curve points and a period search.
    with_spectrum : `bool`, optional
        Give the star one extracted spectrum.

    Returns
    -------
    star : `StellarObject`
        The star, with ``catalog``, ``light_curve``, ``variability`` and
        ``spectra`` built from its older fields the way the library does.
    """
    photometry = PhotometryResult()
    if with_light_curve:
        photometry = PhotometryResult(
            timestamps=_STAMPS,
            fluxes=[100.0 + n for n in range(10)],
            fluxes_normalized=[1.0] * 10,
            magnitudes=[-5.0] * 10,
            is_saturated=[False] * 10,
            time_bjd_tdb=[2461041.5 + n / 1440 for n in range(10)],
            time_basis="BJD_TDB",
            mean_flux=104.5,
            coefficient_of_variation=0.02,
            false_alarm_probability=0.01,
            periodogram=PeriodogramResult(best_period_days=2.5, note="First. Second."),
            session_summaries=[SessionPhotometrySummary(session_id="night1", tie_uncertainty=0.01)],
            generated_by_job_id="job-photometry",
        )
    spectroscopy = SpectroscopyResult()
    if with_spectrum:
        spectroscopy = SpectroscopyResult(
            wavelengths_angstrom=[4000.0, 4500.0, 5000.0],
            intensities=[1.0, 2.0, 3.0],
            self_determined_spectral_type="A1V",
            self_determined_spectral_type_rms=0.02,
            probable_spectral_features=[{"feature": "H-beta", "verdict": "detected"}],
            is_emission_line_source=False,
            generated_by_job_id="job-spectrum",
        )
    star = StellarObject(
        id="Vega",
        name="Vega",
        ra=279.23,
        dec=38.78,
        magnitude=0.03 if with_catalog else None,
        b_minus_v=0.0 if with_catalog else None,
        spectral_type="A0V" if with_catalog else "",
        is_catalog_identified=with_catalog,
        simbad_object_types="*|V*" if with_catalog else "",
        gaia_variable_flag="CONSTANT" if with_catalog else "",
        gaia_dr3_source_id=1234 if with_catalog else None,
        aliases=["HD 172167"] if with_catalog else [],
        catalog_match_quality=(
            CatalogMatchQuality(matched_via="simbad", separation_arcsec=1.5, is_ambiguous=False)
            if with_catalog
            else None
        ),
        target_ids=["Lyra"],
        photometry=photometry,
        spectroscopy=spectroscopy,
    )
    if with_catalog:
        star.catalog = catalog_from_legacy(star)
    if with_light_curve:
        star.light_curve = _light_curve_from_legacy(photometry)
        star.variability = _variability_from_legacy(photometry)
    if with_spectrum:
        context = LegacySpectrumContext(target_id="Lyra", configuration_id="setup", job_id="job-spectrum")
        star.spectra = [spectrum_from_legacy(spectroscopy, context)]
    return star


def test_the_transfer_has_the_keys_of_the_older_star_record() -> None:
    """Every key the app read before is still sent, at every level."""
    star = _star()
    older = star.serialize()

    sent = star_to_transfer(star).serialize()

    assert set(sent) == set(older)
    assert set(sent["photometry"]) == set(older["photometry"])
    assert set(sent["spectroscopy"]) == set(older["spectroscopy"])


def test_an_empty_star_has_the_keys_and_defaults_of_the_older_record() -> None:
    """A star with nothing stored still sends every key, with empty values."""
    star = StellarObject(id="X", name="X")

    sent = star_to_transfer(star).serialize()

    assert set(sent) == set(star.serialize())
    assert sent["hasSpectra"] is False
    assert sent["hasPhotometry"] is False
    assert sent["hasCatalogMagnitude"] is False
    assert sent["spectralType"] == ""
    assert sent["photometry"]["timestamps"] == []
    assert sent["spectroscopy"]["wavelengthsAngstrom"] == []
    assert sent["plotData"] == {"wavelengths": [], "intensities": []}


def test_the_catalog_record_fills_the_catalog_fields() -> None:
    """Position, magnitude, type and aliases come from the catalog."""
    sent = star_to_transfer(_star()).serialize()

    assert sent["ra"] == pytest.approx(279.23)
    assert sent["dec"] == pytest.approx(38.78)
    assert sent["magnitude"] == pytest.approx(0.03)
    assert sent["bMinusV"] == pytest.approx(0.0)
    assert sent["spectralType"] == sent["stellarSpectralType"] == "A0V"
    assert sent["aliases"] == ["HD 172167"]
    assert sent["isCatalogIdentified"] is True
    assert sent["simbadObjectTypes"] == "*|V*"
    assert sent["gaiaVariableFlag"] == "CONSTANT"
    assert sent["gaiaDr3SourceId"] == 1234
    assert sent["hasCatalogMagnitude"] is True
    assert sent["catalogMatchQuality"]["matchedVia"] == "simbad"
    assert sent["catalogMatchQuality"]["separationArcsec"] == pytest.approx(1.5)
    assert sent["targetIds"] == ["Lyra"]


def test_a_catalog_star_without_a_type_reads_unknown() -> None:
    """The app has always read ``Unknown`` for a named star with no type."""
    star = _star(with_light_curve=False, with_spectrum=False)
    star.catalog = star.catalog.model_copy(update={"spectral_type": None})

    assert star_spectral_type_text(star) == "Unknown"
    assert star_spectral_type_text(StellarObject(id="X")) == ""


def test_a_star_with_no_catalog_is_placed_where_we_measured_it() -> None:
    """Without a catalog record the position is the star's own ``sky``."""
    from astropy.coordinates import SkyCoord

    star = StellarObject(id="X", sky=SkyCoord("10d", "20d"))

    assert star_position_degrees(star) == pytest.approx((10.0, 20.0))
    assert star_position_degrees(StellarObject(id="Y")) == (None, None)
    assert star_has_catalog_magnitude(star) is False


def test_the_light_curve_fills_the_photometry_lists() -> None:
    """Times, fluxes and flags are plain lists; the flags say what can run."""
    sent = star_to_transfer(_star()).serialize()
    photometry = sent["photometry"]

    assert len(photometry["timestamps"]) == 10
    assert photometry["timestamps"][0].tzinfo is not None
    assert photometry["fluxes"] == pytest.approx([100.0 + n for n in range(10)])
    assert photometry["fluxesNormalized"] == pytest.approx([1.0] * 10)
    assert photometry["isSaturated"] == [False] * 10
    assert photometry["timeBjdTdb"] == pytest.approx([2461041.5 + n / 1440 for n in range(10)])
    assert photometry["timeBasis"] == "BJD_TDB"
    assert photometry["airmasses"] == []
    assert photometry["fluxErrors"] == []
    assert sent["hasPhotometry"] is True
    assert sent["canRunPeriodSearch"] is True
    assert sent["canRunTransitSearch"] is True
    assert sent["variabilityScore"] == pytest.approx(2.0)


def test_a_short_light_curve_cannot_run_the_dip_search() -> None:
    """Six points can run the period search but not the dip search."""
    star = _star()
    star.light_curve = star.light_curve[:6]

    sent = star_to_transfer(star).serialize()

    assert sent["canRunPeriodSearch"] is True
    assert sent["canRunTransitSearch"] is False


def test_the_variability_summary_and_sessions_use_the_older_names() -> None:
    """The period search, p-value and sessions keep their old keys."""
    photometry = star_to_transfer(_star()).serialize()["photometry"]

    assert photometry["coefficientOfVariation"] == pytest.approx(0.02)
    assert photometry["falseAlarmProbability"] == pytest.approx(0.01)
    assert photometry["periodogram"]["bestPeriodDays"] == pytest.approx(2.5)
    assert photometry["periodogram"]["note"] == "First. Second."
    assert "verdictChecks" in photometry["periodogram"]
    assert photometry["sessionSummaries"][0]["sessionId"] == "night1"
    assert photometry["sessionSummaries"][0]["tieUncertainty"] == pytest.approx(0.01)
    assert photometry["meanFlux"] == pytest.approx(104.5)
    assert photometry["generatedByJobId"] == "job-photometry"


def test_the_spectrum_fills_the_spectroscopy_arrays_and_the_plot() -> None:
    """Wavelengths, brightness, type and the plot come from the spectrum."""
    sent = star_to_transfer(_star()).serialize()
    spectroscopy = sent["spectroscopy"]

    assert spectroscopy["wavelengthsAngstrom"] == [4000.0, 4500.0, 5000.0]
    assert spectroscopy["intensities"] == [1.0, 2.0, 3.0]
    assert spectroscopy["selfDeterminedSpectralType"] == "A1V"
    assert spectroscopy["generatedByJobId"] == "job-spectrum"
    assert sent["hasSpectra"] is True
    assert sent["plotData"] == {"wavelengths": [4000.0, 4500.0, 5000.0], "intensities": [1.0, 2.0, 3.0]}


def test_a_spectrum_in_another_wavelength_unit_is_sent_in_angstroms() -> None:
    """The wavelengths are Angstroms whatever unit the spectrum holds."""
    star = _star()
    star.spectra[0].data = Spectrum(spectral_axis=[400.0, 450.0] * u.nm, flux=[1.0, 2.0] * u.one)

    sent = star_to_transfer(star).serialize()

    assert sent["spectroscopy"]["wavelengthsAngstrom"] == pytest.approx([4000.0, 4500.0])
    assert sent["plotData"]["wavelengths"] == pytest.approx([4000.0, 4500.0])


def test_the_older_line_lists_still_reach_the_app() -> None:
    """The line lists and match score have no new home; they pass through."""
    spectroscopy = star_to_transfer(_star()).serialize()["spectroscopy"]

    assert spectroscopy["probableSpectralFeatures"] == [{"feature": "H-beta", "verdict": "detected"}]
    assert spectroscopy["selfDeterminedSpectralTypeRms"] == pytest.approx(0.02)


def test_a_detection_row_fills_the_pixel_position_and_flux() -> None:
    """The stack's detection of the star becomes ``starData`` and ``flux``."""
    detection = {"xcentroid": 10.5, "ycentroid": 20.5, "flux": 9000.0, "fwhm": 3.2}

    sent = star_to_transfer(_star(), detection).serialize()

    assert sent["starData"] == detection
    assert sent["flux"] == pytest.approx(9000.0)
    assert sent["radiusPx"] is None


def test_the_reply_serializes_to_the_json_the_app_reads() -> None:
    """The RPC layer turns the transfer into plain JSON values."""
    reply = serialize_rpc_result(star_to_transfer(_star()))

    assert reply["hasSpectra"] is True
    assert reply["hasCatalogMagnitude"] is True
    assert isinstance(reply["photometry"]["timestamps"][0], str)
    assert reply["plotData"]["wavelengths"] == [4000.0, 4500.0, 5000.0]


def test_the_transfer_model_is_the_app_star() -> None:
    """The model is built by key name or by app name."""
    assert StarTransfer(id="A", ra=1.0).right_ascension == pytest.approx(1.0)
    assert StarTransfer(id="A", right_ascension=2.0).right_ascension == pytest.approx(2.0)
