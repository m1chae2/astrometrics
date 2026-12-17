"""Purpose: Tests for building a star's spectrum record from a run's numbers.

Description: The quality group takes each registered metric from its quality
checkpoint, makes the headline signal-to-noise from the propagated
uncertainty, and keeps the catalog and Gaia XP comparisons. The line table
holds one row for each line the spectrum reaches.
"""

import pytest

from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.spectroscopy_quality import (
    CatalogComparison,
    StageQualityCheckpoint,
    metric,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import (
    OBSERVED_SPECTRUM_NOTE,
    SpectrumRunRecord,
    build_classification,
    build_features_table,
    build_spectrum_quality,
    extra_trail_arrays,
)
from astrometricslib.pipelines.spectroscopy.processing.emission_redshift import EmissionRedshift


def _checkpoints() -> list[StageQualityCheckpoint]:
    """Build checkpoints that hold a few of the registered metrics.

    Returns
    -------
    checkpoints : `list` [`StageQualityCheckpoint`]
        The raw-frame, pre-processing and processing checkpoints.
    """
    return [
        StageQualityCheckpoint(
            stage="raw_frame", metrics=[metric("target_altitude_degrees", 55.0, "degree", 20.0)]
        ),
        StageQualityCheckpoint(
            stage="pre_processing",
            metrics=[
                metric("signal_to_noise", 3.0, "per resolution element", 7.0),
                metric("valid_fraction", None, "fraction", note="no samples"),
            ],
        ),
        StageQualityCheckpoint(
            stage="processing", metrics=[metric("classification_rms", 0.05, "", 0.15, False)]
        ),
    ]


def test_the_quality_group_takes_each_metric_from_its_checkpoint() -> None:
    """Each registered field has the value, unit and outcome of its metric."""
    quality = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=40.0)

    altitude = quality.raw_frame_target_altitude_deg
    assert altitude is not None
    assert (altitude.value, altitude.unit, altitude.check_outcome.value) == (55.0, "degree", "passed")
    assert quality.classification_rms.value == pytest.approx(0.05)
    assert quality.zero_order_saturated_fraction is None


def test_a_metric_with_no_value_is_not_measured_and_says_why() -> None:
    """A metric of `None` is stored as not measured, with its note."""
    quality = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=None)

    entry = quality.valid_sample_fraction
    assert entry is not None
    assert entry.status is MeasurementStatus.NOT_MEASURED
    assert entry.reason == "no samples"
    assert quality.signal_to_noise is None


def test_the_headline_comes_from_the_propagated_uncertainty_and_is_assumed_with_assumptions() -> None:
    """The value is the one given; its check runs on that value."""
    measured = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=40.0).signal_to_noise
    assumed = build_spectrum_quality(
        _checkpoints(), job_id="job", signal_to_noise=40.0, signal_to_noise_assumptions="gain assumed"
    ).signal_to_noise

    assert measured.value == pytest.approx(40.0)
    assert measured.status is MeasurementStatus.MEASURED
    assert assumed.status is MeasurementStatus.ASSUMED
    assert assumed.reason == "gain assumed"


def test_the_headline_check_describes_the_headline_value_not_the_post_hoc_estimate() -> None:
    """A headline above the limit passes though the post-hoc 3.0 fails."""
    high = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=40.0)
    low = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=5.0)

    assert high.signal_to_noise.check_outcome.value == "passed"
    assert low.signal_to_noise.check_outcome.value == "failed"


def test_the_post_hoc_estimate_is_its_own_entry_with_its_own_check() -> None:
    """The number the gates read is recorded beside the headline."""
    quality = build_spectrum_quality(_checkpoints(), job_id="job", signal_to_noise=40.0)

    post_hoc = quality.signal_to_noise_post_hoc
    assert post_hoc is not None
    assert post_hoc.value == pytest.approx(3.0)
    assert post_hoc.check_outcome.value == "failed"


def test_the_private_flux_arrays_are_kept_when_they_fit_the_spectrum() -> None:
    """The extracted and QE brightness keep their private names."""
    arrays = extra_trail_arrays(
        3,
        trail_centerline_px=None,
        trail_width_px=None,
        second_order_blue_to_red_ratio=None,
        neighbor_wing_fraction=None,
        extracted_flux=[1.0, 2.0, 3.0],
        quantum_efficiency_corrected_flux=[2.0, 4.0],
    )

    assert list(arrays) == ["RAW_FLUX"]
    assert arrays["RAW_FLUX"].tolist() == [1.0, 2.0, 3.0]


def test_a_nebula_light_line_is_flagged_in_its_private_flags_column() -> None:
    """The row says it is nebula light, and keeps the not-seen verdict."""
    emission = [
        {
            "line": "[O III] 5007",
            "verdict": "nebula_light",
            "rest_wavelengths_angstrom": [5007.0],
            "amplitude": 5.0,
        },
        {"line": "H-alpha", "verdict": "detected", "rest_wavelengths_angstrom": [6563.0], "amplitude": 3.0},
    ]

    table = build_features_table([], emission, None)

    assert list(table["_flags"]) == ["nebula_light", ""]
    assert table["verdict"][0] == "not_seen"
    assert table["blended_with"][0] != ""


def test_the_catalog_comparison_is_kept_and_sets_the_luminosity_entry() -> None:
    """The comparison sits in the group, and its uncertainty is an entry."""
    comparison = CatalogComparison(is_luminosity_class_uncertain=True, luminosity_class_note="giant fits")

    quality = build_spectrum_quality([], job_id="job", signal_to_noise=None, catalog_comparison=comparison)

    assert quality.catalog_comparison is comparison
    assert quality.luminosity_class_uncertain.value == pytest.approx(1.0)


def test_the_classification_has_no_type_for_unknown() -> None:
    """An ``Unknown`` result gives no spectral type and keeps its reason."""
    record = build_classification(
        {"spectral_type": "Unknown", "reason": "too faint"}, is_emission_source=False
    )

    assert record.spectral_type is None
    assert record.reason == "too faint"
    assert build_classification({"spectral_type": "K2"}, is_emission_source=True).is_emission_source is True


def test_a_typed_spectrum_gets_its_type_range_and_class_probability_and_no_reddening() -> None:
    """A typed result fills the range and probability, not the reddening."""
    classification = {
        "spectral_type": "G",
        "ranked_types": [
            {"spectral_type": "G0V", "rms": 0.05},
            {"spectral_type": "G2V", "rms": 0.06},
            {"spectral_type": "G5V", "rms": 0.10},
        ],
    }

    record = build_classification(classification, is_emission_source=False)

    assert record.spectral_type == "G"
    assert record.spectral_type_range == ("G0", "G2")
    assert record.class_probability == pytest.approx(1.0)
    assert record.reddening_ebv is None
    assert record.reddening_ebv_lower is None
    assert record.reddening_ebv_upper is None


def test_an_untyped_spectrum_has_no_type_range_or_class_probability() -> None:
    """An ``Unknown`` result gives neither value, even with candidates."""
    record = build_classification(
        {"spectral_type": "Unknown", "ranked_types": [{"spectral_type": "G0V", "rms": 0.5}]},
        is_emission_source=False,
    )

    assert record.spectral_type_range is None
    assert record.class_probability is None


def test_the_features_table_leaves_out_a_line_the_spectrum_does_not_reach() -> None:
    """A line the spectrum does not reach has no row."""
    absorption = [
        {"feature": "H-alpha", "verdict": "detected", "kind": "absorption", "wavelength_angstrom": 6563.0},
        {"feature": "Na D", "verdict": "not_covered", "kind": "absorption", "wavelength_angstrom": 5890.0},
    ]

    table = build_features_table(absorption, [], None)

    assert list(table["name"]) == ["H-alpha"]


def test_the_run_record_computes_the_rms_gaps_from_its_candidates() -> None:
    """The gaps come from the candidates, as the star's own fields did."""
    record = SpectrumRunRecord(
        star_id="S",
        self_determined_spectral_type_candidates=[
            {"spectral_type": "K5V", "rms": 0.05},
            {"spectral_type": "K7V", "rms": 0.08},
            {"spectral_type": "M0V", "rms": 0.2},
        ],
    )

    assert record.rms_gap_to_second_best == pytest.approx(0.03)
    assert record.rms_gap_to_next_class == pytest.approx(0.15)


def test_a_detected_redshift_is_stored_and_called_a_detection() -> None:
    """A redshift far from zero is stored and the reason says detected."""
    measured = EmissionRedshift(
        redshift=0.02, redshift_err=0.003, smallest_detectable_redshift=0.006, is_detected=True
    )

    record = build_classification(
        {"spectral_type": "Unknown", "reason": "glowing gas"},
        is_emission_source=True,
        emission_redshift=measured,
    )

    assert record.redshift == pytest.approx(0.02)
    assert record.redshift_err == pytest.approx(0.003)
    assert str(record.reason).startswith("glowing gas; redshift z = 0.0200")
    assert "detected" in str(record.reason)
    assert "smallest detectable here is 0.0060" in str(record.reason)


def test_a_redshift_with_no_number_keeps_its_reason() -> None:
    """With no number the redshift stays empty and the reason says why."""
    measured = EmissionRedshift(reason="only one emission line was detected", notes=["a note"])

    record = build_classification(
        {"spectral_type": "Unknown", "reason": "glowing gas"},
        is_emission_source=True,
        emission_redshift=measured,
    )

    assert record.redshift is None
    assert record.redshift_err is None
    assert record.reason == "glowing gas; no redshift: only one emission line was detected; a note"


def test_a_star_that_is_not_an_emission_source_stores_no_redshift() -> None:
    """A redshift is stored for emission-line sources only.

    The typed star's reason is only the note that dust was not removed.
    """
    measured = EmissionRedshift(redshift=0.01, redshift_err=0.003)

    record = build_classification(
        {"spectral_type": "K2"}, is_emission_source=False, emission_redshift=measured
    )

    assert record.redshift is None
    assert record.reason == OBSERVED_SPECTRUM_NOTE


def test_the_extraction_errors_are_kept_as_a_private_array() -> None:
    """The extraction errors are kept beside the extracted brightness."""
    arrays = extra_trail_arrays(
        3,
        trail_centerline_px=None,
        trail_width_px=None,
        second_order_blue_to_red_ratio=None,
        neighbor_wing_fraction=None,
        extracted_flux=[1.0, 2.0, 3.0],
        extracted_flux_err=[0.1, 0.2, 0.3],
    )

    assert list(arrays) == ["RAW_FLUX", "RAW_FLUX_ERR"]
    assert arrays["RAW_FLUX_ERR"].tolist() == [0.1, 0.2, 0.3]
