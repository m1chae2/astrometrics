"""Purpose: Test that photometry skips frames the stack already set aside.

Description: On 2026-09-24 most M 27 frames were clouded, so no star was in
every frame and the night had no comparison stars. Stacking's frame quality
is the source of truth for which frames are bad: its set-aside check moved
the bad frames into an `_excluded` folder. Photometry measures the frames
that remain and does not measure any raw frame to judge it again. These tests
use stand-in frame records, so no FITS data is read. They check that:

* a frame already in an `_excluded` folder is skipped, with its reason, and
  every other frame is kept;
* each skipped frame and its reason is in the job's warnings;
* no frame is measured to judge it (the set-aside measuring is never called);
* the session is built from the kept frames only, and a night where every
  frame is set aside is left out, with a warning.
"""

import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from astropy.table import Table

from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.photometry import runner
from astrometricslib.pipelines.photometry.pre_processing import skip_set_aside_frames as skip_module
from astrometricslib.pipelines.photometry.pre_processing.skip_set_aside_frames import (
    ALREADY_SET_ASIDE_REASON,
    skip_set_aside_frames,
)
from astrometricslib.pipelines.pipeline_base import PipelineRequest
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside

NIGHT_START = datetime(2026, 9, 24, 3, 0, tzinfo=UTC).timestamp()
FRAME_COUNT = 12


def make_frames(count: int = FRAME_COUNT) -> list[FrameRecord]:
    """Build frames of one night, two minutes apart.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        Frames named ``frame_000.fits`` and so on.
    """
    return [
        FrameRecord(
            path=f"/lights/M 99/frame_{index:03d}.fits",
            capture=FrameCapture(started_at=NIGHT_START + 120.0 * index),
        )
        for index in range(count)
    ]


@pytest.fixture(autouse=True)
def no_frame_is_measured_to_judge_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any test that measures a raw frame to judge it.

    The stack's stored judgement is the only one photometry uses.
    """

    def measuring_is_not_allowed(*_arguments: object, **_keywords: object) -> None:
        """Fail, because no frame may be measured to judge it.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("photometry must not measure frames to set them aside")

    monkeypatch.setattr(frame_set_aside, "make_set_aside_measurer", measuring_is_not_allowed)
    monkeypatch.setattr(frame_set_aside, "find_frames_to_set_aside", measuring_is_not_allowed)


@pytest.fixture
def no_frames_set_aside(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the library hold no `_excluded` frames."""
    monkeypatch.setattr(frame_set_aside, "list_set_aside_frames", lambda *_arguments: [])


@pytest.fixture
def a_current_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the run a stack whose astrometry result is current."""
    monkeypatch.setattr(runner, "newest_stack_path", lambda *_arguments, **_keywords: "/stack.fits")
    detections = Table({"star_id": ["Gaia DR3 1"]})
    monkeypatch.setattr(
        runner, "stack_entry_for_path", lambda *_arguments: SimpleNamespace(detections=detections)
    )
    monkeypatch.setattr(runner, "read_stack_orientation", lambda *_arguments: object())
    monkeypatch.setattr(
        runner, "read_header", lambda *_arguments, **_keywords: {"NAXIS1": 100, "NAXIS2": 100}
    )
    monkeypatch.setattr(
        runner,
        "predict_gaia_depth_from_header",
        lambda *_arguments, **_keywords: SimpleNamespace(query_depth=18.0),
    )


def set_aside(monkeypatch: pytest.MonkeyPatch, frames: list[FrameRecord], indexes: set[int]) -> None:
    """Make the `_excluded` manifest list some frames, with no file in place.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the manifest reader.
    frames : `list` [`FrameRecord`]
        The frames of the night.
    indexes : `set` [`int`]
        Which of them the stack already set aside.
    """
    monkeypatch.setattr(
        frame_set_aside,
        "list_set_aside_frames",
        lambda *_arguments: [SimpleNamespace(original_path=frames[index].path) for index in indexes],
    )


def test_frames_in_an_excluded_folder_are_skipped_and_the_rest_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stack's set-aside frames are skipped; no other frame is judged."""
    frames = make_frames()
    set_aside(monkeypatch, frames, {2, 3, 4})

    kept, skipped = skip_set_aside_frames("M 99", frames, "/frames")

    assert [frame.path for frame in kept] == [
        frame.path for index, frame in enumerate(frames) if index not in (2, 3, 4)
    ]
    assert [(frame.path, reason) for frame, reason in skipped] == [
        (frames[index].path, ALREADY_SET_ASIDE_REASON) for index in (2, 3, 4)
    ]


def test_a_restored_frame_with_a_file_in_place_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A frame the manifest lists, with its file back in place, is measured."""
    real_file = tmp_path / "frame.fits"
    real_file.write_bytes(b"")
    frames = [FrameRecord(path=str(real_file), capture=FrameCapture(started_at=NIGHT_START))]
    monkeypatch.setattr(
        frame_set_aside,
        "list_set_aside_frames",
        lambda *_arguments: [SimpleNamespace(original_path=str(real_file))],
    )

    kept, skipped = skip_set_aside_frames("M 99", frames, "/frames")

    assert kept == frames
    assert skipped == []


def test_each_skipped_frame_and_its_reason_is_logged_for_the_job(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One warning per night names every skipped frame with its reason."""
    frames = make_frames()
    set_aside(monkeypatch, frames, {2, 3})

    with caplog.at_level(logging.WARNING, logger=skip_module.logger.name):
        skip_set_aside_frames("M 99", frames, "/frames")

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 1
    assert "skipped 2 frame(s) of the night 2026-09-24" in messages[0]
    assert "frame_002.fits (already set aside" in messages[0]
    assert "frame_003.fits (already set aside" in messages[0]
    assert "frame_004.fits" not in messages[0]


def test_process_input_builds_the_session_from_the_kept_frames_only(
    monkeypatch: pytest.MonkeyPatch, a_current_stack: None
) -> None:
    """The session, image paths and warnings follow the kept frames."""
    frames = make_frames()
    set_aside(monkeypatch, frames, {2, 3, 4})
    request = PipelineRequest(target=Target(id="M 99", frames=frames), catalog_access=None, options={})

    result = runner.PhotometryPipelineAdapter().process_input(request)

    assert result.has_work
    kept_paths = [frame.path for index, frame in enumerate(frames) if index not in (2, 3, 4)]
    assert result.payload["image_paths"] == kept_paths
    assert [
        path for session in result.payload["photometry_sessions"] for path in session.frame_paths
    ] == kept_paths
    assert len(result.payload["set_aside_skipped_frames"]) == 3
    (warning,) = result.payload["input_logged_warnings"]
    assert "frame_002.fits" in warning.message


def test_a_night_where_every_frame_is_set_aside_is_left_out_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, a_current_stack: None
) -> None:
    """Nothing is measured, and the reason and the warning say why."""
    frames = make_frames()
    set_aside(monkeypatch, frames, set(range(FRAME_COUNT)))
    request = PipelineRequest(target=Target(id="M 99", frames=frames), catalog_access=None, options={})

    result = runner.PhotometryPipelineAdapter().process_input(request)

    assert not result.has_work
    assert "set aside by the stack's cloud and target alignment check" in result.payload["no_work_reason"]
    assert len(result.payload["set_aside_skipped_frames"]) == FRAME_COUNT
    assert len(result.payload["input_logged_warnings"]) == 1


def test_a_stack_with_no_detections_leaves_nothing_to_measure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the stack's detections the run has no star list."""
    monkeypatch.setattr(runner, "newest_stack_path", lambda *_arguments, **_keywords: "/stack.fits")
    monkeypatch.setattr(runner, "stack_entry_for_path", lambda *_arguments: SimpleNamespace(detections=None))
    request = PipelineRequest(target=Target(id="M 99", frames=make_frames()), catalog_access=None, options={})

    result = runner.PhotometryPipelineAdapter().process_input(request)

    assert not result.has_work
    assert result.payload["no_work_reason"].startswith("needs astrometry on the current stack")
