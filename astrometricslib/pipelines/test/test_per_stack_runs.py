"""Purpose: Tests that each stack keeps its own analysis result.

Description: A target holds one entry per stack (``target.stacks``) and each
entry keeps the astrometry and spectroscopy summaries of the runs made on it
(``stack.quality``). These tests use two or three stacks on one target and
check that the staleness rules read the stack's own summaries and its own
stacking time, that a run on one stack never makes another stack look out of
date, that photometry reads the astrometry of the stack it names and keeps its
summary on that stack, and that a run with no stack named (``process
everything``) runs each stack in turn whose result is out of date. The stage
runners are replaced by a recorder, so no image is solved.
"""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib.models.processing_results import ProcessTargetResult
from astrometricslib.models.quality.quality_summary import (
    AstrometryPipelineQualityMetrics,
    AstrometryQualitySummary,
    SpectroscopyQualitySummary,
    StackQualitySummary,
)
from astrometricslib.models.target import StackConfigurationResult, Target, _detection_table
from astrometricslib.pipelines import tasks
from astrometricslib.pipelines.shared.stack_entries import (
    newest_stack_of,
    newest_stack_path,
    photometry_stack_of,
    stack_entry_for_path,
)
from astrometricslib.pipelines.test.test_astrometry_skip_unchanged import _write_labels

_STACKED = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
_GRATING = "Star Analyzer 200"


@pytest.fixture(autouse=True)
def the_stacks_have_detections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every stack one detected star.

    Photometry and spectroscopy read the detections of the stack they name.
    These tests write stand-in stacks, so the table is replaced.
    """
    monkeypatch.setattr(
        StackConfigurationResult,
        "detections",
        property(lambda _stack: _detection_table(["HD 1"], [1.0], [2.0], [3.0], [4.0])),
    )


@pytest.fixture(autouse=True)
def the_targets_have_saved_stars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Say every target already has stars in the star catalog.

    A current stack is skipped only when its target's stars are saved. These
    tests use no catalog, so the check is replaced.
    """
    monkeypatch.setattr(tasks, "_target_has_saved_stars", lambda target, catalog_access=None: True)


def _astrometry(created_at: datetime, solved: bool = True) -> AstrometryQualitySummary:
    """Build an astrometry summary with only the fields the rules read.

    Parameters
    ----------
    created_at : `datetime`
        When the summary was made.
    solved : `bool`, optional
        Whether the run solved the stack.

    Returns
    -------
    summary : `AstrometryQualitySummary`
        The summary.
    """
    return AstrometryQualitySummary.model_construct(
        created_at=created_at,
        upstream_entity_id=None,
        astrometry_metrics=AstrometryPipelineQualityMetrics.model_construct(plate_solve_succeeded=solved),
    )


def _spectroscopy(created_at: datetime) -> SpectroscopyQualitySummary:
    """Build a spectroscopy summary made from a stack.

    Parameters
    ----------
    created_at : `datetime`
        When the summary was made.

    Returns
    -------
    summary : `SpectroscopyQualitySummary`
        The summary.
    """
    return SpectroscopyQualitySummary.model_construct(
        created_at=created_at, upstream_quality_summary_reference="stacking"
    )


def _add_stack(
    target: Target,
    tmp_path: Path,
    name: str,
    *,
    filter_name: str = "Luminance",
    made_at: datetime | None = _STACKED,
    astrometry_at: datetime | None = None,
    spectroscopy_at: datetime | None = None,
) -> str:
    """Write a stack file and record its entry on the target.

    Parameters
    ----------
    target : `Target`
        The target.
    tmp_path : `Path`
        The test folder.
    name : `str`
        The file name, and the setup's key.
    filter_name : `str`, optional
        The filter the stack was shot through.
    made_at : `datetime`, optional
        The ``created_at`` of the stack's stacking summary.
    astrometry_at : `datetime`, optional
        When the stack's astrometry summary was made (none when `None`).
    spectroscopy_at : `datetime`, optional
        When the stack's spectroscopy summary was made (none when `None`).

    Returns
    -------
    path : `str`
        The stack file.
    """
    path = tmp_path / f"{name}.fits"
    path.write_bytes(b"stack")
    entry = StackConfigurationResult(configuration_key=name, filter=filter_name, stacked_image=str(path))
    if made_at is not None:
        entry.quality.stacking = StackQualitySummary.model_construct(created_at=made_at)
    if astrometry_at is not None:
        entry.quality.astrometry = _astrometry(astrometry_at)
    if spectroscopy_at is not None:
        entry.quality.spectroscopy = _spectroscopy(spectroscopy_at)
    target.stacks.append(entry)
    return str(path)


class _Recorder:
    """A stand-in for the stage dispatch that records every call.

    A stand-in astrometry run leaves a solved summary on the stack it ran on,
    as a real run does, so the staleness rules can be read afterwards.
    """

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        target: Target,
        frames: object,
        pipeline_type: str,
        filter_type: object,
        catalog_access: object,
        path: str | None,
        **kwargs: object,
    ) -> dict[str, Any]:
        """Record the call and leave a summary on the stack it ran on.

        Returns
        -------
        result : `dict`
            A finished marker.
        """
        self.calls.append({"pipeline_type": pipeline_type, "path": path, **kwargs})
        entry = stack_entry_for_path(target, path)
        if entry is not None and pipeline_type == "astrometry":
            entry.quality.astrometry = _astrometry(_STACKED + timedelta(hours=5))
        if entry is not None and pipeline_type == "spectroscopy":
            entry.quality.spectroscopy = _spectroscopy(_STACKED + timedelta(hours=5))
        return {"status": "finished", "pipeline_type": pipeline_type}

    def paths(self, pipeline_type: str) -> list[str | None]:
        """List the stacks a stage ran on, in order.

        Parameters
        ----------
        pipeline_type : `str`
            The stage's pipeline type.

        Returns
        -------
        paths : `list` [`str` or `None`]
            The ``path`` of each call of the stage.
        """
        return [call["path"] for call in self.calls if call["pipeline_type"] == pipeline_type]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Replace the stage dispatch with a recorder.

    Returns
    -------
    recording : `_Recorder`
        The recorder.
    """
    recording = _Recorder()
    monkeypatch.setattr(tasks, "_run_analysis_pipeline_match", recording)
    return recording


def _run(target: Target, stages: tuple[str, ...], **options: dict[str, Any]) -> ProcessTargetResult:
    """Run stages through `tasks.run_target_stages`.

    Returns
    -------
    result : `ProcessTargetResult`
        The run's result.
    """
    return tasks.run_target_stages(target, stages, options, MagicMock())


# -- Staleness reads the stack's own summaries --------------------------------


def test_each_stack_is_judged_by_its_own_astrometry_summary(tmp_path: Path) -> None:
    """Verify one stack with a current result and one with none differ."""
    target = Target(id="TwoStacks")
    solved = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    unsolved = _add_stack(target, tmp_path, "B")

    assert tasks.stage_staleness_reason(target, "astrometry", solved) is None
    assert tasks.stage_staleness_reason(target, "astrometry", unsolved) == "its result is missing"


def test_a_stack_with_no_summary_of_its_own_is_missing_its_result(tmp_path: Path) -> None:
    """Verify only the stack's own summary counts."""
    target = Target(id="OldSummary")
    path = _add_stack(target, tmp_path, "A")

    assert not hasattr(target, "quality")
    assert tasks.stage_staleness_reason(target, "astrometry", path) == "its result is missing"


def test_the_stacking_time_decides_not_the_file_time(tmp_path: Path) -> None:
    """Verify a stack with a stacking summary is compared by that time.

    The file is made to look a day newer than the astrometry summary. The
    stacking summary says the stack was made before the summary, so the
    result is current.
    """
    target = Target(id="StackingTime")
    path = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    future = (_STACKED + timedelta(days=1)).timestamp()
    os.utime(path, (future, future))

    assert tasks.stage_staleness_reason(target, "astrometry", path) is None


def test_a_stack_without_a_stacking_summary_falls_back_to_its_file_time(tmp_path: Path) -> None:
    """Verify the file time is used only when there is no stacking summary."""
    target = Target(id="NoStackingSummary")
    path = _add_stack(target, tmp_path, "A", made_at=None, astrometry_at=_STACKED)
    future = (_STACKED + timedelta(days=1)).timestamp()
    os.utime(path, (future, future))

    assert tasks.stage_staleness_reason(target, "astrometry", path) == "its result is older than the stack"


def test_a_restack_of_one_stack_leaves_the_other_current(tmp_path: Path) -> None:
    """Verify a newer stacking summary on one stack stales only that stack."""
    target = Target(id="Restack")
    first = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    second = _add_stack(target, tmp_path, "B", astrometry_at=_STACKED + timedelta(hours=1))
    stack_entry_for_path(target, second).quality.stacking = StackQualitySummary.model_construct(
        created_at=_STACKED + timedelta(hours=3)
    )

    assert tasks.stage_staleness_reason(target, "astrometry", first) is None
    assert tasks.stage_staleness_reason(target, "astrometry", second) == "its result is older than the stack"


def test_each_spectral_stack_is_judged_by_its_own_spectroscopy_summary(tmp_path: Path) -> None:
    """Verify spectroscopy staleness reads the spectral stack's own summary."""
    target = Target(id="TwoSpectra")
    done = _add_stack(
        target, tmp_path, "S1", filter_name=_GRATING, spectroscopy_at=_STACKED + timedelta(hours=1)
    )
    todo = _add_stack(target, tmp_path, "S2", filter_name=_GRATING)

    assert tasks.stage_staleness_reason(target, "spectroscopy", done) is None
    assert tasks.stage_staleness_reason(target, "spectroscopy", todo) == "its result is missing"


def test_a_run_on_one_stack_leaves_the_other_current(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify running astrometry on B changes nothing about A."""
    target = Target(id="RunOneStack")
    current = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    stale = _add_stack(target, tmp_path, "B")

    _run(target, ("astrometry",), astrometry={"path": stale})

    assert recorder.paths("astrometry") == [stale]
    assert tasks.stage_staleness_reason(target, "astrometry", current) is None
    assert tasks.stage_staleness_reason(target, "astrometry", stale) is None


def test_the_newest_stack_is_the_one_made_last(tmp_path: Path) -> None:
    """Verify the newest stack comes from the stacking summaries' times."""
    target = Target(id="Newest")
    _add_stack(target, tmp_path, "A", made_at=_STACKED + timedelta(hours=2))
    newest = _add_stack(target, tmp_path, "B", made_at=_STACKED + timedelta(hours=3))
    _add_stack(target, tmp_path, "C", made_at=_STACKED + timedelta(hours=1))
    _add_stack(target, tmp_path, "S", filter_name=_GRATING, made_at=_STACKED + timedelta(hours=9))

    assert newest_stack_path(target, spectral=False) == newest
    assert newest_stack_of(target, spectral=True).configuration_key == "S"
    assert tasks.imaging_stack_path(target) == newest


# -- A run names its stack; the batch runs each out-of-date stack -------------


def test_the_batch_runs_each_out_of_date_image_stack_in_turn(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify the batch names each stale image stack, not the current one."""
    target = Target(id="Batch")
    stale_one = _add_stack(target, tmp_path, "A")
    current = _add_stack(target, tmp_path, "B", astrometry_at=_STACKED + timedelta(hours=1))
    _write_labels(current)
    stale_two = _add_stack(target, tmp_path, "C")
    _add_stack(target, tmp_path, "S", filter_name=_GRATING)

    result = _run(target, ("astrometry",))

    assert recorder.paths("astrometry") == [stale_one, stale_two]
    assert result.stages_run == ["astrometry"]
    assert result.stages_skipped == {}


def test_the_batch_skips_a_stage_whose_stacks_are_all_current(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify nothing runs, and the skip says why, with every stack current."""
    target = Target(id="AllCurrent")
    for name in ("A", "B"):
        _write_labels(_add_stack(target, tmp_path, name, astrometry_at=_STACKED + timedelta(hours=1)))

    result = _run(target, ("astrometry",), astrometry={"skip_if_unchanged": True})

    assert recorder.calls == []
    assert result.results["astrometry"]["status"] == "skipped"
    assert "astrometry" in result.stages_skipped


def test_a_forced_batch_runs_every_image_stack(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify turning ``skip_if_unchanged`` off runs the current stacks too."""
    target = Target(id="Forced")
    first = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    second = _add_stack(target, tmp_path, "B", astrometry_at=_STACKED + timedelta(hours=1))

    _run(target, ("astrometry",), astrometry={"skip_if_unchanged": False})

    assert recorder.paths("astrometry") == [first, second]


def test_the_batch_runs_spectroscopy_on_the_spectral_stacks_only(
    tmp_path: Path, recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify spectroscopy names the stale spectral stacks, no image stack."""
    target = Target(id="BatchSpectra")
    _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    _add_stack(target, tmp_path, "S1", filter_name=_GRATING, spectroscopy_at=_STACKED + timedelta(hours=1))
    stale = _add_stack(target, tmp_path, "S2", filter_name=_GRATING)
    # Spectroscopy reads a plate solution; the stand-in finds one.
    monkeypatch.setattr(tasks, "missing_astrometry_reason", lambda *_a, **_k: None)

    _run(target, ("spectroscopy",))

    assert recorder.paths("spectroscopy") == [stale]


def test_the_batch_runs_astrometry_then_photometry_on_the_newest_image_stack(
    tmp_path: Path, recorder: _Recorder
) -> None:
    """Verify photometry runs once, on the newest stack, after astrometry."""
    target = Target(id="BatchPhotometry")
    _add_stack(target, tmp_path, "A", made_at=_STACKED)
    newest = _add_stack(target, tmp_path, "B", made_at=_STACKED + timedelta(hours=1))

    result = _run(target, ("astrometry", "photometry"))

    assert [call["pipeline_type"] for call in recorder.calls] == ["astrometry", "astrometry", "photometry"]
    assert recorder.paths("photometry") == [None]
    assert recorder.calls[-1]["analyzed_stack"] == newest
    assert result.stages_skipped == {}


def test_the_batch_judges_photometry_by_the_newest_stack_own_summary(
    tmp_path: Path, recorder: _Recorder
) -> None:
    """Verify photometry is skipped when the newest stack's summary is current.

    A summary newer than the stack and its astrometry is current; one older
    than the stack's astrometry is out of date, and a summary on an older
    stack does not count for the newest one.
    """
    from astrometricslib.models.quality.quality_summary import PhotometryQualitySummary

    def photometry(created_at: datetime) -> PhotometryQualitySummary:
        """Build a photometry summary made at ``created_at``.

        Returns
        -------
        summary : `PhotometryQualitySummary`
            The summary.
        """
        return PhotometryQualitySummary.model_construct(created_at=created_at)

    target = Target(id="PhotometryCurrent")
    older = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    _add_stack(
        target,
        tmp_path,
        "B",
        made_at=_STACKED + timedelta(hours=1),
        astrometry_at=_STACKED + timedelta(hours=2),
    )
    stack_entry_for_path(target, older).quality.photometry = photometry(_STACKED + timedelta(hours=9))
    assert _run(target, ("photometry",)).stages_skipped == {}

    newest = target.stacks[1]
    newest.quality.photometry = photometry(_STACKED + timedelta(hours=3))
    skipped = _run(target, ("photometry",))
    assert skipped.stages_skipped == {"photometry": "the photometry result covers the newest image stack"}

    newest.quality.photometry = photometry(_STACKED + timedelta(hours=1, minutes=30))
    assert _run(target, ("photometry",)).stages_skipped == {}


# -- Photometry reads the astrometry of the stack it names --------------------


def test_photometry_reads_the_astrometry_of_the_stack_it_names(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify a stack with no astrometry is skipped and a solved one runs."""
    target = Target(id="PhotometryStacks")
    solved = _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    unsolved = _add_stack(target, tmp_path, "B")

    skipped = _run(target, ("photometry",), astrometry={"path": unsolved})
    ran = _run(target, ("photometry",), astrometry={"path": solved})

    assert skipped.stages_skipped["photometry"].startswith(
        "needs astrometry on the current stack: its result is missing"
    )
    assert ran.stages_skipped == {}
    assert [call["analyzed_stack"] for call in recorder.calls] == [solved]


def test_a_photometry_stack_that_could_not_be_solved_is_skipped(tmp_path: Path, recorder: _Recorder) -> None:
    """Verify the stack's own result must say the stack was solved."""
    target = Target(id="Unsolved")
    path = _add_stack(target, tmp_path, "A")
    stack_entry_for_path(target, path).quality.astrometry = _astrometry(
        _STACKED + timedelta(hours=1), solved=False
    )

    result = _run(target, ("photometry",), astrometry={"path": path})

    assert recorder.calls == []
    assert "could not be plate solved" in result.stages_skipped["photometry"]


# -- The stack a photometry summary is kept on --------------------------------


def test_photometry_keeps_its_summary_on_exactly_the_stack_named(tmp_path: Path) -> None:
    """Verify the stack found is the one named, else the newest image stack."""
    target = Target(id="Used")
    first = _add_stack(target, tmp_path, "A")
    second = _add_stack(target, tmp_path, "B", made_at=_STACKED + timedelta(hours=1))

    assert photometry_stack_of(target, first).stacked_image == first
    assert photometry_stack_of(target, second).stacked_image == second
    # With no stack named, the newest one.
    assert photometry_stack_of(target).stacked_image == second
    assert photometry_stack_of(target, str(tmp_path / "elsewhere.fits")) is None
    assert photometry_stack_of(Target(id="Empty")) is None


def test_a_public_photometry_run_hands_its_stack_to_the_stage(
    tmp_path: Path, recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the stack given to ``photometry.run`` reaches the stage.

    The photometry stage keeps its summary on that stack.
    """
    from contextlib import nullcontext

    from astrometricslib.api.processing import ProcessingPipelines
    from astrometricslib.foundation.config import AppConfiguration
    from astrometricslib.pipelines import pipeline_runs

    monkeypatch.setattr(pipeline_runs, "acquire_resource_slot", lambda *_a, **_k: nullcontext())
    target = Target(id="UsedByRun")
    _add_stack(target, tmp_path, "A", astrometry_at=_STACKED + timedelta(hours=1))
    second = _add_stack(target, tmp_path, "B", astrometry_at=_STACKED + timedelta(hours=1))

    ProcessingPipelines(AppConfiguration(), MagicMock()).photometry.run(target, stack=second)

    assert recorder.calls[-1]["analyzed_stack"] == second
