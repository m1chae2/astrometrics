"""Purpose: Tests for the job each pipeline run records inside another job.

Description: A run made inside a job gets a child job of its own. These tests
check what the child keeps (versions, parameters, camera profile, catalogs)
and that the outer job still looks and behaves as one job: its log, progress,
cancel and the job list. The pipelines' own work is replaced by stand-ins.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
from astrometricslib.foundation import config as config_loader
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.jobs.runner import (
    JobHandle,
    current_job_id,
    registered_job,
    running_as_job,
)
from astrometricslib.foundation.jobs.store import JobStore, child_job_ids
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
)
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines import pipeline_runs
from astrometricslib.pipelines.shared import job_history

STACK = "/stacks/a_Stacked.fits"


@pytest.fixture
def job_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AppConfiguration]:
    """Point the job database and job log files at a throwaway folder.

    Yields
    ------
    config : `AppConfiguration`
        The settings of the throwaway library.
    """
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(tmp_path)}})
    monkeypatch.setattr(config, "get_logs_path", lambda: tmp_path / "logs")
    monkeypatch.setattr(config_loader, "get_configuration", lambda: config)
    monkeypatch.setattr(pipeline_runs, "get_configuration", lambda: config)
    logging.getLogger("astrometricslib").setLevel(logging.INFO)
    yield config


def _store(config: AppConfiguration) -> JobStore:
    """Open the throwaway job list.

    Returns
    -------
    store : `JobStore`
        The job list.
    """
    return JobStore(str(config.get_logs_db_path()))


def _target() -> Target:
    """Build a target with one stack.

    Returns
    -------
    target : `Target`
        The target.
    """
    return Target(id="M 1", stacks=[StackConfigurationResult(configuration_key="a", stacked_image=STACK)])


def _solve(target: Target, sigma: int) -> Callable[[JobHandle], pipeline_runs.RunSteps]:
    """Make stand-in steps that leave an astrometry summary.

    Parameters
    ----------
    target : `Target`
        The target.
    sigma : `int`
        A setting that tells the runs apart.

    Returns
    -------
    steps : `Callable`
        The steps.
    """

    def steps(job: JobHandle) -> pipeline_runs.RunSteps:
        """Store a summary, log a line and report progress.

        Returns
        -------
        done : `RunSteps`
            The stack.
        """
        assert current_job_id() == job.job_id
        logging.getLogger("astrometricslib.stand_in").info("solving with sigma %d", sigma)
        job.stage(sigma, f"Stage {sigma}")
        target.stacks[0].quality.astrometry = AstrometryQualitySummary(
            target_id=target.id,
            pipeline_version=f"9.{sigma}",
            resolved_parameters={"sigma": sigma, "inputs": "x", "outputs": "y", "rerun_reason": "z"},
            created_at=datetime.now(UTC),
            astrometry_metrics=AstrometryPipelineQualityMetrics.model_construct(),
        )
        return pipeline_runs.RunSteps(STACK)

    return steps


def _run(target: Target, steps: Callable, pipeline: str = "astrometry") -> object:
    """Do one run through the shared outer run.

    Returns
    -------
    result : `RunResult`
        The run.
    """
    return pipeline_runs.run_as_job(
        target, steps, job_type="analysis", pipeline=pipeline, save=lambda: None, slot=nullcontext()
    )


def test_two_runs_in_one_job_are_two_children_with_their_own_inputs(job_library: AppConfiguration) -> None:
    """Each run keeps its own versions and parameters, and the log is whole."""
    target = _target()
    with registered_job(job_type="analysis", target_id=target.id) as outer:
        first = _run(target, _solve(target, 3))
        second = _run(target, _solve(target, 5))
        assert current_job_id() == outer.job_id

    assert first.job.id != second.job.id != outer.job_id
    assert child_job_ids(str(job_library.get_logs_db_path()), outer.job_id) == [first.job.id, second.job.id]
    assert first.job.pipeline_version == "9.3"
    assert first.job.parameters == {"sigma": 3}
    assert second.job.pipeline_version == "9.5"
    assert second.job.parameters == {"sigma": 5}
    assert first.job.library_version
    assert first.job.status == "completed"

    listed = job_history.query_jobs(job_library)
    assert [job.id for job in listed.items] == [outer.job_id]
    assert listed.total == 1
    assert listed.items[0].parameters == {}

    store = _store(job_library)
    assert [job.id for job in store.get_recent_jobs()] == [outer.job_id]
    lines = [entry["message"] for entry in store.get_log_entries_for_job(outer.job_id)]
    assert "solving with sigma 3" in lines
    assert "solving with sigma 5" in lines
    own_lines = [entry["message"] for entry in store.get_log_entries_for_job(first.job.id)]
    assert "solving with sigma 3" in own_lines
    assert "solving with sigma 5" not in own_lines
    assert store.get_job(outer.job_id).message == "Stage 5"


def test_a_run_outside_a_job_is_a_listed_job(job_library: AppConfiguration) -> None:
    """A script's run has no parent and keeps what it used."""
    target = _target()
    result = _run(target, _solve(target, 3))

    listed = job_history.query_jobs(job_library)
    assert [job.id for job in listed.items] == [result.job.id]
    assert listed.items[0].parameters == {"sigma": 3}


def test_a_skipped_run_does_not_take_an_older_summary(job_library: AppConfiguration) -> None:
    """A skipped run records only the library version."""
    target = _target()
    _run(target, _solve(target, 3))
    skipped = _run(target, lambda job: pipeline_runs.RunSteps(STACK, "nothing changed"))
    unchanged = _run(target, lambda job: pipeline_runs.RunSteps(STACK))

    for result in (skipped, unchanged):
        assert result.job.library_version
        assert result.job.pipeline_version is None
        assert result.job.parameters == {}


def test_a_cancel_of_the_outer_job_reaches_the_child(job_library: AppConfiguration) -> None:
    """A cancelled outer job cancels its running child, for good."""
    target = _target()
    store = _store(job_library)
    seen: list[str] = []

    def steps(job: JobHandle) -> pipeline_runs.RunSteps:
        """Cancel the outer job while the child runs.

        Returns
        -------
        done : `RunSteps`
            The stack.
        """
        record = store.get_job(outer.job_id)
        record.status = "cancelled"
        store.upsert_job(record)
        seen.append(store.get_job(job.job_id).status)
        return pipeline_runs.RunSteps(STACK)

    with registered_job(job_type="analysis", target_id=target.id) as outer:
        result = _run(target, steps)

    assert seen == ["cancelled"]
    assert result.job.status == "cancelled"
    assert store.get_job(outer.job_id).status == "cancelled"


def test_a_child_of_a_borrowed_job_leaves_its_end_to_the_caller(job_library: AppConfiguration) -> None:
    """The backend's job gets progress from a run but is not finished by it."""
    target = _target()
    store = _store(job_library)
    with registered_job(job_type="analysis", target_id=target.id) as made:
        store_id = made.job_id
    record = store.get_job(store_id)
    record.status = "running"
    record.completed_at = None
    store.upsert_job(record)

    with running_as_job(store_id, store, job_type="analysis", target_id=target.id):
        result = _run(target, _solve(target, 4))

    assert result.job.status == "completed"
    assert store.get_job(store_id).status == "running"
    assert store.get_job(store_id).message == "Stage 4"


def test_interrupted_children_are_closed_with_their_parent(job_library: AppConfiguration) -> None:
    """A program that ends leaves neither the job nor its child open."""
    target = _target()
    store = _store(job_library)
    closed: list[str] = []

    def steps(job: JobHandle) -> pipeline_runs.RunSteps:
        """Close the jobs of a program that is taken to have ended.

        Returns
        -------
        done : `RunSteps`
            The stack.
        """
        closed.extend(found.id for found in store.interrupt_orphaned_jobs(lambda *_: False))
        return pipeline_runs.RunSteps(STACK)

    with registered_job(job_type="analysis", target_id=target.id) as outer:
        result = _run(target, steps)

    assert set(closed) == {outer.job_id, result.job.id}


def test_deleting_a_job_deletes_its_children(job_library: AppConfiguration) -> None:
    """A user's delete removes the whole run."""
    target = _target()
    with registered_job(job_type="analysis", target_id=target.id) as outer:
        result = _run(target, _solve(target, 3))
    store = _store(job_library)

    assert store.delete_job(outer.job_id)
    assert store.get_job(result.job.id) is None
    assert store.get_log_entries_for_job(result.job.id) == []


def _warn(config: AppConfiguration, job_id: str, metric: str) -> None:
    """Store one failed check under a job.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings of the throwaway library.
    job_id : `str`
        The job that made the check.
    metric : `str`
        The check's metric name.
    """
    QualityStore(quality_database_path(config)).write_measurements([
        QualityMeasurement(
            metric=metric,
            definitionVersion=1,
            subject=QualitySubject(level=SubjectLevel.RUN, subjectId="M 1/run", targetId="M 1"),
            status="measured",
            value=1.0,
            reason="skipped",
            checkOutcome=GateStatus.FAILED,
            checkLimit=QualityLimit(
                value=0.0,
                unit="count",
                tier=LimitTier.DESIGN_ESTIMATE,
                derivation="a test limit",
                registerEntry="STK-05",
            ),
            origin=MeasurementOrigin.MEASURED,
            runId=job_id,
            jobId=job_id,
            measuredAt=datetime.now(UTC),
        )
    ])


def _warned(config: AppConfiguration, job_id: str) -> list[str]:
    """List the metrics a job warns about.

    Returns
    -------
    metrics : `list` [`str`]
        One for each warning.
    """
    return sorted(warning.metric for warning in job_history.get_job_warnings(config, job_id).warnings)


def test_a_stacking_run_keeps_the_warnings_of_its_picture(job_library: AppConfiguration) -> None:
    """The stack panel reads the stacking child and sees the picture's too."""
    target = _target()
    nothing = lambda job: pipeline_runs.RunSteps(STACK)  # ruff: ignore[lambda-assignment]

    def run(job_type: str, pipeline: str) -> str:
        """Do one empty run.

        Returns
        -------
        job_id : `str`
            The run's job.
        """
        return pipeline_runs.run_as_job(
            target, nothing, job_type=job_type, pipeline=pipeline, save=lambda: None, slot=None
        ).job.id

    with registered_job(job_type="stacking", target_id=target.id) as outer:
        first = run("stacking", "stacking")
        first_picture = run("preview", "enhancement")
        second = run("stacking", "stacking")
        second_picture = run("preview", "enhancement")
    _warn(job_library, first, "stacking.gate_flat_noise")
    _warn(job_library, first_picture, "stacking.notice_preview_step_skipped")
    _warn(job_library, second, "stacking.gate_frames")
    _warn(job_library, second_picture, "stacking.notice_picture")

    assert _warned(job_library, first) == [
        "stacking.gate_flat_noise",
        "stacking.notice_preview_step_skipped",
    ]
    assert _warned(job_library, second) == ["stacking.gate_frames", "stacking.notice_picture"]
    assert len(_warned(job_library, outer.job_id)) == 4
