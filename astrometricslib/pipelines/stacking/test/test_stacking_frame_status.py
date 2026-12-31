"""Purpose: Tests of the rule that gives each frame of a target its status.

Description: `build_frame_statuses` says, for each frame of a target, whether
it is included, not stacked yet or set aside, and lists the frames in
`_excluded` folders (which the target's own frame list does not hold). It also
gives each frame's stored star elongation. The time a frame must be older than,
the newest stack file's, comes from `latest_stack_time`.
"""

import os
from datetime import datetime
from pathlib import Path

import pytest

from astrometricslib.models.target import FrameCapture, FrameExclusion, FrameRecord, Stack
from astrometricslib.pipelines.stacking.frame_status import build_frame_statuses, latest_stack_time


def _session(elongations: list[float], start: float = 100.0) -> list[FrameRecord]:
    """Make one session of light frames a minute apart.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        One frame per elongation, at ``/f<i>.fits``.
    """
    return [
        FrameRecord(
            path=f"/f{index}.fits",
            capture=FrameCapture(started_at=start + 60.0 * index, camera="ASI533MM", exposure_s=120),
        )
        for index in range(len(elongations))
    ]


def _set_aside(file_name: str, kind: str | None = "clouded") -> FrameRecord:
    """Make a set-aside record as the library lists it.

    Returns
    -------
    record : `FrameRecord`
        A record of one frame in an `_excluded` folder.
    """
    return FrameRecord(
        path=f"/frames/lights/M 1/_excluded/{file_name}",
        capture=FrameCapture(
            started_at=datetime(2026, 10, 3, 8, 15, 30).astimezone(),
            exposure_s=120.0,
            camera="ASI533MM",
            filter="Luminance",
        ),
        exclusion=FrameExclusion(
            kind=kind,
            reason="203 stars against a typical 3348",
            original_path=f"/frames/lights/M 1/{file_name}",
        ),
    )


def test_frames_before_the_stack_are_included_and_later_ones_are_not_stacked() -> None:
    """A frame taken after the latest stack file is "not stacked yet"."""
    frames = [
        FrameRecord(path="/a.fits", capture=FrameCapture(started_at=100.0)),
        FrameRecord(path="/b.fits", capture=FrameCapture(started_at=300.0)),
    ]

    report = build_frame_statuses(frames, [], stacked_at=200.0)

    assert [(status.name, status.state) for status in report.frames] == [
        ("a.fits", "included"),
        ("b.fits", "not_stacked"),
    ]
    assert report.stacked_at == pytest.approx(200.0)


def test_with_no_stack_every_frame_is_not_stacked_yet() -> None:
    """A target that has no stack has nothing included."""
    report = build_frame_statuses(
        [FrameRecord(path="/a.fits", capture=FrameCapture(started_at=1.0))], [], stacked_at=None
    )

    assert report.frames[0].state == "not_stacked"


def test_a_frame_with_no_time_counts_as_taken_before_the_stack() -> None:
    """Without a recorded time the frame is not called new."""
    report = build_frame_statuses([FrameRecord(path="/a.fits")], [], stacked_at=200.0)

    assert report.frames[0].state == "included"


def test_a_stacked_frame_with_stretched_stars_is_included_with_its_elongation() -> None:
    """The set-aside check kept it, so it is included, with no reason."""
    frames = _session([1.10] * 9 + [1.60])
    elongations = {frame.path: 1.10 for frame in frames}
    elongations[frames[-1].path] = 1.60

    report = build_frame_statuses(frames, [], 10_000.0, elongations)

    assert {(status.state, status.reason) for status in report.frames} == {("included", "")}
    assert report.frames[-1].elongation == pytest.approx(1.60)


def test_every_frame_with_a_stored_elongation_gives_it() -> None:
    """The measured value is given whatever the frame's state."""
    frames = _session([1.1] * 4)
    elongations = {frame.path: 1.25 for frame in frames[1:]}

    report = build_frame_statuses(frames, [], frames[2].capture._started_unix, elongations)

    assert [(status.state, status.elongation) for status in report.frames] == [
        ("included", None),
        ("included", 1.25),
        ("included", 1.25),
        ("not_stacked", 1.25),
    ]


def test_set_aside_frames_are_listed_with_their_reason_kind_and_date() -> None:
    """A frame in `_excluded` keeps the stacker's words and its date."""
    report = build_frame_statuses([], [_set_aside("M1_2026-10-03T08-15-30_120s.fits")], stacked_at=None)

    [status] = report.frames
    assert status.state == "set_aside"
    assert status.kind == "clouded"
    assert status.reason == "203 stars against a typical 3348"
    assert status.date == "2026-10-03 08:15:30"
    assert (status.camera, status.filter) == ("ASI533MM", "L")
    assert status.exposure_s == pytest.approx(120.0)
    assert status.restorable is True


def test_every_frame_says_when_and_how_it_was_taken() -> None:
    """The timeline can only draw a stacked frame that has a date."""
    start = datetime(2026, 10, 3, 8, 15, 30).astimezone().timestamp()
    stacked, later = build_frame_statuses(
        _session([1.0, 1.0], start=start), [], stacked_at=start + 1.0
    ).frames
    assert (stacked.state, stacked.date) == ("included", "2026-10-03 08:15:30")
    assert (later.state, later.date) == ("not_stacked", "2026-10-03 08:16:30")
    assert stacked.camera == "ASI533MM"
    assert stacked.exposure_s == pytest.approx(120.0)


def test_the_newest_stack_file_gives_the_stack_time(tmp_path: Path) -> None:
    """The newest of the imaging, spectral and configuration stacks counts."""
    from astrometricslib.models.target import Target

    older, newer = tmp_path / "a_Stacked.fits", tmp_path / "b_Stacked.fits"
    for path, stamp in ((older, 1000.0), (newer, 2000.0)):
        path.write_bytes(b"x")
        os.utime(path, (stamp, stamp))
    target = Target(id="M 1")
    target.stacks.append(Stack(configuration_id="main", stacked_image=str(older)))
    target.stacks.append(
        Stack(configuration_id="spectral", filter="Star Analyzer 200", stacked_image=str(newer))
    )

    assert latest_stack_time(target, None) == pytest.approx(2000.0)
    assert latest_stack_time(Target(id="M 2"), None) is None


def test_an_old_record_finds_its_stack_in_the_stacks_folder(tmp_path: Path) -> None:
    """A record naming the old lights folder finds the moved file by name."""
    from astrometricslib.models.target import Target

    moved = tmp_path / "stacks" / "lights" / "M 1" / "M_1_Stacked.fits"
    moved.parent.mkdir(parents=True)
    moved.write_bytes(b"x")
    os.utime(moved, (1500.0, 1500.0))
    target = Target(id="M 1")
    target.stacks.append(
        Stack(configuration_id="main", stacked_image=str(tmp_path / "lights" / "M 1" / "M_1_Stacked.fits"))
    )

    assert latest_stack_time(target, str(tmp_path / "stacks")) == pytest.approx(1500.0)
    assert latest_stack_time(target, None) is None
