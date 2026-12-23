"""Tests for what every pipeline ``run`` returns and saves.

The processing steps are faked: each fake changes one number on a stack of
the target, standing for the work of the pipeline. The tests check that each
of the six runs returns a result with its job, that the change is in the
library without any ``targets.update``, that a skipped run says why and saves
nothing new, and that stacking gives the entry it made.
"""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.io import fits

from astrometricslib import Astrometrics, FrameRecord, Target
from astrometricslib._internal.testing import add_target
from astrometricslib.foundation.storage import process_locks
from astrometricslib.models.quality.quality_summary import (
    ExcludedFrame,
    ExposureGroupSummary,
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.target import FrameCapture, Stack
from astrometricslib.pipelines import pipeline_runs, tasks
from astrometricslib.pipelines.stacking import stage as stacking_stage
from astrometricslib.pipelines.stacking.post_processing import preview_remake

_WORKED = "faked-job"
"""The job id a faked step leaves on the stack it worked on."""


@pytest.fixture(autouse=True)
def no_job_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every run a job slot at once."""
    for module in (process_locks, pipeline_runs):
        monkeypatch.setattr(module, "acquire_resource_slot", lambda *_args, **_kwargs: nullcontext())


@pytest.fixture
def faked_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the analysis stages with one that changes the first stack."""

    def stage(target: Target, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        """Stand in for one stage.

        Returns
        -------
        report : `dict`
            A completed report.
        """
        target.stacks[0].job_id = _WORKED
        return {"status": "completed"}

    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", stage)
    monkeypatch.setattr(tasks, "missing_astrometry_reason", lambda *_args, **_kwargs: None)


def _saved_target(tmp_path: Path, name: str, filter_name: str = "Luminance") -> tuple[Astrometrics, Target]:
    """Put a target with two stacks and one frame in the library.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        Where the stack files go.
    name : `str`
        The target's name.
    filter_name : `str`, optional
        The filter of the two stacks.

    Returns
    -------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The saved target.
    """
    astrometrics = Astrometrics()
    target = add_target(astrometrics, Target(id=name))
    for key in ("first", "second"):
        path = tmp_path / f"{name}_{key}.fits"
        fits.PrimaryHDU().writeto(path)
        target.stacks.append(Stack(configuration_id=key, filter=filter_name, stacked_image=str(path)))
    target.frames = [
        FrameRecord(path=str(tmp_path / f"{name}.fits"), capture=FrameCapture(filter=filter_name))
    ]
    astrometrics.targets.update(target)
    return astrometrics, target


def _stored_jobs(name: str) -> dict[str, str | None]:
    """Read the job of each of a target's stacks from a new library object.

    Parameters
    ----------
    name : `str`
        The target.

    Returns
    -------
    jobs : `dict`
        The job of each configuration's stack.
    """
    stored = Astrometrics().targets.get(name)
    return {entry.configuration_id: entry.job_id for entry in stored.stacks}


@pytest.mark.parametrize("pipeline", ["astrometry", "photometry", "spectroscopy", "asteroids"])
def test_an_analysis_run_returns_its_job_and_saves(tmp_path: Path, faked_stages: None, pipeline: str) -> None:
    """The result names the job and the stack; the change is in the library."""
    filter_name = "Star Analyzer 200" if pipeline == "spectroscopy" else "Luminance"
    astrometrics, target = _saved_target(tmp_path, f"Run Result {pipeline}", filter_name)

    result = getattr(astrometrics.processing, pipeline).run(target.stacks[0])

    assert result.outcome == "ran"
    assert result.reason == ""
    assert result.stack is target.stacks[0]
    assert (result.job.job_type, result.job.target_id, result.job.status) == (
        "analysis",
        target.id,
        "completed",
    )
    assert astrometrics.jobs.get(result.job.id) is not None
    assert _stored_jobs(target.id)["first"] == _WORKED


def test_stacking_gives_the_entry_it_made_among_several(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restacking the first of two setups gives that entry, saved."""
    astrometrics, target = _saved_target(tmp_path, "Run Result stacking")

    def restack_first(subject: Target, **_options: Any) -> str:
        """Stand in for the stacking stage.

        Returns
        -------
        stacked_path : `str`
            The first setup's stack.
        """
        subject.stacks[0].job_id = _WORKED
        return subject.stacks[0].stacked_image

    monkeypatch.setattr(stacking_stage, "stack_frames", restack_first)

    result = astrometrics.processing.stacking.run(target)

    assert result.outcome == "ran"
    assert result.stack is target.stacks[0]
    assert (result.job.job_type, result.job.status) == ("stacking", "completed")
    assert _stored_jobs(target.id) == {"first": _WORKED, "second": None}


def test_a_stacking_job_keeps_the_frames_it_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job says which frames are missing from the stack, and why."""
    astrometrics, target = _saved_target(tmp_path, "Run Result frames")

    def restack_first(subject: Target, **_options: Any) -> str:
        """Stand in for the stacking stage, which leaves its record.

        Returns
        -------
        stacked_path : `str`
            The first setup's stack.
        """
        subject.stacks[0]._runs.stacking = StackQualitySummary(
            target_id=subject.id,
            stacking_metrics=StackingPipelineQualityMetrics(
                is_spectral=False,
                frames_submitted=3,
                frames_stacked=2,
                excluded_frames=[ExcludedFrame(path="/f/c.fits", reason="trailed")],
                exposure_groups=[
                    ExposureGroupSummary(
                        exposure_s=30.0, frames_submitted=2, frames_stacked=2, dark_applied=True
                    )
                ],
            ),
        )
        return subject.stacks[0].stacked_image

    monkeypatch.setattr(stacking_stage, "stack_frames", restack_first)

    result = astrometrics.processing.stacking.run(target)

    kept = result.job.output_metrics
    assert (kept["frames_submitted"], kept["frames_stacked"]) == (3, 2)
    assert kept["frames_left_out"] == [{"path": "/f/c.fits", "reason": "trailed"}]
    assert [group["exposure_s"] for group in kept["exposure_groups"]] == [30.0]
    assert (result.stack.frames_stacked, result.stack.exposure_s) == (2, 60.0)


def test_an_enhancement_run_returns_its_job_and_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picture run gives the stack and saves the target."""
    astrometrics, target = _saved_target(tmp_path, "Run Result enhancement")

    def remake(subject: Target, *_args: Any, **_kwargs: Any) -> SimpleNamespace:
        """Stand in for making the picture.

        Returns
        -------
        made : `SimpleNamespace`
            What was made, with a note on the color picture.
        """
        subject.stacks[1].job_id = _WORKED
        return SimpleNamespace(color_preview_note="No color picture.")

    monkeypatch.setattr(preview_remake, "remake_stack_preview", remake)

    result = astrometrics.processing.enhancement.run(target.stacks[1], force=True)

    assert result.outcome == "ran"
    assert result.stack is target.stacks[1]
    assert result.notes == ["No color picture."]
    assert (result.job.job_type, result.job.status) == ("preview", "completed")
    assert _stored_jobs(target.id)["second"] == _WORKED


def test_a_skipped_run_says_why_and_saves_nothing_new(tmp_path: Path) -> None:
    """Photometry without a solution is skipped; the library is unchanged."""
    astrometrics, target = _saved_target(tmp_path, "Run Result skipped")
    before = Astrometrics().targets.get(target.id).model_dump(mode="json")

    result = astrometrics.processing.photometry.run(target.stacks[0])

    assert result.outcome == "skipped"
    assert result.reason.startswith("needs ")
    assert result.job.status == "completed"
    assert Astrometrics().targets.get(target.id).model_dump(mode="json") == before
