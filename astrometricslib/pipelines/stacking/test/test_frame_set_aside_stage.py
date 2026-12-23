"""Tests that the stacking stage runs the set-aside step and uses its result.

The set-aside step itself is tested in `test_frame_set_aside.py`. These
tests check the wiring: the stage hands the step the frames, stacks only the
frames it keeps, and records the moved ones as excluded.
"""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import ProcessingError, StorageError
from astrometricslib.models.quality.gate_result import GateStatus, failed_gate
from astrometricslib.models.quality.quality_summary import StackingPipelineQualityMetrics, StackQualitySummary
from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.stacking import stage as stacking_tasks
from astrometricslib.pipelines.stacking.frame_measurement_run import FrameQualityRecording
from astrometricslib.pipelines.stacking.pre_processing.assess_input_quality import (
    SET_ASIDE_EXCLUSION_REASON_PREFIX,
)
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    SetAsideDecision,
    SetAsideReport,
)
from astrometricslib.pipelines.stacking.stack_run_context import StackRun

SIRIL_DRIVER = "astrometricslib._internal.drivers.siril.stacking.ImageProcessing"
SUMMARY_BUILDER = "astrometricslib.pipelines.stacking.stage._build_stack_quality_summary"
SET_ASIDE_STEP = "astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.set_aside_bad_frames"


def make_target(frame_count: int = 10) -> Target:
    """Build a target with luminance frames that exist only as records.

    Returns
    -------
    target : `Target`
        A target holding `frame_count` frames.
    """
    return Target(
        id="M 52",
        frames=[
            FrameRecord(
                path=f"/fake/l_{index}.fits",
                capture=FrameCapture(
                    filter=FilterType.L,
                    camera="ZWO ASI 533MM Pro",
                    exposure_s=120.0,
                    started_at=float(index) * 120.0,
                ),
            )
            for index in range(frame_count)
        ],
    )


def run_stage(
    target: Target,
    measured_at: datetime | None = None,
    quality_recording: FrameQualityRecording | None = None,
) -> tuple[MagicMock, MagicMock]:
    """Run `stack_frames` with the stacker and the summary builder stubbed.

    Returns
    -------
    driver : `MagicMock`
        The stand-in stacking driver.
    summary_builder : `MagicMock`
        The stand-in summary builder, whose call shows the excluded frames.
    """
    dummy_summary = StackQualitySummary(
        pipeline_name="stacking",
        pipeline_version="1.0.0",
        target_id=target.id,
        stacking_metrics=StackingPipelineQualityMetrics(
            is_spectral=False, frames_submitted=10, frames_stacked=9
        ),
    )
    with patch(SIRIL_DRIVER) as driver_class, patch(SUMMARY_BUILDER) as summary_builder:
        driver = MagicMock()
        driver.last_run_diagnostics = {"corrupt_frames_skipped": []}
        driver.process_target.return_value = "/library/lights/M_52/M_52_L_Stacked.fits"
        driver_class.return_value = driver
        summary_builder.return_value = dummy_summary
        stacking_tasks.stack_frames(target, measured_at=measured_at, quality_recording=quality_recording)
    return driver, summary_builder


def test_stage_stacks_only_the_frames_the_set_aside_step_keeps() -> None:
    """A moved frame is left out of the stack and listed as excluded."""
    target = make_target()
    moved_path = target.frames[9].path
    report = SetAsideReport(
        moved=[
            SetAsideDecision(
                moved_path, "clouded", "203 stars against a typical 3348", 203, 3348.0, 0.88, 5000.0
            )
        ]
    )

    def fake_set_aside(
        target_argument: Target, frames: list[FrameRecord]
    ) -> tuple[list[FrameRecord], SetAsideReport]:
        return [frame for frame in frames if frame.path != moved_path], report

    with patch(SET_ASIDE_STEP, side_effect=fake_set_aside) as set_aside_step:
        driver, summary_builder = run_stage(target)

    set_aside_step.assert_called_once()
    stacked_frames = driver.process_target.call_args.args[0].image_files
    stacked_paths = [frame.path for frame in stacked_frames]
    assert moved_path not in stacked_paths
    assert len(stacked_frames) == 9
    excluded = summary_builder.call_args.kwargs["excluded_frames"]
    assert [frame.path for frame in excluded] == [moved_path]
    assert excluded[0].reason.startswith(SET_ASIDE_EXCLUSION_REASON_PREFIX)


def test_stage_says_why_nothing_is_stacked_when_every_frame_is_set_aside() -> None:
    """If every frame fails a check, the job stops with a plain reason."""
    target = make_target()
    report = SetAsideReport(batches_judged=1, warnings=["10 of 10 frames set aside: 10 trailed"])

    with patch(SET_ASIDE_STEP, side_effect=lambda target_argument, frames: ([], report)):
        with pytest.raises(ProcessingError) as raised:
            run_stage(target)

    assert "Nothing was stacked" in str(raised.value)
    assert "10 of 10 frames set aside: 10 trailed" in str(raised.value)


def test_stage_skips_the_set_aside_step_when_the_setting_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the setting off, the stage never calls the step."""
    from astrometricslib.foundation.config import get_configuration

    configuration = get_configuration()
    monkeypatch.setattr(configuration, "get_set_aside_bad_frames_enabled", lambda: False)

    with patch(SET_ASIDE_STEP) as set_aside_step:
        run_stage(make_target())

    set_aside_step.assert_not_called()


def test_stage_hands_the_set_aside_gate_to_the_summary_builder() -> None:
    """A clean, judged session reaches the summary as a passed gate."""
    report = SetAsideReport(batches_judged=1)
    with patch(SET_ASIDE_STEP, side_effect=lambda target, frames: (list(frames), report)):
        _driver, summary_builder = run_stage(make_target())

    gates = {gate.name: gate for gate in summary_builder.call_args.kwargs["gate_results"]}
    assert gates["frame_set_aside"].status is GateStatus.PASSED


def test_stage_records_a_switched_off_set_aside_as_not_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the setting off, the summary says the step did not run."""
    from astrometricslib.foundation.config import get_configuration

    monkeypatch.setattr(get_configuration(), "get_set_aside_bad_frames_enabled", lambda: False)

    _driver, summary_builder = run_stage(make_target())

    gates = {gate.name: gate for gate in summary_builder.call_args.kwargs["gate_results"]}
    assert gates["frame_set_aside"].status is GateStatus.NOT_CHECKED


def test_a_failed_set_aside_gate_reaches_the_summary() -> None:
    """The real builder keeps a failed gate and its reason."""
    summary = stacking_tasks._build_stack_quality_summary(
        target=make_target(),
        is_spectral=False,
        frames_submitted=10,
        target_frames=make_target().frames,
        excluded_frames=[],
        diagnostics={},
        background_split=None,
        stacked_path=None,
        gate_results=[failed_gate("frame_set_aside", "5 of 12 frames set aside: 5 trailed")],
    )

    assert summary.gate("frame_set_aside").status is GateStatus.FAILED
    assert summary.gate("frame_set_aside").detail == "5 of 12 frames set aside: 5 trailed"


MEASURED_AT = datetime(2026, 10, 22, 6, 0, tzinfo=UTC)
HOOK = "astrometricslib.pipelines.stacking.frame_measurement_run.record_stage_frame_quality"


@pytest.fixture
def recording(config_in_tmp_path: AppConfiguration) -> FrameQualityRecording:
    """Give the stage a recording context with its database in `tmp_path`.

    Returns
    -------
    recording : `FrameQualityRecording`
        A context with the test's own configuration, so nothing is written
        outside the test's folder.
    """
    return FrameQualityRecording(configuration=config_in_tmp_path, calibration_library=MagicMock())


def test_stage_hands_every_set_aside_measurement_to_the_quality_hook(
    recording: FrameQualityRecording,
) -> None:
    """Kept frames' set-aside numbers reach the hook, not only moved ones."""
    target = make_target()
    measurements = [
        {"path": frame.path, "roundness": 0.95, "sky_median_adu": 1000.0} for frame in target.frames
    ]
    report = SetAsideReport(batches_judged=1, measurements=measurements)

    with (
        patch(SET_ASIDE_STEP, side_effect=lambda target, frames: (list(frames), report)),
        patch(HOOK) as hook,
    ):
        run_stage(target, MEASURED_AT, recording)

    hook.assert_called_once()
    assert hook.call_args.args[2] == measurements
    assert len(hook.call_args.args[1]) == 10


@pytest.mark.parametrize(
    "error",
    [StorageError("database is locked"), RuntimeError("photutils broke"), MemoryError("out of memory")],
)
def test_a_failing_quality_hook_never_stops_the_stack(
    error: Exception, recording: FrameQualityRecording
) -> None:
    """Any error in the hook is logged and the stack still runs."""
    report = SetAsideReport(batches_judged=1)
    with (
        patch(SET_ASIDE_STEP, side_effect=lambda target, frames: (list(frames), report)),
        patch(HOOK, side_effect=error),
    ):
        driver, _summary_builder = run_stage(make_target(), MEASURED_AT, recording)

    driver.process_target.assert_called_once()


def test_without_a_measurement_time_the_stage_stores_no_frame_quality() -> None:
    """No measurement time from the caller means no rows are stored."""
    report = SetAsideReport(batches_judged=1)
    with (
        patch(SET_ASIDE_STEP, side_effect=lambda target, frames: (list(frames), report)),
        patch(HOOK) as hook,
    ):
        run_stage(make_target())

    hook.assert_not_called()


def test_without_a_recording_context_the_stage_stores_no_frame_quality() -> None:
    """Without the caller's recording context the stage stores nothing."""
    report = SetAsideReport(batches_judged=1)
    with (
        patch(SET_ASIDE_STEP, side_effect=lambda target, frames: (list(frames), report)),
        patch(HOOK) as hook,
    ):
        run_stage(make_target(), MEASURED_AT)

    hook.assert_not_called()


def test_a_restack_counts_the_frames_earlier_runs_set_aside(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the frames of the stack's own setup and filter count."""

    def frame(name: str, camera: str = "Cam", filter_name: str = "Luminance") -> FrameRecord:
        """Build one frame.

        Returns
        -------
        frame : `FrameRecord`
            The frame.
        """
        capture = FrameCapture(camera=camera, focal_length_mm=405.0, filter=filter_name)
        return FrameRecord(path=f"/f/{name}.fits", capture=capture)

    set_aside = [frame("a"), frame("b"), frame("c", camera="Other"), frame("d", filter_name="Red")]
    listing = "astrometricslib.pipelines.stacking.frame_status.list_set_aside_frames_with_reasons"
    monkeypatch.setattr(listing, lambda target, config: set_aside)
    run = StackRun(target=Target(id="M 1"), target_frames=[frame("kept")])

    # No frame was moved by this run, and two were moved before it.
    assert stacking_tasks._count_set_aside_frames(run) == 2


def test_set_aside_frames_that_cannot_be_listed_give_no_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stack then shows the number its own run moved."""

    def fail(target: Target, config: object) -> list[FrameRecord]:
        """Fail as an unreachable folder does.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("not mounted")

    listing = "astrometricslib.pipelines.stacking.frame_status.list_set_aside_frames_with_reasons"
    monkeypatch.setattr(listing, fail)

    assert stacking_tasks._count_set_aside_frames(StackRun(target=Target(id="M 1"))) is None
