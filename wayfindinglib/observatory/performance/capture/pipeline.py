"""Purpose: Run the capture analysis for one observing night.

Description: Ties the three capture stages to the shared session-analysis
interface. Pre-processing judges the data, processing measures it, and
post-processing recommends. The request carries everything the stages need,
so the analysis is a pure function of it: the same request always gives the
same summary. Gathering the request from storage is the caller's job
(`night_analysis.capture_night_analysis`).
"""

from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import BaseModel

from wayfindinglib.models.session.capture_frame import CaptureFrame
from wayfindinglib.models.session.capture_quality import (
    CaptureEfficiency,
    CaptureInputQuality,
    CaptureSessionAnalysis,
)
from wayfindinglib.models.session.ekos_session import EkosCapture
from wayfindinglib.observatory.performance.capture.post_processing.recommend_for_capture import (
    recommend_for_capture,
)
from wayfindinglib.observatory.performance.capture.pre_processing.assess_capture_input_quality import (
    assess_capture_input_quality,
)
from wayfindinglib.observatory.performance.capture.processing.measure_capture_performance import (
    measure_efficiency,
)
from wayfindinglib.observatory.performance.nights.pipeline_base import (
    SessionAnalysisPipeline,
    SessionAnalysisRequest,
    SessionAnalysisResult,
    run_session_pipeline,
)


@dataclass(kw_only=True)
class CaptureAnalysisRequest(SessionAnalysisRequest):
    """Everything the capture analysis needs for one night.

    Attributes
    ----------
    frames : `list` [`CaptureFrame`]
        The night's light frames taken with the equipment in use.
    captures : `list` [`EkosCapture`]
        Every exposure Ekos finished that night.
    aborted_captures : `int`
        How many exposures Ekos cancelled that night.
    has_ekos_record : `bool`
        Whether any Ekos session record exists for the night.
    dark_temperature_tolerance_c : `float`
        How far, in degrees Celsius, a dark frame's temperature may differ
        from a light frame's and still calibrate it, as the science library
        matches them.
    """

    dark_temperature_tolerance_c: float
    frames: list[CaptureFrame] = field(default_factory=list)
    captures: list[EkosCapture] = field(default_factory=list)
    aborted_captures: int = 0
    has_ekos_record: bool = False


class CaptureSessionPipeline(SessionAnalysisPipeline):
    """The three-stage analysis of one night of captured frames."""

    @property
    def pipeline_name(self) -> str:
        """The name this analysis records itself under.

        Returns
        -------
        name : `str`
            ``"capture"``.
        """
        return "capture"

    def process_input(self, request: CaptureAnalysisRequest) -> SessionAnalysisResult:
        """Judge the night's capture data (pre-processing).

        Returns
        -------
        result : `SessionAnalysisResult`
            Carries the input-quality assessment. `has_work` is `False` when
            there are too few frames to analyse.
        """
        input_quality = assess_capture_input_quality(
            request.frames,
            request.captures,
            request.aborted_captures,
            request.has_ekos_record,
            request.envelope,
            request.limits_equipment_match,
            request.dark_temperature_tolerance_c,
        )
        return SessionAnalysisResult(has_work=input_quality.has_enough_frames, input_quality=input_quality)

    def run(self, request: CaptureAnalysisRequest, result: SessionAnalysisResult) -> SessionAnalysisResult:
        """Measure how much of the night went to exposing (processing).

        Returns
        -------
        result : `SessionAnalysisResult`
            The same result with the measurement added.
        """
        result.performance = measure_efficiency(request.frames)
        return result

    def validate_output(
        self, request: CaptureAnalysisRequest, result: SessionAnalysisResult
    ) -> CaptureSessionAnalysis:
        """Recommend, and build the night's summary (post-processing).

        Returns
        -------
        summary : `CaptureSessionAnalysis`
            The three stages' results and the recommendations. A warning is a
            recommendation whose kind is ``warning``.
        """
        input_quality: CaptureInputQuality = result.input_quality
        performance: CaptureEfficiency = result.performance or CaptureEfficiency()
        recommendations = recommend_for_capture(input_quality, request.envelope)
        resolved: dict[str, Any] = {
            "limits_equipment_match": request.limits_equipment_match,
            "dark_temperature_tolerance_c": request.dark_temperature_tolerance_c,
        }
        if request.envelope is not None:
            name = "capture_abort_fraction_high_limit"
            resolved[name] = request.envelope.value(name)
        return CaptureSessionAnalysis(
            session_id=request.session_id,
            equipment_fingerprint=request.equipment_fingerprint,
            resolved_parameters=resolved,
            input_quality=input_quality,
            performance=performance,
            recommendations=recommendations,
        )

    def to_result_dict(
        self, request: CaptureAnalysisRequest, result: SessionAnalysisResult, summary: BaseModel
    ) -> dict[str, Any]:
        """Shape the summary for callers.

        Returns
        -------
        result_dict : `dict`
            The summary as plain data, keyed by its camelCase aliases.
        """
        return summary.model_dump(mode="json", by_alias=True)


def analyze_capture_session_request(request: CaptureAnalysisRequest) -> CaptureSessionAnalysis:
    """Run the capture analysis on a prepared request.

    Parameters
    ----------
    request : `CaptureAnalysisRequest`
        The night's data and limits.

    Returns
    -------
    analysis : `CaptureSessionAnalysis`
        The three-stage analysis of the night.
    """
    return cast("CaptureSessionAnalysis", run_session_pipeline(CaptureSessionPipeline(), request))
