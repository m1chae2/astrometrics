"""Purpose: Tests for the target dataset report models.

Description: Checks that `StartingPoint` states why a value was not computed,
and that `TargetDatasetReport` survives a JSON round trip.
"""

import pytest
from pydantic import ValidationError

from wayfindinglib.models.planning.target_report import (
    StartingPoint,
    TargetDatasetReport,
)
from wayfindinglib.models.quality.statements import Confidence, NeedsAttention


def test_starting_point_states_why_a_value_is_not_computed() -> None:
    """The clipping cap may be missing, but never without a reason."""
    point = StartingPoint(
        exposure_s=90.0,
        exposure_reason="Sky noise is nine times the read noise squared.",
        clipping_cap_reason="Not computed: no usable zero point exists.",
        confidence=Confidence.DESIGN_ESTIMATE,
    )
    assert point.clipping_cap_s is None
    with pytest.raises(ValidationError):
        StartingPoint(exposure_reason="", clipping_cap_reason="x", confidence=Confidence.MEASURED)


def test_target_dataset_report_round_trips_through_json() -> None:
    """The report dumps with camelCase aliases and loads back equal."""
    report = TargetDatasetReport(
        target_id="M 81",
        needs_attention=NeedsAttention(warning_count=0),
    )
    dumped = report.model_dump(by_alias=True, mode="json")
    assert dumped["targetId"] == "M 81"
    assert TargetDatasetReport.model_validate(dumped) == report
