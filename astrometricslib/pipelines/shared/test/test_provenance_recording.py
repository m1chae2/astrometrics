"""Tests for the ids a pipeline run writes on its summary.

Covers the no-op behaviour when a run has no `job_id`, that a run writes
`provenance_activity_id` and `upstream_entity_id` on its summary, and the
helper functions runners use to note a stacked image as their input.
"""

from astrometricslib.models.quality.quality_summary import PipelineQualitySummaryBase
from astrometricslib.pipelines.shared.provenance_recording import (
    note_stacked_image_upstream,
    record_pipeline_run,
    stacked_image_entity_id,
)


def make_summary() -> PipelineQualitySummaryBase:
    """Build a minimal summary to write on.

    Returns
    -------
    summary : `PipelineQualitySummaryBase`
        A summary with no ids yet.
    """
    return PipelineQualitySummaryBase(pipeline_name="photometry", pipeline_version="1.2.0", target_id="M13")


def test_a_run_with_no_job_id_leaves_the_summary_bare() -> None:
    """Check a job-less run writes nothing."""
    summary = make_summary()
    record_pipeline_run(summary=summary, job_id=None)
    assert summary.provenance_activity_id is None
    assert summary.upstream_entity_id is None


def test_a_run_writes_its_job_and_input_on_the_summary() -> None:
    """Check both ids are written."""
    summary = make_summary()
    record_pipeline_run(summary=summary, job_id="job-1", upstream_entity_id="entity:stack-image:M13:abc")
    assert summary.provenance_activity_id == "job-1"
    assert summary.upstream_entity_id == "entity:stack-image:M13:abc"


def test_stacked_image_entity_id_is_deterministic_and_target_scoped() -> None:
    """Check the same path always resolves to the same id, per target."""
    first = stacked_image_entity_id("M13", "/library/M13/stack.fits")
    second = stacked_image_entity_id("M13", "/library/M13/stack.fits")
    different_target = stacked_image_entity_id("M81", "/library/M13/stack.fits")
    assert first == second
    assert first != different_target


def test_note_stacked_image_upstream_sets_the_input() -> None:
    """Check the helper changes the options dict a runner is building."""
    options: dict = {}
    note_stacked_image_upstream(options, "M13", "/library/M13/stack.fits")
    assert options == {"upstream_entity_id": stacked_image_entity_id("M13", "/library/M13/stack.fits")}


def test_note_stacked_image_upstream_does_nothing_with_no_stacked_image() -> None:
    """Check a target with no stack yet leaves the options dict untouched."""
    options: dict = {}
    note_stacked_image_upstream(options, "M13", None)
    assert options == {}
