"""Purpose: Tests that each job's end is told once, whoever ran the job.

Description: `JobWatch` reads the real job list of a test library. The jobs
are written as another program writes them, straight into that list.
"""

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib.jobs import JobStore, ProcessingJob
from backend.services.processing.job_watch import JobWatch
from backend.services.rpc_protocol import with_python_names


@pytest.fixture
def world(initialized_container: Any) -> tuple[JobWatch, MagicMock, Any]:
    """Give a watch, what it tells the apps, and a writer of jobs.

    Returns
    -------
    watch, told, write : `tuple`
        ``write(job_id, status, ended)`` records a job.
    """
    told = MagicMock()
    astrometrics = initialized_container.astrometrics
    store = JobStore(str(astrometrics.config.get_logs_db_path()))

    def write(job_id: str, status: str, ended: datetime | None = None) -> None:
        """Record a job as another program does."""
        # The job list keeps the computer's own time, without a zone.
        now = datetime.now().isoformat()
        end = (ended or datetime.now()).isoformat()
        store.upsert_job(
            ProcessingJob(
                id=job_id,
                target_id="M 13",
                job_type="stacking",
                status=status,
                created_at=now,
                updated_at=end,
                completed_at=None if status == "running" else end,
                output_metrics={"frames": 5},
            )
        )

    return JobWatch(astrometrics, told), told, write


def _ends(told: MagicMock) -> list[tuple[str, str]]:
    """List the ends that were told.

    Returns
    -------
    ends : `list` [`tuple`]
        Each job's id and how it ended.
    """
    return [(call.args[0]["id"], call.args[0]["status"]) for call in told.announce_job_ended.call_args_list]


def test_an_end_is_told_once_with_the_full_record(world: tuple[JobWatch, MagicMock, Any]) -> None:
    """While it runs, the apps get its record without stored numbers."""
    watch, told, write = world
    write("one", "running")
    watch.look()
    (running,) = told.update_processing_jobs.call_args.args[0]
    assert (running["id"], running["target_id"], running["output_metrics"]) == ("one", "M 13", None)
    assert _ends(told) == []
    write("one", "failed")
    watch.look()
    watch.look()
    assert _ends(told) == [("one", "failed")]
    assert told.announce_job_ended.call_args.args[0]["output_metrics"] == {"frames": 5}
    assert told.update_processing_jobs.call_args.args[0] == []


def test_a_job_that_ran_between_two_looks_is_told_too(world: tuple[JobWatch, MagicMock, Any]) -> None:
    """It was never in the list of running jobs."""
    watch, told, write = world
    watch.look()
    write("quick", "completed")
    watch.look()
    watch.look()
    assert _ends(told) == [("quick", "completed")]


def test_what_ended_before_the_app_started_is_not_told(world: tuple[JobWatch, MagicMock, Any]) -> None:
    """Nobody waits for it."""
    watch, told, write = world
    write("old", "running")
    write("old", "completed", ended=datetime.now() - timedelta(hours=1))
    watch.look()
    assert _ends(told) == []


def test_an_old_stored_result_gets_the_names_used_now() -> None:
    """Names of stars and files keep their case."""
    old = {"targetId": "M 13", "stagesRun": [{"stackPath": "/a/B.fits"}], "Vega": 1, "HD 1234": 2, "gain": 3}
    assert with_python_names(old) == {
        "target_id": "M 13",
        "stages_run": [{"stack_path": "/a/B.fits"}],
        "Vega": 1,
        "HD 1234": 2,
        "gain": 3,
    }
