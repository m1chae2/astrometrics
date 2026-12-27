"""Purpose: Unit tests for capture post-processing.

Description: Verifies that each recommendation appears for the evidence it
rests on and not otherwise, and that every recommendation carries its values,
limit and confidence.
"""

from typing import Any

import pytest

from astrometricslib.reports import LimitTier, QualityLimit
from wayfindinglib.models.equipment_and_site.performance_envelope import PerformanceEnvelope
from wayfindinglib.models.quality.statements import Confidence, Severity
from wayfindinglib.models.session.capture_quality import (
    CaptureInputQuality,
)
from wayfindinglib.observatory.performance.capture.post_processing.recommend_for_capture import (
    recommend_for_capture as _recommend_for_capture,
)
from wayfindinglib.test.plain_wording_support import assert_plain_message_is_sound


def recommend_for_capture(*arguments: Any, **keywords: Any) -> Any:
    """Run the capture rules and check each plain message on the way.

    Returns
    -------
    statements : `list` [`TargetStatement`]
        What `recommend_for_capture` returned.
    """
    statements = _recommend_for_capture(*arguments, **keywords)
    for statement in statements:
        assert_plain_message_is_sound(statement)
    return statements


def _input(**overrides: object) -> CaptureInputQuality:
    """Build an input-quality result for a complete, ordinary night.

    Returns
    -------
    input_quality : `CaptureInputQuality`
        Twelve frames, all measured, every exposure in the library.
    """
    fields: dict[str, object] = {
        "light_frames": 12,
        "has_ekos_record": True,
        "has_enough_frames": True,
        "captures_without_frame": 0,
        "limits_equipment_match": "exact",
    }
    fields.update(overrides)
    return CaptureInputQuality(**fields)


def _envelope(**limit_values: float) -> PerformanceEnvelope:
    """Build an envelope holding the named limits.

    Returns
    -------
    envelope : `PerformanceEnvelope`
        An envelope with one own-baseline limit per keyword.
    """
    return PerformanceEnvelope(
        equipment_fingerprint="test",
        blur_tolerance_fraction=0.1,
        thresholds={
            name: QualityLimit(
                value=value,
                unit="",
                tier=LimitTier.OWN_BASELINE,
                derivation="Made up for the test.",
                register_entry="WAY-42",
            )
            for name, value in limit_values.items()
        },
    )


def _kinds(recommendations: list) -> list[str]:
    """List the kinds of a set of recommendations.

    Returns
    -------
    kinds : `list` [`str`]
        The kinds, in order.
    """
    return [recommendation.rule for recommendation in recommendations]


def test_too_few_frames_give_no_statement() -> None:
    """Verify a night with too little data is not judged."""
    quality = _input(light_frames=3, has_enough_frames=False, captures_without_frame=50)

    assert recommend_for_capture(quality) == []


def test_an_ordinary_night_is_within_limits() -> None:
    """Verify a night with no findings makes no statement."""
    recommendations = recommend_for_capture(_input())

    assert _kinds(recommendations) == []


def test_exposures_missing_from_the_library_are_advised() -> None:
    """Verify a download gap is reported with its counts."""
    recommendations = recommend_for_capture(_input(captures_without_frame=7, ekos_light_captures=19))

    (recommendation,) = recommendations
    assert recommendation.rule == "captures_not_in_library"
    assert recommendation.values["captures_without_frame"] == pytest.approx(7.0)
    assert recommendation.confidence == Confidence.PARTLY_MEASURED


def test_unclassified_captures_are_mentioned_but_not_counted_as_missing() -> None:
    """Verify exposures with no logged path do not raise the alarm alone."""
    recommendations = recommend_for_capture(
        _input(captures_without_frame=0, captures_without_frame_of_unknown_kind=40)
    )

    assert _kinds(recommendations) == []


def test_frequent_aborts_are_advised_with_the_limit() -> None:
    """Verify the cancelled share and its limit are in the advice."""
    recommendations = recommend_for_capture(
        _input(
            has_frequent_aborts=True,
            aborted_captures=9,
            abort_fraction=0.3,
            abort_fraction_limit=0.05,
        ),
        _envelope(capture_abort_fraction_high_limit=0.05),
    )

    (recommendation,) = recommendations
    assert recommendation.rule == "frequent_aborted_captures"
    (limit,) = recommendation.limits
    assert limit.value == pytest.approx(0.05)
    assert limit.register_entry == "WAY-42"


def test_temperature_spread_is_information_only() -> None:
    """Verify temperatures beyond the dark tolerance never raise a warning."""
    recommendations = recommend_for_capture(
        _input(
            frames_outside_dark_tolerance=4,
            sensor_temperature_spread_c=9.5,
            dark_temperature_tolerance_c=3.0,
        ),
    )

    (recommendation,) = recommendations
    assert recommendation.rule == "sensor_temperature_drift"
    assert recommendation.severity == Severity.INFO


def test_recommendations_are_ordered_most_serious_first() -> None:
    """Verify advice comes before information."""
    quality = _input(
        captures_without_frame=3,
        frames_outside_dark_tolerance=2,
        sensor_temperature_spread_c=8.0,
        dark_temperature_tolerance_c=3.0,
    )

    recommendations = recommend_for_capture(quality)

    assert [r.severity for r in recommendations] == [Severity.ADVICE, Severity.INFO]
    for recommendation in recommendations:
        assert recommendation.values
        assert isinstance(recommendation.confidence, Confidence)
