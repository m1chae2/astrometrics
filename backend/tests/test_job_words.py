"""Purpose: Tests for what the job lists show and how a job is worded.

Description: `job_words` decides once for the desktop and the phone: no test
runs, an automatic download only when it failed, a failure as one plain
sentence that leaves the list once the same work succeeded, and no program
text. The list tests build a small logs database and read it through the real
library.
"""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.api.jobs import Jobs
from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.store import JobStore
from backend.services.processing.job_history_service import JobHistoryService
from backend.services.processing.job_words import failure_sentence

_PROGRAM_TEXT = (
    "[Errno 2] No such file or directory: '/library/stacks/NGC 2403/NGC_2403_L_Stacked_exp300s.fits'",
    "No remote target folder matches 'NGC 2024'. Remote target folders: Albireo, M_1.",
    "list index out of range",
    "Traceback (most recent call last): KeyError: 'frames'",
    "Command '['siril-cli', '-s', 'stack.ssf']' returned non-zero exit status 1.",
    "Unable to allocate 1.2 GiB for an array with shape (9576, 6388) and data type float64",
)


def _job(job_id: str, minute: int, **changes: Any) -> ProcessingJob:
    """Build a finished stacking job of M 13 created at a given minute.

    Returns
    -------
    job : `ProcessingJob`
        The record, with `changes` put in.
    """
    created = (datetime(2026, 10, 1) + timedelta(minutes=minute)).isoformat()
    values: dict[str, Any] = {
        "id": job_id,
        "target_id": "M 13",
        "job_type": "stacking",
        "status": "completed",
        "created_at": created,
        "updated_at": created,
    }
    return ProcessingJob(**(values | changes))


def _service(folder: Path, *records: ProcessingJob) -> JobHistoryService:
    """Make a service over a logs database holding some jobs.

    Returns
    -------
    service : `JobHistoryService`
        The service under test.
    """
    path = str(folder / "log.db")
    store = JobStore(path)
    for record in records:
        store.upsert_job(record)
    jobs = Jobs(SimpleNamespace(get_logs_db_path=lambda: path), None)
    return JobHistoryService(SimpleNamespace(jobs=jobs))


def _listed(service: JobHistoryService, **filters: Any) -> list[str]:
    """List the ids of a job list.

    Returns
    -------
    ids : `list` [`str`]
        Newest first.
    """
    return [job["id"] for job in service.query(**filters).jobs]


@pytest.mark.parametrize("message", _PROGRAM_TEXT)
def test_a_failure_never_shows_program_text(message: str) -> None:
    """Whatever a program wrote, the screen gets one plain sentence."""
    sentence = failure_sentence("stacking", message)

    assert sentence.startswith("The stack was not made")
    assert sentence.endswith(".")
    assert not any(mark in sentence for mark in ("/", "_", "'", "[", "Error", "float"))


def test_a_reason_is_told_when_it_can_be() -> None:
    """The reason is named for the failures the user can do something about."""
    assert failure_sentence("remote_sync", "No remote target folder matches 'M 5'. Folders: M_1.") == (
        "The pictures were not downloaded: the telescope computer has no folder for this target."
    )
    assert failure_sentence("remote_sync", "ssh: connect to host pi port 22: Connection refused") == (
        "The pictures were not downloaded: the telescope computer could not be reached."
    )
    assert failure_sentence("stacking", "[Errno 28] No space left on device") == (
        "The stack was not made: the disk is full."
    )


def test_a_plain_sentence_is_kept() -> None:
    """A failure that already reads plainly keeps its own words."""
    assert failure_sentence("stacking", "No light frames of M 13 are left to stack") == (
        "No light frames of M 13 are left to stack"
    )


def test_test_runs_and_automatic_downloads_are_not_listed(tmp_path: Path) -> None:
    """Only the user's own work and failed automatic downloads are listed."""
    automatic = {"automatic": True}
    service = _service(
        tmp_path,
        _job("stack", 1),
        _job("test-run", 2, job_type="diagnostics", status="failed", message="boom"),
        _job("auto", 3, job_type="remote_sync", output_metrics=automatic),
        _job("auto-running", 4, job_type="remote_sync", status="started", output_metrics=automatic),
        _job("auto-failed", 5, job_type="remote_sync", status="failed", output_metrics=automatic),
        _job("asked", 6, job_type="remote_sync", target_id="M 57"),
        _job("suggestions", 7, job_type="planning", target_id="suggestions"),
    )

    answer = service.query()

    assert [job["id"] for job in answer.jobs] == ["asked", "auto-failed", "stack"]
    assert [job["label"] for job in answer.jobs] == ["Download", "Download", "Stacking"]
    # A caller that asks for one kind of job gets every job of it.
    assert _listed(service, job_type="diagnostics") == ["test-run"]


def test_hidden_jobs_do_not_use_up_the_list(tmp_path: Path) -> None:
    """``limit``, ``offset`` and ``truncated`` count the listed jobs."""
    downloads = [
        _job(f"auto-{n}", 10 + n, job_type="remote_sync", output_metrics={"automatic": True})
        for n in range(150)
    ]
    service = _service(tmp_path, _job("old", 1), _job("new", 2), *downloads)

    first = service.query(limit=1)

    assert ([job["id"] for job in first.jobs], first.truncated) == (["new"], True)
    second = service.query(limit=1, offset=1)
    assert ([job["id"] for job in second.jobs], second.truncated) == (["old"], False)


def test_a_failure_leaves_once_the_same_work_succeeded(tmp_path: Path) -> None:
    """A later success of the same work ends the failure; other work stays."""

    def steps(requested: list[str], run: list[str]) -> dict[str, Any]:
        """Give the recorded steps of an analysis.

        Returns
        -------
        metrics : `dict`
            The job's input metrics.
        """
        return {"steps": {"requested": requested, "run": run, "finished": True}}

    service = _service(
        tmp_path,
        _job("stack-failed", 1, status="failed", message="boom"),
        _job("stack-done", 2),
        _job(
            "spectra-failed",
            3,
            job_type="analysis",
            status="failed",
            input_metrics=steps(["spectroscopy"], []),
        ),
        _job("astrometry-done", 4, job_type="analysis", input_metrics=steps(["astrometry"], ["astrometry"])),
        _job("other-target", 5, target_id="M 57", status="failed"),
    )

    assert _listed(service) == ["other-target", "astrometry-done", "spectra-failed", "stack-done"]
    # The same holds for an earlier page, which the success is newer than.
    assert _listed(service, before=datetime(2026, 10, 1, 0, 2).isoformat()) == []


def test_a_failed_job_keeps_its_own_words_for_scripts(tmp_path: Path) -> None:
    """One job read whole has the plain message and the program's words."""
    service = _service(tmp_path, _job("failed", 1, status="failed", message="list index out of range"))

    job = service.query(job_id="failed", detail="full").job

    assert job["message"] == "The stack was not made."
    assert job["error_detail"] == "list index out of range"
    assert service.query(job_id="failed").job["error_detail"] is None
