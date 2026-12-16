"""Tests for the short star analysis record and the spectral-class helpers."""

from collections.abc import Callable
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.light_curve import Periodogram, Variability
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    SpectrumClassification,
    StellarSpectrumQuality,
    _features_table,
    build_stellar_spectrum,
)
from astrometricslib.pipelines.shared.star_analysis import spectral_class_letter, summarize_star


@pytest.mark.parametrize(
    ("spectral_type", "letter"),
    [("G2V", "G"), ("r5", "C"), ("N", "C"), ("Unknown", ""), ("", ""), ("5", ""), ("D", "")],
)
def test_the_class_letter_follows_the_browser_rules(spectral_type: str, letter: str) -> None:
    """Carbon-star letters fold into C; unknown or odd types give no class."""
    assert spectral_class_letter(spectral_type) == letter


def _feature_row(name: str, line_type: str, verdict: str, **values: float | None) -> dict:
    """Build one line row for the features table.

    Returns
    -------
    row : `dict`
        The row, with every column of the features table.
    """
    row = {
        "name": name,
        "rest_wavelength": 5000.0,
        "line_type": line_type,
        "measured_wavelength": None,
        "depth": None,
        "depth_lower": None,
        "depth_upper": None,
        "equivalent_width": None,
        "equivalent_width_err": None,
        "significance": None,
        "p_value": None,
        "verdict": verdict,
        "blended_with": None,
        "flags": [],
    }
    row.update(values)
    return row


def make_star(own_type: str, rms: float, catalog_type: str = "A0V") -> StellarObject:
    """Build a star with a three-point spectrum and the given match.

    Parameters
    ----------
    own_type : `str`
        The type our spectrum gives.
    rms : `float`
        The classification RMS of the match.
    catalog_type : `str`, optional
        The type the catalog gives.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    rows = [
        _feature_row("H-beta", "absorption", "detected", depth=0.12, p_value=0.004),
        _feature_row("Na D", "absorption", "not_seen", depth=0.0, p_value=0.9),
        _feature_row("H-alpha", "emission", "detected", significance=9.0),
        _feature_row("He II 4686", "emission", "not_seen", significance=1.0),
    ]
    entry = QualityEntry(value=rms, status=MeasurementStatus.MEASURED, reason="", job_id="job-1")
    spectrum = build_stellar_spectrum(
        np.array([4000.0, 5000.0, 6000.0]),
        np.array([1.0, 2.0, 3.0]),
        np.array([0.1, 0.1, 0.1]),
        target_id="M 27",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        classification=SpectrumClassification(spectral_type=own_type),
        features=_features_table(rows, "control_windows"),
        quality=StellarSpectrumQuality(classification_rms=entry),
    )
    return StellarObject(
        id="S1",
        sky=SkyCoord(10.0 * u.deg, 20.0 * u.deg),
        catalog=CatalogValues(
            source="SIMBAD",
            job_id="job-1",
            sky=_catalog_sky(10.0, 20.0, _SIMBAD_EPOCH),
            spectral_type=catalog_type,
            mag=5.5,
        ),
        spectra=[spectrum],
    )


def test_a_clear_gap_to_the_runner_up_is_reported_as_a_number() -> None:
    """A 0.04 gap, and A3V is in the same class as an A0V catalog type."""
    star = make_star("A3V", 0.05)
    quality = star.spectra[0].quality
    gap = QualityEntry(value=0.04, status=MeasurementStatus.MEASURED, reason="", job_id="job-1")
    star.spectra[0] = star.spectra[0].model_copy(
        update={"quality": quality.model_copy(update={"rms_gap_to_second_best": gap})}
    )
    spectrum = summarize_star(star)["spectrum"]
    assert spectrum["rms_gap_to_second_best"] == pytest.approx(0.04)
    assert spectrum["catalog_type_steps_apart"] == pytest.approx(0.0)


def test_a_tiny_gap_to_the_runner_up_is_a_number_and_no_confidence_or_probability_is_reported() -> None:
    """A 0.003 RMS gap is reported as the number, with no verdict or score."""
    star = make_star("A3V", 0.05)
    quality = star.spectra[0].quality
    gap = QualityEntry(value=0.003, status=MeasurementStatus.MEASURED, reason="", job_id="job-1")
    star.spectra[0] = star.spectra[0].model_copy(
        update={"quality": quality.model_copy(update={"rms_gap_to_second_best": gap})}
    )
    spectrum = summarize_star(star)["spectrum"]
    assert spectrum["rms_gap_to_second_best"] == pytest.approx(0.003)
    assert not [key for key in spectrum if "confidence" in key or "probability" in key]
    assert not {"no_good_match", "is_ambiguous", "is_class_ambiguous", "differs_from_catalog"} & set(spectrum)


def test_a_far_type_and_a_poor_fit_are_reported_as_numbers() -> None:
    """M2 against A0V is four classes (40 steps) apart; 20% off."""
    spectrum = summarize_star(make_star("M2", 0.2, catalog_type="A0V"))["spectrum"]
    assert spectrum["catalog_type_steps_apart"] == pytest.approx(40.0)
    assert spectrum["own_type_percent_off"] == pytest.approx(20.0)


def test_only_findings_are_listed() -> None:
    """Features and lines that were not found are left out."""
    spectrum = summarize_star(make_star("A3V", 0.05))["spectrum"]
    assert [item["feature"] for item in spectrum["absorption_features"]] == ["H-beta"]
    assert spectrum["absorption_features"][0]["depth_percent"] == pytest.approx(12.0)
    assert [item["line"] for item in spectrum["emission_lines"]] == ["H-alpha"]


def test_a_star_with_neither_record_has_two_empty_sections() -> None:
    """No spectrum and no light curve give `None` for each."""
    summary = summarize_star(StellarObject(id="S2"))
    assert summary["spectrum"] is None
    assert summary["photometry"] is None


def test_photometry_gives_the_cycle_and_dip_verdicts(
    make_light_curve: Callable[..., Any],
) -> None:
    """The cycle and dip verdicts come through with their probabilities."""
    star = StellarObject(
        id="S3",
        light_curve=make_light_curve(["/f/1.fits", "/f/2.fits"]),
        variability=[
            Variability(
                configuration_id="setup-1",
                filter="L",
                point_count=2,
                periodogram=Periodogram(
                    best_period_days=0.5, false_alarm_probability=0.001, verdict="detected"
                ),
            )
        ],
    )
    photometry = summarize_star(star)["photometry"]
    assert photometry["points"] == 2
    assert photometry["smooth_cycle"]["verdict"] == "detected"
    assert photometry["smooth_cycle"]["period_days"] == pytest.approx(0.5)
