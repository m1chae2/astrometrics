"""Purpose: Unit tests for the capture-analysis pipeline.

Description: Runs whole nights through pre-processing, processing and
post-processing and checks the summary: that a good night has no statement,
that a download gap is reported, that a night with too little data skips the
measurement, and that the result can be traced to the limits it used.
"""

from typing import Any

import pytest

from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.observatory.performance.capture.pipeline import (
    CaptureAnalysisRequest,
    CaptureSessionPipeline,
    analyze_capture_session_request,
)
from wayfindinglib.observatory.performance.capture.test.conftest import DARK_TOLERANCE_C
from wayfindinglib.observatory.performance.nights.pipeline_base import run_session_pipeline


def _request(make_envelope: Any, frames: list, captures: list, **overrides: Any) -> CaptureAnalysisRequest:
    """Build a request for a night of this observatory's equipment.

    Returns
    -------
    request : `CaptureAnalysisRequest`
        The night's data, with an envelope and an Ekos record.
    """
    fields: dict[str, Any] = {
        "session_id": "2026-09-23",
        "equipment_fingerprint": "fingerprint-a",
        "envelope": make_envelope(),
        "limits_equipment_match": "exact",
        "frames": frames,
        "captures": captures,
        "has_ekos_record": True,
        "dark_temperature_tolerance_c": DARK_TOLERANCE_C,
    }
    fields.update(overrides)
    return CaptureAnalysisRequest(**fields)


def test_a_good_night_has_no_warnings(make_frame: Any, make_capture: Any, make_envelope: Any) -> None:
    """Verify a complete night passes with no statement."""
    frames = [make_frame(index) for index in range(40)]
    captures = [make_capture(index) for index in range(40)]

    analysis = analyze_capture_session_request(_request(make_envelope, frames, captures))

    assert [r.rule for r in analysis.recommendations if r.kind == StatementKind.WARNING] == []
    assert analysis.pipeline_name == "capture"
    assert analysis.performance.duty_cycle is not None
    assert analysis.recommendations == []


def test_a_download_gap_is_reported(make_frame: Any, make_capture: Any, make_envelope: Any) -> None:
    """Verify exposures with no frame in the library are counted."""
    frames = [make_frame(index) for index in range(20)]
    captures = [make_capture(index) for index in range(25)]

    analysis = analyze_capture_session_request(_request(make_envelope, frames, captures))

    assert [recommendation.rule for recommendation in analysis.recommendations] == ["captures_not_in_library"]
    assert analysis.input_quality.captures_without_frame == 5


def test_a_night_with_too_few_frames_skips_processing(make_frame: Any, make_envelope: Any) -> None:
    """Verify processing is skipped when there is too little data."""
    request = _request(make_envelope, [make_frame(index) for index in range(3)], [])

    result = CaptureSessionPipeline().process_input(request)
    analysis = analyze_capture_session_request(request)

    assert not result.has_work
    assert analysis.performance.duty_cycle is None
    assert analysis.recommendations == []


def test_the_summary_records_the_limits_it_used(
    make_frame: Any, make_capture: Any, make_envelope: Any
) -> None:
    """Verify the limits are named in the result."""
    frames = [make_frame(index) for index in range(12)]

    analysis = analyze_capture_session_request(_request(make_envelope, frames, []))

    assert analysis.resolved_parameters["dark_temperature_tolerance_c"] == pytest.approx(3.0)
    assert analysis.resolved_parameters["capture_abort_fraction_high_limit"] is not None


def test_the_pipeline_runs_through_the_shared_runner(make_frame: Any, make_envelope: Any) -> None:
    """Verify the pipeline is an ordinary session-analysis pipeline."""
    request = _request(make_envelope, [make_frame(index) for index in range(12)], [])
    pipeline = CaptureSessionPipeline()

    summary = run_session_pipeline(pipeline, request)
    as_dict = pipeline.to_result_dict(request, pipeline.process_input(request), summary)

    assert as_dict["pipelineName"] == "capture"
    assert as_dict["sessionId"] == "2026-09-23"
    assert "inputQuality" in as_dict
    assert "performance" in as_dict
