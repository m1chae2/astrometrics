"""Tests that an astrometry run skips an unchanged stack, unless forced.

A stack counts as unchanged when its labels file is current and complete (see
`stack_identification.labels_are_current`); a stack of the target also needs
its own astrometry summary. The skip happens before any work, so nothing is
written.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from astrometricslib.models.quality.quality_summary import ASTROMETRY_PIPELINE_VERSION
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.astrometry.processing import stack_identification
from astrometricslib.pipelines.astrometry.test.test_runner_stack_naming import _summary
from astrometricslib.pipelines.pipeline_runs import run_astrometry
from astrometricslib.utilities.stack_labels import (
    LABELS_FILE_VERSION,
    LABELS_STAMP_KEY,
    labels_path_for,
    stack_stamp,
)


def _write_labels(stack: str, *, complete: bool = True) -> None:
    """Write a labels file for a stack, as a run would.

    Parameters
    ----------
    stack : `str`
        The stack.
    complete : `bool`, optional
        Whether the labels say the run was complete.
    """
    record = {
        "version": LABELS_FILE_VERSION,
        LABELS_STAMP_KEY: stack_stamp(stack),
        "stack_path": stack,
        "pipeline_version": ASTROMETRY_PIPELINE_VERSION,
        "identification_version": stack_identification.IDENTIFICATION_FILE_VERSION,
        "complete": complete,
        "job_id": None,
        "stars": [],
    }
    Path(labels_path_for(stack)).write_text(json.dumps(record))


def _target(tmp_path: Path, *, with_summary: bool = True) -> tuple[Target, str]:
    """Make a target with a main stack on disk.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder.
    with_summary : `bool`, optional
        Whether the target holds an astrometry summary.

    Returns
    -------
    target : `Target`
        The target.
    stack : `str`
        The main stack's path.
    """
    stack = tmp_path / "main_stacked.fits"
    stack.write_bytes(b"stack")
    target = Target(id="Test Target")
    target.stacking.stacked_image = str(stack)
    entry = StackConfigurationResult(
        configuration_key="Cam@400mm", filter="Luminance", stacked_image=str(stack)
    )
    if with_summary:
        target.quality.astrometry = _summary()
        entry.quality.astrometry = target.quality.astrometry
    target.stacks.append(entry)
    return target, str(stack)


def test_an_unchanged_main_stack_is_skipped(tmp_path: Path) -> None:
    """Current, complete labels and a summary give a reason to skip."""
    target, stack = _target(tmp_path)
    _write_labels(stack)

    assert tasks.astrometry_unchanged_reason(target) is not None
    assert tasks.astrometry_unchanged_reason(target, stack) is not None


def test_a_stack_also_needs_its_own_summary(tmp_path: Path) -> None:
    """With no astrometry summary on the stack the run goes on."""
    target, stack = _target(tmp_path, with_summary=False)
    _write_labels(stack)

    assert tasks.astrometry_unchanged_reason(target) is None


def test_an_incomplete_or_changed_stack_is_run(tmp_path: Path) -> None:
    """Offline SIMBAD, missing tiles or a restack mean the run goes on."""
    target, stack = _target(tmp_path)
    _write_labels(stack, complete=False)
    assert tasks.astrometry_unchanged_reason(target) is None

    _write_labels(stack)
    with open(stack, "ab") as handle:
        handle.write(b"restacked")
    assert tasks.astrometry_unchanged_reason(target) is None


def test_another_stack_needs_no_summary(tmp_path: Path) -> None:
    """A second stack is judged by its own labels only."""
    target, _ = _target(tmp_path, with_summary=False)
    other = tmp_path / "other_stacked.fits"
    other.write_bytes(b"other")
    _write_labels(str(other))

    assert tasks.astrometry_unchanged_reason(target, str(other)) is not None


def test_the_skip_runs_nothing_and_force_runs_the_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skip is recorded with a reason; turning it off runs the stage."""
    target, stack = _target(tmp_path)
    _write_labels(stack)
    ran: list[str] = []

    def fake_analyze(target: Target, **options: Any) -> dict[str, Any]:
        """Note the run.

        Returns
        -------
        result : `dict`
            An empty result.
        """
        ran.append(options["pipeline_type"])
        return {}

    monkeypatch.setattr(tasks, "analyze_target", fake_analyze)

    skipped = tasks.run_target_stages(
        target, ("astrometry",), {"astrometry": {"skip_if_unchanged": True}}, None
    )
    assert ran == []
    assert skipped.results["astrometry"]["status"] == "skipped"
    assert "astrometry" in skipped.stages_skipped

    forced = tasks.run_target_stages(
        target, ("astrometry",), {"astrometry": {"skip_if_unchanged": False}}, None
    )
    assert ran == ["astrometry"]
    assert "astrometry" in forced.stages_run


def test_run_astrometry_passes_force_through(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`force=True` turns the skip off; the default leaves it on."""
    from astrometricslib.pipelines import pipeline_runs

    target, _ = _target(tmp_path)
    seen: list[dict[str, Any]] = []

    def fake_run_stage(stage: str, target: Target, stage_options: dict[str, Any], **_: Any) -> None:
        """Note the options."""
        seen.append(stage_options[stage])

    monkeypatch.setattr(pipeline_runs, "_run_stage", fake_run_stage)

    run_astrometry(target, target.stacks[0], storage=None, config=None)
    run_astrometry(target, target.stacks[0], force=True, storage=None, config=None)

    assert [options["skip_if_unchanged"] for options in seen] == [True, False]
