"""Tests for the StellarSpectrum record.

Purpose: check that the record builds, survives a JSON round trip, compares by
value, declares its table columns, and that the feature rows take their
height over the continuum. Synthetic data only.
"""

import json

import astropy.units as u
import numpy as np
import pytest
from specutils import Spectrum

from astrometricslib.models.quality.product_quality import LightCurveQuality
from astrometricslib.models.stellar_spectrum import (
    ReferenceSpectrum,
    SpectrumClassification,
    StellarSpectrum,
    _emission_row,
    _features_table,
    build_stellar_spectrum,
)

_SAMPLE_COUNT = 6
_WAVELENGTHS = np.array([4200.0 + 400.0 * index for index in range(_SAMPLE_COUNT)])
_FLUX = np.array([1.0, 1.1, np.nan, 0.9, 0.8, 0.7])


def _spectrum_with_lines() -> StellarSpectrum:
    """Build a spectrum with one absorption and one emission row.

    Returns
    -------
    record : `StellarSpectrum`
        The record, with a two-row features table.
    """
    spectrum = build_stellar_spectrum(
        _WAVELENGTHS,
        _FLUX,
        np.full(_SAMPLE_COUNT, 0.05),
        target_id="M 81",
        configuration_id="config-a",
        filter="Star Analyzer 200",
        job_id="job-1",
        classification=SpectrumClassification(spectral_type="K2"),
    )
    emission = _emission_row(
        {
            "line": "H-alpha + [N II]",
            "members": ["H-alpha", "[N II] 6584"],
            "rest_wavelengths_angstrom": [6563.0, 6584.0],
            "is_blend": True,
            "verdict": "possible",
            "amplitude": 3.0,
            "amplitude_uncertainty": 1.0,
            "significance": 3.0,
        },
        spectrum.data,
    )
    assert emission is not None
    return spectrum.model_copy(update={"features": _features_table([emission], "control_windows")})


def test_json_round_trip_and_equality() -> None:
    """Dump to JSON text and validate back to an equal record."""
    record = _spectrum_with_lines()
    text = json.dumps(record.model_dump(mode="json"), allow_nan=False)
    restored = StellarSpectrum.model_validate(json.loads(text))
    assert restored == record
    assert restored.features.meta["p_value_method"] == "control_windows"
    assert restored.features["rest_wavelength"].unit == u.AA
    changed = restored.model_copy(update={"target_id": "other"})
    assert changed != record


def test_defaults_build_a_minimal_record() -> None:
    """A record with only a spectrum has no classification and no rows."""
    spectrum = Spectrum(spectral_axis=np.array([5000.0, 5100.0]) * u.AA, flux=np.array([1.0, 1.0]) * u.one)
    record = StellarSpectrum(data=spectrum, target_id="t", configuration_id="c", job_id="j")
    assert len(record.features) == 0
    assert record.classification.spectral_type is None
    assert record.quality.headline is None
    assert record.filter == ""


def test_table_columns_are_declared() -> None:
    """Every public column of the features table is declared with its unit."""
    declared = [name for name, _unit, _meaning in StellarSpectrum.table_columns["features"]]
    record = _spectrum_with_lines()
    assert declared == [name for name in record.features.colnames if not name.startswith("_")]
    units = {name: unit for name, unit, _meaning in StellarSpectrum.table_columns["features"]}
    assert units["rest_wavelength"] == "Angstrom"
    assert units["depth"] == ""


def test_emission_rows_give_their_height_over_the_continuum() -> None:
    """An emission row's depth is its height over the continuum."""
    features = _spectrum_with_lines().features
    row = next(index for index, name in enumerate(features["name"]) if name == "H-alpha + [N II]")
    # The level is the median of the valid samples within 300 A of the line,
    # or of all valid samples when none is that close.
    valid = np.isfinite(_FLUX) & (np.abs(_WAVELENGTHS - 6573.5) <= 300.0)
    level = float(np.median(_FLUX[valid])) if valid.any() else float(np.nanmedian(_FLUX))
    assert features["depth"][row].value == pytest.approx(3.0 / level)
    assert features["depth_lower"][row].value == pytest.approx(2.0 / level)
    assert features["depth_upper"][row].value == pytest.approx(4.0 / level)


def test_the_quality_group_has_no_input_quality_or_label_limits() -> None:
    """Input and stage checks are registry metrics, not a quality wrapper."""
    record = _spectrum_with_lines()
    assert not hasattr(record.quality, "input_quality")
    assert not hasattr(record.quality, "detection_label_limits")
    assert "detection_label_limits" not in record.features.meta


def test_an_emission_depth_uses_the_continuum_the_line_fit_found() -> None:
    """The depth divides the amplitude by the fit's own continuum.

    The spectrum passed is on another scale (response corrected), so its
    level must not be used when the entry carries its continuum.
    """
    spectrum = Spectrum(
        spectral_axis=np.linspace(6000.0, 7000.0, 50) * u.AA, flux=np.full(50, 1000.0) * u.one
    )
    entry = {
        "line": "H-alpha + [N II]",
        "members": ["H-alpha + [N II]"],
        "rest_wavelengths_angstrom": [6563.0],
        "is_blend": False,
        "verdict": "possible",
        "amplitude": 0.3,
        "amplitude_uncertainty": 0.1,
        "significance": 3.0,
        "continuum": 0.6,
    }
    row = _emission_row(entry, spectrum)
    assert row is not None
    assert row["depth"] == pytest.approx(0.5)
    assert row["depth_lower"] == pytest.approx(0.5 - 0.1 / 0.6)
    assert _emission_row({**entry, "continuum": -0.1}, spectrum)["depth"] is None  # type: ignore[index]


def test_reference_spectra_default_to_none_and_survive_the_stored_json() -> None:
    """The reference curves are empty by default and round-trip as stored."""
    from astrometricslib._internal.drivers.library_tables import _spectrum_result_json

    curve = ReferenceSpectrum(
        role="best_match", reference_type="F6V", wavelengths_angstrom=[4200.0, 4600.0], flux=[1.0, 1.2]
    )
    plain = build_stellar_spectrum(
        _WAVELENGTHS, _FLUX, None, target_id="t", configuration_id="c", filter="", job_id="j"
    )
    record = build_stellar_spectrum(
        _WAVELENGTHS,
        _FLUX,
        None,
        target_id="t",
        configuration_id="c",
        filter="",
        job_id="j",
        reference_spectra=[curve],
    )

    assert plain.reference_spectra == []
    stored = json.loads(_spectrum_result_json(record))
    stored.pop("data_meta")
    restored = StellarSpectrum.model_validate({**stored, "data": record.data})
    assert restored.reference_spectra == [curve]


def test_a_saved_star_with_removed_quality_entries_still_loads() -> None:
    """Saved entries of metrics no longer registered are left out."""
    record = _spectrum_with_lines()
    stored = record.model_dump(mode="json")
    entry = {"value": 0.9, "unit": "fraction", "status": "measured", "job_id": "job-0"}
    stored["quality"] = {"signal_to_noise": entry, "valid_sample_fraction": entry}

    restored = StellarSpectrum.model_validate(stored)

    assert restored.quality.signal_to_noise.value == pytest.approx(0.9)
    assert "valid_sample_fraction" not in restored.quality.model_dump()

    light_curve = LightCurveQuality.model_validate({
        "frame_coverage_fraction": entry,
        "variability_significance": entry,
        "headline": entry,
    })
    assert light_curve.headline == light_curve.frame_coverage_fraction
