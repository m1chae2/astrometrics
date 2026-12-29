"""Tests for the star record the backend sends to the app.

The app reads one star shape (``ra``, ``magnitude``, ``photometry``,
``spectroscopy``, ``has_spectra`` and so on). `star_to_transfer` fills that
shape from the approved records only (``sky``, ``catalog``, ``light_curve``,
``variability`` and ``spectra``). These tests build a star from those
records and check the values the transfer takes from them.
"""

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.table import QTable
from astropy.time import Time
from specutils import Spectrum

from astrometricslib import StellarObject
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.light_curve import Periodogram, Variability, build_light_curve
from astrometricslib.models.stellar_spectrum import (
    ReferenceSpectrum,
    SpectrumClassification,
    build_stellar_spectrum,
)
from backend.services.data.star_transfer import (
    StarTransfer,
    star_has_catalog_magnitude,
    star_position_degrees,
    star_spectral_type_text,
    star_to_transfer,
)
from backend.services.rpc_protocol import serialize_rpc_result

_POINTS = 10
"""Number of light-curve points of the test star."""


def _light_curve() -> object:
    """Build a ten-point light curve, a minute apart.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        The table, with BJD_TDB times.
    """
    count = _POINTS
    frames = {
        "exposure_s": [60.0] * count,
        "nonlinear": [False] * count,
        "frame_path": [f"frame-{n}.fits" for n in range(count)],
        "target_id": ["Lyra"] * count,
        "session_id": ["night1"] * count,
        "configuration_id": ["setup"] * count,
        "filter": ["L"] * count,
        "channel": [""] * count,
        "job_id": ["job-photometry"] * count,
    }
    meta = {"time_basis": "BJD_TDB", "time_site": "test", "saturation_level_adu": 65535.0,
            "nonlinear_level_adu": 60000.0}  # fmt: skip
    return build_light_curve(
        Time(2461041.5 + np.arange(count) / 1440, format="jd", scale="tdb"),
        meta,
        frames,
        flux=100.0 + np.arange(count, dtype=float),
        flux_err=np.full(count, 3.0),
        normalized_flux=np.ones(count),
        normalized_flux_err=np.full(count, 0.003),
        detrended_flux=np.ones(count),
        detrended_flux_err=np.full(count, 0.003),
        airmass=np.full(count, 1.2),
        saturated=np.zeros(count, dtype=bool),
    )


def _features() -> QTable:
    """Build a features table with a detected dip and a nebula-light bump.

    Returns
    -------
    table : `astropy.table.QTable`
        Two rows, with the columns of the approved features table.
    """
    none = u.dimensionless_unscaled
    table = QTable({
        "name": np.array(["Hydrogen Balmer series (H-beta)", "Oxygen III"]),
        "rest_wavelength": [4861.0, 5007.0] * u.AA,
        "line_type": np.array(["absorption", "emission"]),
        "measured_wavelength": [4860.0, np.nan] * u.AA,
        "depth": [0.2, np.nan] * none,
        "depth_lower": [0.15, np.nan] * none,
        "depth_upper": [0.26, np.nan] * none,
        "equivalent_width": [3.2, np.nan] * u.AA,
        "equivalent_width_err": [0.5, np.nan] * u.AA,
        "significance": [4.3, np.nan] * none,
        "p_value": [0.002, np.nan] * none,
        "verdict": np.array(["detected", "not_seen"]),
        "blended_with": np.array(["", "sky bands"]),
        "expected_by_best_fit": np.array(["yes", ""]),
        "_flags": np.array(["", "nebula_light"]),
    })
    table.meta["p_value_method"] = "control_windows"
    return table


def _star(
    *, with_catalog: bool = True, with_light_curve: bool = True, with_spectrum: bool = True
) -> StellarObject:
    """Build a star from the approved records.

    Parameters
    ----------
    with_catalog : `bool`, optional
        Give the star a SIMBAD identification.
    with_light_curve : `bool`, optional
        Give the star ten light-curve points and a variability result.
    with_spectrum : `bool`, optional
        Give the star one extracted spectrum.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    fields: dict = {
        "id": "Vega",
        "name": "Vega",
        "target_ids": ["Lyra"],
        "sky": SkyCoord(279.23 * u.deg, 38.78 * u.deg),
    }
    if with_catalog:
        fields["catalog"] = CatalogValues(
            source="SIMBAD",
            job_id="job-astrometry",
            sky=SkyCoord(279.23 * u.deg, 38.78 * u.deg, obstime=Time(2000.0, format="jyear")),
            aliases=["HD 172167"],
            spectral_type="A0V",
            object_types=["*", "V*"],
            mag=0.03,
            band="V",
            b_minus_v=0.0,
            gaia_source_id=1234,
            reddening_ebv=0.02,
        )
    if with_light_curve:
        fields["light_curve"] = _light_curve()
        fields["variability"] = [
            Variability(
                configuration_id="setup",
                filter="L",
                point_count=_POINTS,
                score=2.0,
                coefficient_of_variation=0.02,
                p_value=0.01,
                q_value=0.04,
                periodogram=Periodogram(best_period_days=2.5, notes=["First.", "Second."]),
            ),
            Variability(configuration_id="other", filter="R", point_count=3, reason="Too few points."),
        ]
    if with_spectrum:
        fields["spectra"] = [
            build_stellar_spectrum(
                np.array([4000.0, 4500.0, 5000.0]),
                np.array([1.0, 2.0, 3.0]),
                np.array([0.1, 0.1, 0.1]),
                target_id="Lyra",
                configuration_id="setup",
                filter="Star Analyzer 200",
                job_id="job-spectrum",
                classification=SpectrumClassification(
                    spectral_type="A1", spectral_type_range=("B9", "A3"), class_probability=0.93
                ),
                features=_features(),
                reference_spectra=[
                    ReferenceSpectrum(
                        role="best_match",
                        reference_type="A1V",
                        wavelengths_angstrom=[4000.0, 4500.0],
                        flux=[1.1, 1.9],
                    )
                ],
            )
        ]
    return StellarObject(**fields)


def test_an_empty_star_has_every_key_with_empty_values() -> None:
    """A star with nothing stored still sends every key, with empty values."""
    sent = star_to_transfer(StellarObject(id="X", name="X")).serialize()

    assert sent["has_spectra"] is False
    assert sent["has_photometry"] is False
    assert sent["has_catalog_magnitude"] is False
    assert sent["spectral_type"] == ""
    assert sent["photometry"]["timestamps"] == []
    assert sent["photometry"]["setups"] == []
    assert sent["spectroscopy"]["wavelengths_angstrom"] == []
    assert sent["spectroscopy"]["features"] == []
    assert sent["plot_data"] == {"wavelengths": [], "intensities": []}


def test_the_catalog_reddening_is_sent_apart_from_the_measured_one() -> None:
    """Gaia's reddening has its own catalog key, apart from ours."""
    sent = star_to_transfer(_star()).serialize()

    assert sent["catalog_reddening_ebv"] == pytest.approx(0.02)
    assert sent["spectroscopy"]["reddening_ebv"] is None
    assert star_to_transfer(_star(with_catalog=False)).serialize()["catalog_reddening_ebv"] is None


def test_the_dropped_values_are_no_longer_sent() -> None:
    """Values with no source any more are not in the payload."""
    sent = star_to_transfer(_star()).serialize()

    dropped = (
        "self_determined_spectral_type_rms",
        "self_determined_spectral_type_candidates",
        "stage_quality",
        "rms_gap_to_next_class",
        "rms_gap_to_second_best",
        "probable_spectral_features",
        "emission_lines",
    )
    for key in dropped:
        assert key not in sent["spectroscopy"]
    assert "rms_mag" not in sent["photometry"]
    assert "session_matches" not in sent


def test_the_catalog_record_fills_the_catalog_fields() -> None:
    """Position, magnitude, type and aliases come from the catalog."""
    sent = star_to_transfer(_star()).serialize()

    assert sent["ra"] == pytest.approx(279.23)
    assert sent["dec"] == pytest.approx(38.78)
    assert sent["magnitude"] == pytest.approx(0.03)
    assert sent["b_minus_v"] == pytest.approx(0.0)
    assert sent["spectral_type"] == sent["stellar_spectral_type"] == "A0V"
    assert sent["aliases"] == ["HD 172167"]
    assert sent["catalog_source"]
    assert sent["is_catalog_identified"] is True
    assert sent["simbad_object_types"] == "*|V*"
    assert sent["gaia_dr3_source_id"] == 1234
    assert sent["has_catalog_magnitude"] is True
    assert sent["target_ids"] == ["Lyra"]


def test_the_position_is_the_measured_one_not_the_catalog_one() -> None:
    """A star with a catalog position is still placed where we measured it."""
    star = _star()
    star.catalog = star.catalog.model_copy(
        update={"sky": SkyCoord(280.0 * u.deg, 39.0 * u.deg, obstime=Time(2000.0, format="jyear"))}
    )

    assert star_position_degrees(star) == pytest.approx((279.23, 38.78))


def test_a_catalog_star_without_a_type_reads_unknown() -> None:
    """The app has always read ``Unknown`` for a named star with no type."""
    star = _star(with_light_curve=False, with_spectrum=False)
    star.catalog = star.catalog.model_copy(update={"spectral_type": None})

    assert star_spectral_type_text(star) == "Unknown"
    assert star_spectral_type_text(StellarObject(id="X")) == ""


def test_a_star_with_no_catalog_is_placed_where_we_measured_it() -> None:
    """Without a catalog record the position is the star's own ``sky``."""
    star = StellarObject(id="X", sky=SkyCoord("10d", "20d"))

    assert star_position_degrees(star) == pytest.approx((10.0, 20.0))
    assert star_position_degrees(StellarObject(id="Y")) == (None, None)
    assert star_has_catalog_magnitude(star) is False


def test_the_light_curve_fills_the_photometry_lists() -> None:
    """Times, fluxes and flags are plain lists; the flags say what can run."""
    sent = star_to_transfer(_star()).serialize()
    photometry = sent["photometry"]

    assert len(photometry["timestamps"]) == _POINTS
    assert photometry["timestamps"][0].tzinfo is not None
    assert photometry["fluxes"] == pytest.approx([100.0 + n for n in range(_POINTS)])
    assert photometry["is_saturated"] == [False] * _POINTS
    assert photometry["time_basis"] == "BJD_TDB"
    assert photometry["airmasses"] == pytest.approx([1.2] * _POINTS)
    assert sent["has_photometry"] is True
    assert sent["can_run_period_search"] is True
    assert sent["can_run_transit_search"] is True
    assert sent["variability_score"] == pytest.approx(2.0)


def test_a_short_light_curve_cannot_run_the_dip_search() -> None:
    """Six points can run the period search but not the dip search."""
    star = _star()
    star.light_curve = star.light_curve[:6]

    sent = star_to_transfer(star).serialize()

    assert sent["can_run_period_search"] is True
    assert sent["can_run_transit_search"] is False


def test_the_main_setup_fills_the_summary_and_every_setup_is_listed() -> None:
    """The single numbers are the biggest setup's; ``setups`` lists all."""
    photometry = star_to_transfer(_star()).serialize()["photometry"]

    assert photometry["coefficient_of_variation"] == pytest.approx(0.02)
    assert photometry["false_alarm_probability"] == pytest.approx(0.01)
    assert photometry["periodogram"]["best_period_days"] == pytest.approx(2.5)
    assert photometry["periodogram"]["note"] == "First. Second."
    assert [setup["configuration_id"] for setup in photometry["setups"]] == ["setup", "other"]
    assert photometry["setups"][0]["q_value"] == pytest.approx(0.04)
    assert photometry["setups"][0]["periodogram"]["best_period_days"] == pytest.approx(2.5)
    assert photometry["setups"][1]["reason"] == "Too few points."


def test_each_setup_carries_the_library_answer_on_brightness_change() -> None:
    """Each setup sends the library's answer as ``brightness_changes``."""
    setups = star_to_transfer(_star()).serialize()["photometry"]["setups"]

    assert setups[0]["brightness_changes"] is False
    assert setups[1]["brightness_changes"] is None


def test_the_spectrum_fills_the_spectroscopy_arrays_and_the_plot() -> None:
    """Wavelengths, brightness, type and the plot come from the spectrum."""
    sent = star_to_transfer(_star()).serialize()
    spectroscopy = sent["spectroscopy"]

    assert spectroscopy["wavelengths_angstrom"] == [4000.0, 4500.0, 5000.0]
    assert spectroscopy["intensities"] == [1.0, 2.0, 3.0]
    assert spectroscopy["self_determined_spectral_type"] == "A1"
    assert spectroscopy["generated_by_job_id"] == "job-spectrum"
    assert sent["has_spectra"] is True
    assert sent["plot_data"] == {"wavelengths": [4000.0, 4500.0, 5000.0], "intensities": [1.0, 2.0, 3.0]}


def test_the_reference_spectra_reach_the_app_with_their_role_and_type() -> None:
    """Each reference curve is sent as role, type, wavelengths and flux."""
    spectroscopy = star_to_transfer(_star()).serialize()["spectroscopy"]

    assert spectroscopy["reference_spectra"] == [
        {
            "role": "best_match",
            "type": "A1V",
            "wavelengths_angstrom": [4000.0, 4500.0],
            "flux": [1.1, 1.9],
        }
    ]
    assert star_to_transfer(_star(with_spectrum=False)).serialize()["spectroscopy"]["reference_spectra"] == []


def test_the_classification_gives_the_range_and_class_probability() -> None:
    """The 68% range and the class probability reach the app."""
    spectroscopy = star_to_transfer(_star()).serialize()["spectroscopy"]

    assert spectroscopy["spectral_type_range"] == ["B9", "A3"]
    assert spectroscopy["class_probability"] == pytest.approx(0.93)


def test_the_features_table_becomes_the_line_list() -> None:
    """Each row keeps its numbers; a sky-shared line is nebula_light."""
    spectroscopy = star_to_transfer(_star()).serialize()["spectroscopy"]
    detected, nebula = spectroscopy["features"]

    assert detected["name"] == "Hydrogen Balmer series (H-beta)"
    assert detected["verdict"] == "detected"
    assert detected["depth"] == pytest.approx(0.2)
    assert (detected["depth_lower"], detected["depth_upper"]) == pytest.approx((0.15, 0.26))
    assert detected["equivalent_width"] == pytest.approx(3.2)
    assert detected["equivalent_width_err"] == pytest.approx(0.5)
    assert detected["significance"] == pytest.approx(4.3)
    assert detected["p_value"] == pytest.approx(0.002)
    assert detected["blended_with"] is None
    assert detected["expected_by_best_fit"] is True
    assert nebula["expected_by_best_fit"] is None
    assert nebula["verdict"] == "nebula_light"
    assert nebula["depth"] is None
    assert nebula["line_type"] == "emission"
    assert spectroscopy["p_value_method"] == "control_windows"


def test_a_spectrum_in_another_wavelength_unit_is_sent_in_angstroms() -> None:
    """The wavelengths are Angstroms whatever unit the spectrum holds."""
    star = _star()
    star.spectra[0].data = Spectrum(spectral_axis=[400.0, 450.0] * u.nm, flux=[1.0, 2.0] * u.one)

    sent = star_to_transfer(star).serialize()

    assert sent["spectroscopy"]["wavelengths_angstrom"] == pytest.approx([4000.0, 4500.0])
    assert sent["plot_data"]["wavelengths"] == pytest.approx([4000.0, 4500.0])


def test_a_detection_row_fills_the_pixel_position_and_flux() -> None:
    """The stack's detection of the star becomes ``star_data`` and ``flux``."""
    detection = {"xcentroid": 10.5, "ycentroid": 20.5, "flux": 9000.0, "fwhm": 3.2}

    sent = star_to_transfer(_star(), detection).serialize()

    assert sent["star_data"] == detection
    assert sent["flux"] == pytest.approx(9000.0)
    assert sent["radius_px"] is None


def test_the_reply_serializes_to_the_json_the_app_reads() -> None:
    """The RPC layer turns the transfer into plain JSON values."""
    reply = serialize_rpc_result(star_to_transfer(_star()))

    assert reply["has_spectra"] is True
    assert reply["has_catalog_magnitude"] is True
    assert isinstance(reply["photometry"]["timestamps"][0], str)
    assert reply["plot_data"]["wavelengths"] == [4000.0, 4500.0, 5000.0]
    assert reply["spectroscopy"]["features"][0]["verdict"] == "detected"


def test_the_transfer_model_is_the_app_star() -> None:
    """The model is built by key name or by app name."""
    assert StarTransfer(id="A", ra=1.0).ra == pytest.approx(1.0)
    assert StarTransfer(id="A", ra=2.0).ra == pytest.approx(2.0)
