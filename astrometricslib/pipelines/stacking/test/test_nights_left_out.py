"""Purpose: A night with no frame in the stack is named in its warnings.

Description: A check can leave out every frame of one night, and the stack is
then made of the other nights. These tests look that the job of the stack gets
a warning that names the night and the cause, whether the frames were left out
by a check or lost while stacking, and that no warning is stored when every
night has a frame in the stack.
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.foundation.config import get_configuration
from astrometricslib.models.quality.quality_summary import ExcludedFrame
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.quality.background_measurement import BACKGROUND_LEVEL_METHOD
from astrometricslib.pipelines.shared.quality.pipeline_measurements import PipelineRunContext
from astrometricslib.pipelines.stacking import frame_screening, stage
from astrometricslib.pipelines.stacking.frame_measurement_run import FrameQualityRecording
from astrometricslib.pipelines.stacking.post_processing.record_quality import nights_left_out_measurement
from astrometricslib.pipelines.stacking.stack_run_context import StackRun

MEASURED_AT = datetime(2026, 1, 30, 12, 0, tzinfo=UTC)
NOTICE = "stacking.notice_exposure_group_left_out"


def night_frames(day: int, count: int, gain: int = 0) -> list[FrameRecord]:
    """Build the frames of one night of January 2026.

    Parameters
    ----------
    day : `int`
        The day of the month on whose evening the night began.
    count : `int`
        How many frames.
    gain : `int`, optional
        The camera gain.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        Frames five minutes apart from 22:00 local time.
    """
    return [
        make_frame(
            path=f"/n{day}_{index}.fits",
            started_at=datetime(2026, 1, day, 22, 5 * index).astimezone(),
            exposure_s=300.0,
            gain=gain,
            sky_level_adu=2000.0 + index,
            _sky_level_method=BACKGROUND_LEVEL_METHOD,
        )
        for index in range(count)
    ]


def context() -> PipelineRunContext:
    """Give the shared facts of a stacking run.

    Returns
    -------
    context : `PipelineRunContext`
        The facts.
    """
    return PipelineRunContext("T 1", "stacking", "1.0.0", "job-1", "job-1", MEASURED_AT)


def test_a_night_with_no_frame_in_the_stack_is_named_with_its_causes() -> None:
    """Frames with different numbers in their reasons count as one cause."""
    stacked, missing = night_frames(14, 4), night_frames(29, 3)
    excluded = [
        ExcludedFrame(path=missing[0].path, reason="moved to _excluded: clouded (Few stars: 449)"),
        ExcludedFrame(path=missing[1].path, reason="moved to _excluded: clouded (Few stars: 134)"),
    ]

    row = nights_left_out_measurement(context(), "s.fits", [*stacked, *missing], stacked, excluded)

    assert row is not None
    assert (row.metric, row.value) == (NOTICE, 3.0)
    assert row.reason == (
        "no frame of the night of 2026-01-29 is in this stack (3 frame(s) chosen): "
        "lost while stacking (1), moved to _excluded: clouded (2)"
    )


def test_no_warning_when_every_night_has_a_frame_in_the_stack() -> None:
    """A night that lost only some of its frames is not missing."""
    first, second = night_frames(14, 4), night_frames(29, 3)
    offered = [*first, *second]

    assert nights_left_out_measurement(context(), "s.fits", offered, [*first, second[0]], []) is None


def test_a_night_left_out_by_a_check_becomes_a_warning_of_the_stack_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage keeps the frames it was offered and stores the warning."""
    configuration = get_configuration()
    monkeypatch.setattr(configuration, "get_set_aside_bad_frames_enabled", lambda: False)
    monkeypatch.setattr(configuration, "get_background_homogeneity_check_enabled", lambda: True)
    monkeypatch.setattr(frame_screening, "_measure_frame_backgrounds", lambda _frames, _dry_run: None)
    offered = [*night_frames(14, 6), *night_frames(29, 3, gain=100)]
    run = StackRun(
        target=Target(id="T 1", frames=offered),
        target_frames=list(offered),
        job_id="job-1",
        measured_at=MEASURED_AT,
        quality_recording=FrameQualityRecording(
            configuration=SimpleNamespace(get_library_path=lambda: tmp_path), calibration_library=object()
        ),
    )

    stage._screen_frames(run)
    stage._record_nights_left_out(run, str(tmp_path / "T_1_Stacked.fits"))

    rows = QualityStore(str(tmp_path / "astrometrics.db")).query(metric=NOTICE)
    assert [(row.job_id, row.value, row.check_outcome.value) for row in rows] == [("job-1", 3.0, "failed")]
    assert "night of 2026-01-29" in rows[0].reason
    assert "minority gain setting (3)" in rows[0].reason
