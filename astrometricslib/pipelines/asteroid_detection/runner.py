"""Searches a target's images for moving objects (asteroids).

Runs `AsteroidDetectionPipeline`, which returns every candidate it found --
including the ones it eventually rejected, so their rejection reasons can
still be summarized -- and keeps only the candidates that survived far
enough to be worth a look. Unlike the other three pipelines, this one has
no stars to save: candidates go straight onto the target record, not into
the shared star catalog.
"""

from typing import Any

from pydantic import ValidationError

from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.moving_object import CascadeStage
from astrometricslib.models.moving_object_config import MovingObjectConfig, MovingObjectConfigLoader
from astrometricslib.models.quality.quality_summary import (
    ASTEROID_DETECTION_PIPELINE_VERSION,
    AsteroidDetectionPipelineQualityMetrics,
    AsteroidDetectionQualitySummary,
)
from astrometricslib.pipelines.asteroid_detection.record_quality import (
    asteroid_run_gates,
    record_asteroid_quality,
)
from astrometricslib.pipelines.pipeline_base import (
    AnalysisPipeline,
    PipelineRequest,
    Result,
    run_pipeline,
)
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.shared.stack_entries import newest_stack_path, stack_entry_for_path


def moving_object_config_from_options(values: Any) -> MovingObjectConfig | None:
    """Turn the ``moving_object_config`` option into the settings model.

    A script that runs the search with its own settings passes the
    settings as a plain dictionary. Its keys are the field names of
    `MovingObjectConfig` (for example ``detection_threshold_sigma``). A key
    that is left out keeps the model's default value (not the value in the
    configuration file). A key that names no
    setting is refused, so a misspelled setting is never ignored. This
    follows the rule for the other stage options, where an unknown option is
    refused too.

    Parameters
    ----------
    values : `dict` or `None`
        The settings, or `None` for the settings in the configuration file.
        An empty dictionary means every setting at its default value.

    Returns
    -------
    moving_object_config : `MovingObjectConfig` or `None`
        The checked settings, or `None` when ``values`` is `None`.

    Raises
    ------
    InvalidArgumentError
        If ``values`` is not a dictionary, names a setting that does not
        exist, or holds a value of the wrong kind.
    """
    if values is None:
        return None
    if not isinstance(values, dict):
        raise InvalidArgumentError(
            f"moving_object_config must be a dictionary of settings, not {type(values).__name__}."
        )
    known = set(MovingObjectConfig.model_fields)
    unknown = sorted(str(key) for key in values if key not in known)
    if unknown:
        raise InvalidArgumentError(
            f"Unknown moving_object_config setting(s): {', '.join(unknown)}. "
            f"Choose from: {', '.join(sorted(known))}."
        )
    try:
        return MovingObjectConfig(**values)
    except ValidationError as error:
        raise InvalidArgumentError(f"Invalid moving_object_config: {error}") from error


def _searched_stack(request: PipelineRequest) -> str:
    """Give the stack a run searches: the one it names, else the newest.

    Parameters
    ----------
    request : `PipelineRequest`
        The run.

    Returns
    -------
    path : `str`
        ``request.path`` when it is set, else the target's newest imaging
        stack, else an empty string (the search then reports that the target
        has no stack).
    """
    return str(request.path or newest_stack_path(request.target, spectral=False) or "")


class AsteroidDetectionPipelineAdapter(AnalysisPipeline):
    """Adapts `AsteroidDetectionPipeline` to the shared `AnalysisPipeline`."""

    @property
    def pipeline_name(self) -> str:
        """See `AnalysisPipeline.pipeline_name`.

        Returns
        -------
        pipeline_name : `str`
            Always ``"asteroid_detection"``.
        """
        return "asteroid_detection"

    def process_input(self, request: PipelineRequest) -> Result:
        """Asteroid detection has no "nothing to do" case to check.

        `AsteroidDetectionPipeline.process` already tolerates a target
        with no usable frames -- it just reports zero candidates -- so
        there is no "nothing to do" case to catch before running it.

        Returns
        -------
        result : `Result`
            Always `has_work=True`.
        """
        return Result()

    def run(self, request: PipelineRequest, result: Result) -> Result:
        """Search for moving objects and keep only the surviving candidates.

        Returns
        -------
        result : `Result`
            `candidates` is the surviving subset, already written onto
            `request.target.asteroid_detection.candidates` -- this
            pipeline's one genuine output side effect, since its result
            has no catalog counterpart to record through the catalog_access.
        """
        from astrometricslib.pipelines.asteroid_detection.pipeline import (
            AsteroidDetectionPipeline,
        )

        target = request.target
        pipeline = AsteroidDetectionPipeline(
            config=moving_object_config_from_options(request.options.get("moving_object_config"))
        )
        light_frames = [
            (frame.path, frame.timestamp)
            for frame in (request.frames if request.frames is not None else target.frames)
            if frame.role == "LIGHT" and frame.timestamp is not None
        ]
        all_candidates = pipeline.process(target.id, _searched_stack(request), light_frames)
        metrics = pipeline.last_run_metrics
        # Record only candidates that survived the discrimination
        # cascade (or were matched to a known body) -- `process()`
        # deliberately returns every rejected chain too (cosmic
        # rays, hot pixels, missed stars) so `metrics` above can
        # summarize them, but writing all of those into the
        # target's recorded record is unbounded: a single dense
        # field can produce tens of thousands of single-frame noise
        # chains, each carrying its own frame-detection payload.
        target.asteroid_detection.candidates = [
            candidate
            for candidate in all_candidates
            if candidate.cascade_stage
            in (CascadeStage.RATE_LINEARITY_CONFIRMED, CascadeStage.EPHEMERIS_MATCHED)
        ]

        return Result(candidates=target.asteroid_detection.candidates, payload={"metrics": metrics})

    def validate_output(self, request: PipelineRequest, result: Result) -> AsteroidDetectionQualitySummary:
        """Build the quality summary and flag anything worth a look.

        Returns
        -------
        summary : `AsteroidDetectionQualitySummary`
            Flagged when frames were excluded for missing pointing
            metadata, or when a candidate was confirmed as a mover but
            not matched to a known body.
        """
        from astrometricslib.pipelines.shared.target_sessions import (
            build_target_session_breakdown,
            derive_target_sessions,
        )

        target = request.target
        metrics = result.payload["metrics"]

        light_frames = [
            frame
            for frame in (request.frames if request.frames is not None else target.frames)
            if frame.role == "LIGHT"
        ]
        asteroid_detection_sessions = derive_target_sessions(target.id, light_frames)
        # Per-session frame-exclusion identity isn't tracked by the
        # pipeline today (only the aggregate
        # frames_excluded_missing_pointing_metadata count is), so no
        # excluded_paths is passed here -- every session reports 0 frames
        # clipped rather than fabricating a breakdown.
        asteroid_detection_session_breakdown = build_target_session_breakdown(asteroid_detection_sessions)

        summary = AsteroidDetectionQualitySummary(
            target_id=target.id,
            target_session_ids=[session.id for session in asteroid_detection_sessions],
            target_session_breakdown=asteroid_detection_session_breakdown,
            asteroid_detection_metrics=AsteroidDetectionPipelineQualityMetrics(**metrics),
        )
        candidates_awaiting_recovery = sum(
            1
            for candidate in result.candidates
            if candidate.cascade_stage == CascadeStage.RATE_LINEARITY_CONFIRMED
        )
        moving_object_config = moving_object_config_from_options(
            request.options.get("moving_object_config")
        ) or (MovingObjectConfigLoader.load_moving_object_config())
        gates = asteroid_run_gates(
            metrics,
            moving_object_config.min_frames_for_persistence,
            candidates_awaiting_recovery,
            moving_object_config.residual_rms_max_multiple,
        )
        for gate in gates:
            summary.record_gate(gate)

        # The same counts and gates, stored as measurements next to the
        # summary. The context is None when the caller gave no time; then
        # nothing is stored (a warning says so). A storage failure is logged
        # inside and never fails the run.
        measurement_context = PipelineRunContext.from_options(
            target.id, self.pipeline_name, ASTEROID_DETECTION_PIPELINE_VERSION, request.options
        )
        if measurement_context is not None:
            record_asteroid_quality(metrics, gates, measurement_context)

        from astrometricslib.pipelines.shared.applied_camera_profile import (
            most_common_camera_name,
            record_camera_profile,
        )

        record_camera_profile(summary, most_common_camera_name(light_frames), measurement_context)
        return summary

    def to_result_dict(
        self, request: PipelineRequest, result: Result, summary: AsteroidDetectionQualitySummary
    ) -> dict[str, Any]:
        """Build the result dict asteroid detection's callers expect back.

        Returns
        -------
        result_dict : `dict`
            Has ``"status"``, ``"targetId"``, ``"analysisMode"``,
            candidate counts at each stage of the discrimination
            cascade, and ``"candidates"`` (the surviving candidates).
        """
        metrics = result.payload["metrics"]
        return {
            "status": "completed",
            "targetId": request.target.id,
            "analysisMode": "asteroid_detection",
            "candidatesDetected": metrics.get("candidates_detected", 0),
            "candidatesRateLinearityConfirmed": metrics.get("candidates_rate_linearity_confirmed", 0),
            "candidatesEphemerisMatched": metrics.get("candidates_ephemeris_matched", 0),
            "candidates": result.candidates,
        }


def run_asteroid_detection_analysis(
    target,  # ruff: ignore[missing-type-function-argument]
    frames: Any,  # the frames of the stack's camera and optic; `None` means every frame of the target
    filter_type: Any,  # unused; asteroid detection has no filter concept
    catalog_access: Any,  # unused; candidates record on the target record, not via the catalog_access
    path: Any,  # the stack to search; the newest imaging stack when left out
    **kwargs,  # ruff: ignore[missing-type-kwargs]
) -> dict[str, Any]:
    """Search a target's light frames for moving objects.

    A thin wrapper kept at this name and signature for
    `dispatch.PIPELINE_RUNNERS` -- the actual work is
    `AsteroidDetectionPipelineAdapter`, run through the shared
    input/main/output processing cycle in `run_pipeline`.

    Parameters
    ----------
    target : `Target`
        The target to search. Its `asteroid_detection.candidates` and
        `asteroid_detection.quality_summary` are set by this call.
    frames : `list` [`FrameRecord`] or `None`
        The frames to search. `None` means every frame of the target. The
        analysis run passes only the frames of the stack's camera and optic.
    filter_type : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    catalog_access : `Any`
        Unused. Present so every pipeline runner shares one call signature.
    path : `str` or `None`
        The stack to search. Left out, the target's newest imaging stack.

    Returns
    -------
    result : `dict`
        Has ``"status"``, ``"targetId"``, ``"analysisMode"``, candidate
        counts at each stage of the discrimination cascade, and
        ``"candidates"`` (the surviving candidates, same list as
        `target.asteroid_detection.candidates`).
    """
    from astrometricslib.pipelines.shared.provenance_recording import note_stacked_image_upstream

    stack_path = path or newest_stack_path(target, spectral=False)
    note_stacked_image_upstream(kwargs, target.id, stack_path, "input_image")
    stack_entry = stack_entry_for_path(target, stack_path)
    astrometry_summary = stack_entry.quality.astrometry if stack_entry is not None else None
    astrometry_summary = astrometry_summary or target.quality.astrometry
    astrometry_activity_id = astrometry_summary.provenance_activity_id if astrometry_summary else None
    if astrometry_activity_id is not None:
        kwargs.setdefault("informant_activity_ids", []).append(astrometry_activity_id)

    request = PipelineRequest(
        target=target,
        catalog_access=catalog_access,
        frames=frames,
        filter_type=filter_type,
        path=stack_path,
        options=kwargs,
    )
    return run_pipeline(AsteroidDetectionPipelineAdapter(), request)
