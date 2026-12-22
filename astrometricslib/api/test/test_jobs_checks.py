"""Tests for `Jobs.get_checks` and its owner, `job_history.get_job_checks`.

A check is a stored quality measurement of the job that was compared with a
limit. The tests store rows with every outcome under two jobs and check what
is listed, and how an empty list differs from an unknown job.
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.api.jobs import Jobs
from astrometricslib.foundation.errors import NotFoundError
from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.store import JobStore
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.limit import LimitTier, QualityLimit
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.pipelines.shared.job_history import get_job_checks

MEASURED_AT = datetime(2026, 11, 1, 3, 0, tzinfo=UTC)


def _row(
    metric: str, job_id: str | None, outcome: GateStatus | None, subject_id: str = "M 13/run"
) -> QualityMeasurement:
    """Build one stored row of a job with a given check outcome.

    Returns
    -------
    row : `QualityMeasurement`
        A measurement. Passed and failed rows carry a limit.
    """
    limit = (
        QualityLimit(
            value=0.5,
            unit="fraction",
            tier=LimitTier.DESIGN_ESTIMATE,
            derivation="a test limit",
            registerEntry="STK-05",
        )
        if outcome in (GateStatus.PASSED, GateStatus.FAILED)
        else None
    )
    return QualityMeasurement(
        metric=metric,
        definitionVersion=1,
        subject=QualitySubject(level=SubjectLevel.RUN, subjectId=subject_id, targetId="M 13"),
        status="measured",
        value=0.7,
        reason=f"{metric} reason" if outcome is not None else "",
        checkOutcome=outcome,
        checkLimit=limit,
        origin=MeasurementOrigin.MEASURED,
        runId=job_id or "run-1",
        jobId=job_id,
        measuredAt=MEASURED_AT,
    )


@pytest.fixture
def jobs(tmp_path: Path) -> Jobs:
    """Make a `Jobs` over a logs database and a quality database.

    Job ``job-a`` has one failed, one passed and one not-checked row, and a
    plain value. Job ``job-b`` has only a passed row. Job ``job-c`` is in the
    logs database and stored no rows.

    Returns
    -------
    jobs : `Jobs`
        The interface under test.
    """
    logs = tmp_path / "log.db"
    job_store = JobStore(str(logs))
    for job_id in ("job-a", "job-b", "job-c"):
        job_store.upsert_job(
            ProcessingJob(
                id=job_id,
                target_id="M 13",
                job_type="stacking",
                status="completed",
                progress_current=1,
                progress_total=1,
                created_at=MEASURED_AT.isoformat(),
                updated_at=MEASURED_AT.isoformat(),
            )
        )
    (tmp_path / "library").mkdir()
    QualityStore(str(tmp_path / "library" / "astrometrics.db")).write_measurements([
        _row("stacking.gate_flat_noise", "job-a", GateStatus.FAILED),
        _row("stacking.gate_flat_level", "job-a", GateStatus.PASSED),
        _row("stacking.gate_dark_level", "job-a", GateStatus.NOT_CHECKED),
        _row("stacking.frames_stacked_count", "job-a", None),
        _row("stacking.gate_flat_noise", "job-b", GateStatus.PASSED),
        _row("photometry.gate_flat_noise", None, GateStatus.FAILED),
    ])
    configuration = SimpleNamespace(
        get_logs_db_path=lambda: str(logs), get_library_path=lambda: str(tmp_path / "library")
    )
    return Jobs(configuration, None)


def test_every_check_is_listed_with_its_outcome(jobs: Jobs) -> None:
    """Passed, failed and not-checked rows are listed; a plain value is not."""
    checks = jobs.get_checks(jobs.get("job-a"))
    assert checks.total == 3
    assert {check.name: check.outcome for check in checks} == {
        "stacking.gate_flat_noise": "failed",
        "stacking.gate_flat_level": "passed",
        "stacking.gate_dark_level": "not_checked",
    }
    warning = next(check for check in checks if check.outcome == "failed")
    assert warning.pipeline == "stacking"
    assert warning.value == pytest.approx(0.7)
    assert warning.limit == pytest.approx(0.5)
    assert warning.register_entry == "STK-05"
    assert warning.reason == "stacking.gate_flat_noise reason"


def test_a_job_with_no_checks_is_distinct_from_an_unknown_job(jobs: Jobs) -> None:
    """A quiet job has an empty list; a bad id is an error."""
    assert jobs.get_checks(jobs.get("job-c")).total == 0
    with pytest.raises(NotFoundError):
        get_job_checks(jobs._config, "no-such-job")


def test_checks_of_a_job_missing_from_the_logs_are_still_listed(tmp_path: Path) -> None:
    """The owner lists the checks of a job whose record is gone."""
    (tmp_path / "library").mkdir()
    QualityStore(str(tmp_path / "library" / "astrometrics.db")).write_measurements([
        _row("stacking.gate_flat_noise", "job-lost", GateStatus.FAILED)
    ])
    configuration = SimpleNamespace(
        get_logs_db_path=lambda: str(tmp_path / "missing.db"),
        get_library_path=lambda: str(tmp_path / "library"),
    )
    assert get_job_checks(configuration, "job-lost").total == 1


def test_checks_with_no_job_are_not_listed_for_any_job(jobs: Jobs) -> None:
    """A row with no job id belongs to no job."""
    assert all(check.pipeline != "photometry" for check in jobs.get_checks(jobs.get("job-a")))


def test_old_checks_of_removed_metrics_are_still_read(tmp_path: Path) -> None:
    """Rows of names no longer declared do not break the listing."""
    QualityStore(str(tmp_path / "astrometrics.db")).write_measurements([
        _row("stacking.background_tilt_fraction", "job-old", None),
        _row("stacking.gate_no_longer_declared", "job-old", GateStatus.FAILED),
    ])
    configuration = SimpleNamespace(
        get_logs_db_path=lambda: str(tmp_path / "log.db"), get_library_path=lambda: str(tmp_path)
    )

    assert [check.name for check in get_job_checks(configuration, "job-old")] == [
        "stacking.gate_no_longer_declared"
    ]
