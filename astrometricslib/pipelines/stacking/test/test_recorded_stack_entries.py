"""Tests for the stack entries the stacking stage records in `target.stacks`.

A target imaged through more than one camera or optic produces a stack per
configuration. Each is recorded in `target.stacks` with its own key. No stack
is marked as the main one, so the order in which passes run changes nothing.
A stack whose frames name no single setup is still recorded, with an empty
setup key, so the target does not lose it.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from astrometricslib.foundation.enums import FilterType
from astrometricslib.models.quality.quality_summary import (
    StackingPipelineQualityMetrics,
    StackQualitySummary,
)
from astrometricslib.models.target import FrameRecord, _detection_table
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.stacking import stage as stacking_tasks
from astrometricslib.pipelines.stacking.stage import _record_configuration_stack

PRIMARY_CAMERA = "ZWO ASI533MM Pro"
PRIMARY_FOCAL_MM = 405.0


def _frame(camera: str = PRIMARY_CAMERA, focal_length_mm: float | None = PRIMARY_FOCAL_MM) -> FrameRecord:
    """Build a frame with a camera, an optic and a configuration.

    Returns
    -------
    frame : `FrameRecord`
        The frame.
    """
    return make_frame(
        camera=camera, focal_length_mm=focal_length_mm, configuration_id=f"{camera}@{focal_length_mm}"
    )


class _Target:
    """A target stand-in holding per-configuration stacks."""

    def __init__(self) -> None:
        self.id = "RecordTestTarget"
        self.stacks = []


def _stack_for(target: _Target, configuration_id: str) -> object:
    """Find the recorded stack entry of a setup.

    Parameters
    ----------
    target : `_Target`
        The stand-in target.
    configuration_id : `str`
        The setup's id.

    Returns
    -------
    stack : `object`
        The entry with that ``configuration_id``.
    """
    return next(stack for stack in target.stacks if stack.configuration_id == configuration_id)


def _summary(target_id: str) -> StackQualitySummary:
    """Make the smallest stacking summary.

    Returns
    -------
    summary : `StackQualitySummary`
        The summary.
    """
    return StackQualitySummary(
        target_id=target_id,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=2, frames_stacked=2
        ),
    )


def test_each_configuration_gets_its_own_entry_in_any_order() -> None:
    """Two optics give two entries, and neither displaces the other."""
    target = _Target()

    _record_configuration_stack(target, [_frame(focal_length_mm=300.0)], "/secondary.fits")
    _record_configuration_stack(target, [_frame()], "/primary.fits")

    assert sorted(stack.stacked_image for stack in target.stacks) == ["/primary.fits", "/secondary.fits"]
    assert _record_configuration_stack(target, [_frame()], "/primary.fits") is None
    assert len(target.stacks) == 2


def test_a_non_primary_camera_is_another_configuration() -> None:
    """Same optic on another camera is a different configuration."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits")

    _record_configuration_stack(target, [_frame(camera="Nikon DSLR DSC D5300")], "/other_camera.fits")

    assert len(target.stacks) == 2


def test_a_restack_replaces_the_entry_of_its_setup() -> None:
    """A new stack of the same setup and filter takes the old entry's place."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/first.fits")

    _record_configuration_stack(target, [_frame()], "/second.fits")

    assert [stack.stacked_image for stack in target.stacks] == ["/second.fits"]


def test_a_blended_stack_is_recorded_with_no_setup_key() -> None:
    """A mixed-optic stack is not named after one of its optics."""
    target = _Target()
    frames = [_frame(focal_length_mm=405.0), _frame(focal_length_mm=300.0)]

    _record_configuration_stack(target, frames, "/blended.fits")

    (stack,) = target.stacks
    assert stack.stacked_image == "/blended.fits"
    assert stack.configuration_id is None


def test_frames_without_a_focal_length_still_record_the_stack() -> None:
    """An unlabelled optic cannot be keyed, but the stack still exists."""
    target = _Target()

    _record_configuration_stack(target, [_frame(focal_length_mm=None)], "/unknown.fits")

    assert [stack.stacked_image for stack in target.stacks] == ["/unknown.fits"]


def test_a_target_keeps_one_stack_with_no_setup_for_each_filter() -> None:
    """A second stack of mixed setups takes the first one's place."""
    target = _Target()
    frames = [_frame(focal_length_mm=405.0), _frame(focal_length_mm=300.0)]
    _record_configuration_stack(target, frames, "/first.fits", job_id="job-1")

    _record_configuration_stack(target, frames, "/second.fits", job_id="job-2")

    assert [(stack.stacked_image, stack.job_id) for stack in target.stacks] == [("/second.fits", "job-2")]


def test_a_stack_written_over_another_setups_file_replaces_its_entry() -> None:
    """Two entries never name one file, even when the setup changed."""
    target = _Target()
    _record_configuration_stack(target, [_frame(focal_length_mm=None)], "/stack.fits", job_id="job-1")
    target.stacks[0]._detection_reader = object

    _record_configuration_stack(target, [_frame()], "/stack.fits", job_id="job-2")

    (stack,) = target.stacks
    assert (stack.configuration_id, stack.job_id) == (_frame().configuration_id, "job-2")
    # The library makes a new row for the new setup, so the old reader goes.
    assert stack._detection_reader is None


def test_an_entry_has_no_preferred_flag() -> None:
    """No stack is marked as the main one."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits")

    assert not hasattr(target.stacks[0], "is_preferred")


def test_module_exposes_the_recorder() -> None:
    """Guards against the helper being renamed out from under these tests."""
    assert hasattr(stacking_tasks, "_record_configuration_stack")


@pytest.mark.parametrize("spectral", [False, True])
def test_a_spectral_stack_is_recorded_like_the_others(spectral: bool) -> None:
    """A spectral stack gets an entry too."""
    target = _Target()

    _record_configuration_stack(target, [_frame()], "/stack.fits", spectral=spectral)

    assert [stack.stacked_image for stack in target.stacks] == ["/stack.fits"]


def test_an_unchanged_restack_keeps_the_stacks_detections() -> None:
    """A stack kept as it was still reads the stars detected on it.

    Astrometry skips a stack that has not changed, and photometry and
    spectroscopy read the stack's detections, so the new entry must read
    them as the earlier one did.
    """
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits")
    detections = _detection_table(["HD 1", "HD 2"], [1.0, 5.0], [2.0, 6.0], [3.0, 7.0], [4.0, 8.0])
    target.stacks[0]._detection_reader = lambda: detections

    _record_configuration_stack(target, [_frame()], "/primary.fits")

    (stack,) = target.stacks
    assert list(stack.detections["star_id"]) == ["HD 1", "HD 2"]


def test_a_new_stack_records_its_job_and_a_restack_replaces_it() -> None:
    """The entry names the job that made the file it points at."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits", job_id="job-1")
    assert target.stacks[0].job_id == "job-1"

    _record_configuration_stack(target, [_frame()], "/primary.fits", job_id="job-2")
    assert [stack.job_id for stack in target.stacks] == ["job-2"]

    # A new image made outside any job does not take the old image's job.
    _record_configuration_stack(target, [_frame()], "/primary.fits", job_id="")
    assert [stack.job_id for stack in target.stacks] == [None]


def test_an_unchanged_stack_keeps_its_job() -> None:
    """A stack kept as it was was made by the job that made it before."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits", job_id="job-1")

    stacking_tasks._record_unchanged_stack(target, [_frame()], "/primary.fits", False)

    assert [stack.job_id for stack in target.stacks] == ["job-1"]


def test_two_setups_keep_their_own_jobs() -> None:
    """Stacking one setup leaves the other setup's job alone."""
    target = _Target()
    _record_configuration_stack(target, [_frame()], "/primary.fits", job_id="job-1")
    _record_configuration_stack(target, [_frame(focal_length_mm=300.0)], "/secondary.fits", job_id="job-2")

    assert {stack.stacked_image: stack.job_id for stack in target.stacks} == {
        "/primary.fits": "job-1",
        "/secondary.fits": "job-2",
    }


def test_the_stage_stamps_the_job_it_runs_as(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run given no job id takes the id of the job it is running inside."""
    target = _Target()
    monkeypatch.setattr(stacking_tasks, "current_job_id", lambda: "enclosing-job")
    run = SimpleNamespace(
        target=target, target_frames=[_frame()], has_spectral=False, job_id=None, diagnostics={}
    )

    stacking_tasks._point_target_at_stack(run, "/primary.fits", _summary(target.id))

    assert [stack.job_id for stack in target.stacks] == ["enclosing-job"]


def test_the_stage_stamps_when_the_stacked_frames_were_taken() -> None:
    """The time is the weighted middle of the frames that were used."""
    target = _Target()
    frames = [_frame(), _frame(), _frame()]
    facts = [("a", 0.0, 10.0), ("b", 100.0, 30.0), ("c", 5000.0, 10.0)]
    for frame, (path, start, exposure) in zip(frames, facts, strict=True):
        frame.path = path
        frame.capture.started_at = datetime.fromtimestamp(start, UTC)
        frame.capture.exposure_s = exposure
    run = SimpleNamespace(
        target=target,
        target_frames=frames,
        has_spectral=False,
        job_id="job-1",
        # The third frame could not be read, so it is not in the stack.
        diagnostics={"corrupt_frames_skipped": ["c"]},
    )

    stacking_tasks._point_target_at_stack(run, "/primary.fits", _summary(target.id))
    # (5 s x 10 + 115 s x 30) / 40
    assert target.stacks[0]._mid_exposure_timestamp == pytest.approx(87.5)

    stacking_tasks._record_unchanged_stack(target, frames, "/primary.fits", False)
    assert target.stacks[0]._mid_exposure_timestamp == pytest.approx(87.5)


def test_a_kept_stack_learns_an_unknown_setup_and_filter() -> None:
    """The entry keeps its job, results and time and gets the new names."""
    target = _Target()
    _record_configuration_stack(target, [_frame(focal_length_mm=None)], "/stack.fits", job_id="job-1")
    entry = target.stacks[0]
    entry.filter = None
    entry.quality.stacking = _summary(target.id)
    entry._mid_exposure_timestamp = 87.5
    frame = _frame()
    frame.capture.filter = FilterType.L

    stacking_tasks._record_unchanged_stack(target, [frame], "/stack.fits", False)

    assert target.stacks == [entry]
    assert (entry.configuration_id, entry.filter) == (frame.configuration_id, FilterType.L)
    assert (entry.job_id, entry._mid_exposure_timestamp) == ("job-1", 87.5)
    assert entry.quality.stacking is not None

    # What the entry knows is not changed by frames that say something else.
    stacking_tasks._record_unchanged_stack(target, [_frame(focal_length_mm=300.0)], "/stack.fits", False)
    assert (entry.configuration_id, entry.filter) == (frame.configuration_id, FilterType.L)


def test_a_kept_stack_does_not_take_another_stacks_setup() -> None:
    """A target never gets two entries with one setup and filter."""
    target = _Target()
    _record_configuration_stack(target, [_frame(focal_length_mm=None)], "/kept.fits", job_id="job-1")
    _record_configuration_stack(target, [_frame()], "/other.fits", job_id="job-2")

    stacking_tasks._record_unchanged_stack(target, [_frame()], "/kept.fits", False)

    assert [(stack.stacked_image, stack.configuration_id, stack.job_id) for stack in target.stacks] == [
        ("/kept.fits", None, "job-1"),
        ("/other.fits", _frame().configuration_id, "job-2"),
    ]
