"""Tests for the StellarSpectrum record and its converter from today's result.

Purpose: check that the record builds, survives a JSON round trip, compares by
value, declares its table columns, and that `_from_legacy` maps today's
`SpectroscopyResult` (arrays, type fields, line lists, calibration, extraction,
quality) to the approved fields.
"""

import json

import astropy.units as u
import numpy as np
import pytest
from astropy.nddata import StdDevUncertainty
from specutils import Spectrum

from astrometricslib.models.quality.spectroscopy_quality import InputQualityAssessment
from astrometricslib.models.stellar_source import (
    ExtinctionCorrectionRecord,
    SpectralNoiseModelRecord,
    SpectroscopyResult,
)
from astrometricslib.models.stellar_spectrum import (
    LegacySpectrumContext,
    SpectrumClassification,
    StellarSpectrum,
    _from_legacy,
)

_SAMPLE_COUNT = 6
_WAVELENGTHS = [4200.0 + 400.0 * index for index in range(_SAMPLE_COUNT)]
_FLUX = [1.0, 1.1, float("nan"), 0.9, 0.8, 0.7]
_FLUX_ERROR = [0.05] * _SAMPLE_COUNT


def _absorption_entry(**changes: object) -> dict[str, object]:
    """Build one absorption entry as `detect_named_features` gives it.

    Parameters
    ----------
    **changes : `object`
        Values that replace the defaults.

    Returns
    -------
    entry : `dict`
        The entry.
    """
    entry: dict[str, object] = {
        "feature": "Hydrogen Balmer series (H-alpha)",
        "wavelength_angstrom": 6563.0,
        "verdict": "detected",
        "kind": "absorption",
        "measured_wavelength_angstrom": 6561.5,
        "depth": 0.3,
        "depth_uncertainty": 0.05,
        "significance": 6.0,
        "p_value": 0.001,
        "p_value_method": "control_windows",
        "blended_with": None,
        "flags": ["noise_limited"],
        "equivalent_width_angstrom": 4.0,
        "equivalent_width_error_angstrom": 0.5,
    }
    entry.update(changes)
    return entry


def _legacy_result() -> SpectroscopyResult:
    """Build a realistic legacy result with both line lists filled.

    Returns
    -------
    result : `SpectroscopyResult`
        Today's result.
    """
    return SpectroscopyResult(
        wavelengths_angstrom=_WAVELENGTHS,
        intensities=[10.0] * _SAMPLE_COUNT,
        response_corrected_intensities=_FLUX,
        response_corrected_intensity_errors=_FLUX_ERROR,
        self_determined_spectral_type="K2",
        self_determined_spectral_type_candidates=[{"spectral_type": "K2", "rms": 0.1}],
        probable_spectral_features=[
            _absorption_entry(),
            _absorption_entry(
                feature="Sodium D doublet", wavelength_angstrom=5893.0, depth=0.98, depth_uncertainty=0.05
            ),
            _absorption_entry(feature="Titanium oxide band (4955)", kind="band", verdict="inconclusive"),
            {"feature": "Calcium II H & K", "wavelength_angstrom": 3950.0, "verdict": "not_covered"},
            {
                "feature": "Magnesium b triplet",
                "wavelength_angstrom": 5175.0,
                "verdict": "not_measurable",
                "flags": ["too_few_controls"],
            },
        ],
        emission_lines=[
            {
                "line": "H-alpha + [N II]",
                "members": ["H-alpha", "[N II] 6584"],
                "rest_wavelengths_angstrom": [6563.0, 6584.0],
                "is_blend": True,
                "verdict": "unclear",
                "amplitude": 3.0,
                "amplitude_uncertainty": 1.0,
                "significance": 3.0,
            },
            {
                "line": "H-beta",
                "members": ["H-beta"],
                "rest_wavelengths_angstrom": [4861.0],
                "is_blend": False,
                "verdict": "nebula_light",
                "significance": 5.0,
            },
            {
                "line": "He I 5876",
                "members": ["He I 5876"],
                "rest_wavelengths_angstrom": [5876.0],
                "verdict": "not_covered",
            },
        ],
        is_emission_line_source=False,
        dispersion_angle=1.5,
        detected_angle=1.4,
        extraction_radius=12,
        resolution_element_angstrom=20.0,
        valid_fraction=0.9,
        counts_per_second_factor=2.5,
        requested_wavelength_range_angstrom=[4000.0, 8000.0],
        extinction_correction=ExtinctionCorrectionRecord(
            isApplied=True, targetAirmass=1.3, referenceAirmass=1.1, curveName="test"
        ),
        input_quality=InputQualityAssessment(
            resolutionElementAngstrom=20.0, isResolutionMeasured=True, signalToNoise=25.0
        ),
        intensity_noise_model=SpectralNoiseModelRecord(
            gainEPerAdu=1.0, readNoiseE=3.0, gainIsAssumed=True, readNoiseIsAssumed=False
        ),
        generated_by_job_id="job-1",
    )


def _context() -> LegacySpectrumContext:
    """Build the stack context the converter needs.

    Returns
    -------
    context : `LegacySpectrumContext`
        The target, setup and filter.
    """
    return LegacySpectrumContext(target_id="M 81", configuration_id="config-a", filter="L")


def test_converter_builds_spectrum_arrays() -> None:
    """The spectrum has Angstrom wavelengths, relative flux and errors."""
    record = _from_legacy(_legacy_result(), _context())
    assert record.data.spectral_axis.unit == u.AA
    assert record.data.flux.unit == u.dimensionless_unscaled
    assert isinstance(record.data.uncertainty, StdDevUncertainty)
    assert list(record.data.mask) == [False, False, True, False, False, False]
    assert record.data.meta["is_response_corrected"] is True
    assert record.job_id == "job-1"
    assert (record.target_id, record.configuration_id, record.filter) == ("M 81", "config-a", "L")


def test_converter_reads_arrays_from_the_sidecar_when_the_result_is_empty() -> None:
    """Arrays the result holds empty come from the context's sidecar arrays."""
    legacy = SpectroscopyResult(self_determined_spectral_type="Unknown")
    context = _context()
    context.arrays = {
        "wavelengthsAngstrom": _WAVELENGTHS,
        "intensities": [2.0] * _SAMPLE_COUNT,
        "intensityErrors": [0.1] * _SAMPLE_COUNT,
    }
    record = _from_legacy(legacy, context)
    assert record.data.meta["is_response_corrected"] is False
    assert record.classification.spectral_type is None
    assert record.calibration.instrument_response is not None
    assert record.calibration.instrument_response.is_applied is False
    assert record.data.flux[0].value == pytest.approx(2.0)


def test_converter_without_arrays_raises() -> None:
    """A result with no wavelengths cannot become a spectrum."""
    with pytest.raises(ValueError, match="no wavelengths"):
        _from_legacy(SpectroscopyResult(), _context())


def test_converter_maps_the_classification() -> None:
    """The type and the emission flag carry over; the rest is None."""
    record = _from_legacy(_legacy_result(), _context())
    assert record.classification == SpectrumClassification(spectral_type="K2")
    assert record.classification.class_probability is None
    assert record.classification.reddening_ebv is None


def test_converter_maps_the_feature_rows() -> None:
    """Verdicts, kinds, depth ranges and flags map as documented."""
    features = _from_legacy(_legacy_result(), _context()).features
    assert list(features["name"]) == [
        "Hydrogen Balmer series (H-alpha)",
        "Sodium D doublet",
        "Titanium oxide band (4955)",
        "Magnesium b triplet",
        "H-alpha + [N II]",
        "H-beta",
    ]
    assert list(features["verdict"]) == [
        "detected",
        "detected",
        "not_seen",
        "not_measurable",
        "possible",
        "not_seen",
    ]
    assert list(features["line_type"]) == [
        "absorption",
        "absorption",
        "band",
        "absorption",
        "emission",
        "emission",
    ]
    assert features["depth_lower"][0].value == pytest.approx(0.25)
    assert features["depth_upper"][0].value == pytest.approx(0.35)
    assert features["depth_upper"][1].value == pytest.approx(1.0)
    assert features["rest_wavelength"].unit == u.AA
    assert features["equivalent_width_err"][0].value == pytest.approx(0.5)
    assert np.isnan(features["equivalent_width"][4].value)
    assert features["rest_wavelength"][4].value == pytest.approx(6573.5)
    assert features["blended_with"][4] == "H-alpha, [N II] 6584"
    assert features["blended_with"][5] == "sky bands (nebula light)"
    assert features["_flags"][0] == "noise_limited"
    assert features.meta["p_value_method"] == "control_windows"


def test_converter_regroups_calibration_extraction_and_quality() -> None:
    """Calibration, extraction and quality come from today's fields."""
    record = _from_legacy(_legacy_result(), _context())
    assert record.calibration.extinction_correction is not None
    assert record.calibration.instrument_response is not None
    assert record.calibration.instrument_response.is_applied is True
    assert record.calibration.instrument_response.reference_airmass == pytest.approx(1.1)
    assert record.extraction.dispersion_angle_deg == pytest.approx(1.5)
    assert record.extraction.detected_angle_deg == pytest.approx(1.4)
    assert record.extraction.extraction_radius_px == 12
    assert not hasattr(record.extraction, "noise_model")
    assert record.extraction.counts_per_second_factor == pytest.approx(2.5)
    headline = record.quality.headline
    assert headline is not None
    assert headline.value == pytest.approx(25.0)
    assert headline.status == "assumed"
    assert record.quality.signal_to_noise is headline
    assert not hasattr(record.quality, "input_quality")


def test_json_round_trip_and_equality() -> None:
    """Dump to JSON text and validate back to an equal record."""
    record = _from_legacy(_legacy_result(), _context())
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
    record = _from_legacy(_legacy_result(), _context())
    assert declared == [name for name in record.features.colnames if not name.startswith("_")]
    units = {name: unit for name, unit, _meaning in StellarSpectrum.table_columns["features"]}
    assert units["rest_wavelength"] == "Angstrom"
    assert units["depth"] == ""


def test_emission_rows_give_their_height_over_the_continuum() -> None:
    """An emission row's depth is its height over the continuum."""
    record = _from_legacy(_legacy_result(), _context())
    features = record.features
    row = next(index for index, name in enumerate(features["name"]) if name == "H-alpha + [N II]")
    # The level is the median of the valid samples within 300 A of the line,
    # or of all valid samples when none is that close.
    wavelengths = np.array(_WAVELENGTHS)
    flux = np.array(_FLUX)
    valid = np.isfinite(flux) & (np.abs(wavelengths - 6573.5) <= 300.0)
    level = float(np.median(flux[valid])) if valid.any() else float(np.nanmedian(flux))
    assert features["depth"][row].value == pytest.approx(3.0 / level)
    assert features["depth_lower"][row].value == pytest.approx(2.0 / level)
    assert features["depth_upper"][row].value == pytest.approx(4.0 / level)
    assert np.isnan(features["depth"][row + 1].value)


def test_detection_label_limits_sit_in_the_features_meta() -> None:
    """The label limits are not in quality; none is in the meta here."""
    record = _from_legacy(_legacy_result(), _context())
    assert not hasattr(record.quality, "detection_label_limits")
    assert "detection_label_limits" not in record.features.meta
