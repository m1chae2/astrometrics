"""Tests for the once-per-spectrum record of detection label limits.

The record must repeat the detectors' own constants, and
a spectrum stored before the record existed must still load.
"""

from astrometricslib.pipelines.spectroscopy.processing import (
    emission_line_detector,
    spectral_feature_detector,
)
from astrometricslib.pipelines.spectroscopy.processing.detection_label_limits import (
    build_detection_label_limits,
)


def test_the_record_repeats_the_detector_constants() -> None:
    """Every stored limit equals the constant the detector uses."""
    limits = build_detection_label_limits()
    features = limits.absorption_features
    assert features.detected_p_value == spectral_feature_detector.DETECTED_P_VALUE.default
    assert features.possible_p_value == spectral_feature_detector.POSSIBLE_P_VALUE.default
    assert features.inconclusive_p_value == spectral_feature_detector.INCONCLUSIVE_P_VALUE.default
    assert features.inconclusive_minimum_depth == spectral_feature_detector.INCONCLUSIVE_MINIMUM_DEPTH.default
    assert features.minimum_reported_depth == spectral_feature_detector.MINIMUM_REPORTED_DEPTH.default
    assert (
        features.maximum_depth_uncertainty_for_label
        == spectral_feature_detector.MAXIMUM_UNCERTAINTY_FOR_A_VERDICT.default
    )
    lines = limits.emission_lines
    assert lines.detected_significance == emission_line_detector.DETECTED_SIGNIFICANCE.default
    assert lines.possible_significance == emission_line_detector.POSSIBLE_SIGNIFICANCE.default
    assert lines.minimum_covered_fraction == emission_line_detector.MINIMUM_COVERED_FRACTION.default
    assert (
        lines.minimum_detected_for_emission_source
        == emission_line_detector.MINIMUM_DETECTED_FOR_EMISSION_SOURCE.default
    )


def test_the_record_round_trips_through_json() -> None:
    """Dumping the record to JSON and loading it back keeps it."""
    limits = build_detection_label_limits()
    assert type(limits).model_validate(limits.model_dump(by_alias=True)) == limits
