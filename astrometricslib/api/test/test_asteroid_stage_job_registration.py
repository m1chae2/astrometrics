"""Purpose: Unit tests for job registration in the asteroid stage.

Description: `processing.asteroids.run(stack)` runs the asteroid search
through the same stage runner as the other pipelines. The run must show up in
the job list, closed out correctly on both success and failure, so a search
started from a script appears in the app. A script that wants other search
settings passes them to the stage runner, which checks them before any work.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from astrometricslib._internal.testing import stack_to_run
from astrometricslib.api.processing import ProcessingPipelines
from astrometricslib.foundation import config as config_loader
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.models.processing_results import RunResult
from astrometricslib.models.target import Target
from astrometricslib.pipelines.asteroid_detection.pipeline import AsteroidDetectionPipeline

_ZERO_CANDIDATE_METRICS = {
    "frames_with_wcs_estimate": 0,
    "frames_excluded_missing_pointing_metadata": 0,
    "candidates_detected": 0,
    "candidates_persistence_confirmed": 0,
    "candidates_rate_linearity_confirmed": 0,
    "candidates_ephemeris_matched": 0,
}


@pytest.fixture
def isolated_job_logging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[str, AppConfiguration]]:
    """Point the job database and job log files at a throwaway folder.

    Yields
    ------
    logs_database_path : `str`
        Path to the throwaway logs database the test should read back.
    config : `AppConfiguration`
        The settings that point at the throwaway folder.
    """
    library_path = tmp_path / "library"
    library_path.mkdir(parents=True, exist_ok=True)
    logs_path = tmp_path / "logs"
    logs_path.mkdir(parents=True, exist_ok=True)

    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    monkeypatch.setattr(config, "get_logs_path", lambda: logs_path)
    monkeypatch.setattr(config_loader, "get_configuration", lambda: config)

    yield config.get_logs_db_path(), config


def _read_jobs(logs_database_path: str, target_id: str) -> list:
    """Read back every job recorded for one target.

    Returns
    -------
    jobs : `list`
        The stored `ProcessingJob` records, newest first.
    """
    from astrometricslib.foundation.jobs.store import JobStore

    return JobStore(logs_database_path).get_jobs_by_target(target_id)


def _fake_process_with_zero_candidates(
    self: AsteroidDetectionPipeline, *args: object, **kwargs: object
) -> list:
    """Stand in for `AsteroidDetectionPipeline.process`, finding nothing.

    Returns
    -------
    candidates : `list`
        Always empty.
    """
    self.last_run_metrics = dict(_ZERO_CANDIDATE_METRICS)
    return []


def _pipelines(config: AppConfiguration) -> ProcessingPipelines:
    """Build the processing API on a storage stand-in.

    Returns
    -------
    pipelines : `ProcessingPipelines`
        The API, with a mock storage the asteroid stage never touches.
    """
    from unittest.mock import MagicMock

    return ProcessingPipelines(config, MagicMock())


def _run(config: AppConfiguration, target_id: str) -> RunResult:
    """Search one made-up stack of a target for asteroids.

    Returns
    -------
    result : `RunResult`
        The run.
    """
    pipelines = _pipelines(config)
    return pipelines.asteroids.run(stack_to_run(pipelines, Target(id=target_id), "/fake/stack.fits"))


def test_a_successful_run_records_a_completed_job(
    isolated_job_logging: tuple[str, AppConfiguration], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a clean run, even with zero candidates, is recorded completed."""
    logs_database_path, config = isolated_job_logging
    monkeypatch.setattr(AsteroidDetectionPipeline, "process", _fake_process_with_zero_candidates)

    result = _run(config, "AsteroidJobTarget")

    assert result.outcome == "ran"
    jobs = _read_jobs(logs_database_path, "AsteroidJobTarget")
    assert len(jobs) == 1
    # "analysis", the job type every analysis stage records.
    assert jobs[0].job_type == "analysis"
    assert jobs[0].status == "completed"
    assert jobs[0].progress_current == 100
    assert result.job.id == jobs[0].id


def test_a_failing_run_records_a_failed_job_and_still_raises(
    isolated_job_logging: tuple[str, AppConfiguration], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a pipeline error is recorded but never swallowed."""
    logs_database_path, config = isolated_job_logging

    def _explode(self: AsteroidDetectionPipeline, *args: object, **kwargs: object) -> object:
        """Stand in for a pipeline that fails.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("pipeline blew up")

    monkeypatch.setattr(AsteroidDetectionPipeline, "process", _explode)

    with pytest.raises(RuntimeError, match="pipeline blew up"):
        _run(config, "AsteroidJobFailureTarget")

    jobs = _read_jobs(logs_database_path, "AsteroidJobFailureTarget")
    assert len(jobs) == 1
    assert jobs[0].status == "failed"


def test_the_api_supplies_the_time_so_the_analysis_run_stores_quality_rows(
    isolated_job_logging: tuple[str, AppConfiguration], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a run started through the API stores time-zone-aware rows.

    The pipelines never read the clock, so the API supplies `measured_at`.
    """
    from astrometricslib._internal.drivers import quality_store
    from astrometricslib._internal.drivers.quality_store import QualityStore

    _, config = isolated_job_logging
    library_path = Path(config.get_library_path())
    # The quality store finds its database through the process-wide settings.
    # It imported `get_configuration` by name, so the fixture's patch of the
    # settings module does not reach it once it has been imported (by an
    # earlier test); patch the store's own name too, or it would write to
    # the real library.
    monkeypatch.setattr(quality_store, "get_configuration", lambda: config)
    monkeypatch.setattr(AsteroidDetectionPipeline, "process", _fake_process_with_zero_candidates)

    _run(config, "AsteroidQualityTarget")

    store = QualityStore(str(library_path / "astrometrics.db"))
    rows = store.query(target_id="AsteroidQualityTarget", latest_only=False)
    assert rows
    assert all(row.measured_at.tzinfo is not None for row in rows)
    assert all(row.job_id for row in rows)


def test_a_dictionary_of_settings_reaches_the_pipeline(
    isolated_job_logging: tuple[str, AppConfiguration], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A settings dictionary given to the stage runner reaches the pipeline."""
    from unittest.mock import MagicMock

    from astrometricslib.pipelines.tasks import run_target_stages

    seen: list[float] = []

    def remember_settings(self: AsteroidDetectionPipeline, *args: object, **kwargs: object) -> list:
        """Record the threshold the pipeline was built with.

        Returns
        -------
        candidates : `list`
            Always empty.
        """
        seen.append(self.config.detection_threshold_sigma)
        return _fake_process_with_zero_candidates(self)

    monkeypatch.setattr(AsteroidDetectionPipeline, "process", remember_settings)

    run_target_stages(
        Target(id="AsteroidSettingsTarget"),
        ("asteroids",),
        {"asteroids": {"moving_object_config": {"detection_threshold_sigma": 4.0}}},
        MagicMock(),
    )

    assert seen == [4.0]


@pytest.mark.parametrize(
    "settings",
    [{"detection_treshold_sigma": 4.0}, {"detection_threshold_sigma": "high"}, 4.0],
    ids=["unknown key", "wrong kind of value", "not a dictionary"],
)
def test_bad_settings_are_refused_before_any_work(
    isolated_job_logging: tuple[str, AppConfiguration], settings: object
) -> None:
    """A misspelled key, a bad value or a non-dictionary is refused."""
    from astrometricslib.foundation.errors import InvalidArgumentError
    from astrometricslib.pipelines.asteroid_detection.runner import moving_object_config_from_options

    logs_database_path, _unused_config = isolated_job_logging

    with pytest.raises(InvalidArgumentError):
        moving_object_config_from_options(settings)

    assert _read_jobs(logs_database_path, "AsteroidRefusedTarget") == []
