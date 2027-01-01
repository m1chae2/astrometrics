"""Purpose: Test that darks a night did not finish move on to the next one.

Description: Darks belong to the camera's settings, not to a night. A stored
plan in a temporary folder, a stand-in library whose dark frames the test adds,
and a clock the test moves. ``planner.suggest``, the background refresh, is
what moves them; reading a schedule writes nothing.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from wayfindinglib import ExposureRequest, ObservationSchedule
from wayfindinglib.api.test.test_planner_observations import Night, night, row
from wayfindinglib.observation.planning import suggestion_refresh
from wayfindinglib.observation.planning.schedule_records import move_unfinished_darks
from wayfindinglib.shared.remaining_time import TelescopeNight
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, make_frame

__all__ = ["night"]

FIRST, SECOND, THIRD, FOURTH = "2026-10-24", "2026-10-25", "2026-10-26", "2026-10-27"
"""Four nights in a row."""


def evening(number: int, hours: float = 0.0) -> datetime:
    """Give a moment of one of the nights, counted from the first as 0.

    Returns
    -------
    moment : `datetime`
        `NIGHT_START` that many days later, plus the hours.
    """
    return NIGHT_START + timedelta(days=number, hours=hours)


class Darks:
    """The dark frames of the calibration library, which a test adds to."""

    def __init__(self, night: Night) -> None:
        """Start with none."""
        self.frames: list = []
        night.library.calibration = SimpleNamespace(
            frames=SimpleNamespace(query=lambda kind, **_of: [] if kind == "flat" else list(self.frames))
        )

    def take(self, count: int, moment: datetime, exposure_s: float = 600.0) -> None:
        """Let so many darks of a moment be in the library."""
        self.frames += [make_frame(0, exposure_s=exposure_s, taken=moment) for _ in range(count)]


@pytest.fixture
def darks(night: Night) -> Darks:
    """Give the planner a calibration library, on the first evening.

    Returns
    -------
    darks : `Darks`
        Its dark frames.
    """
    night.now = evening(0)
    return Darks(night)


def dark(count: int = 20, exposure_s: float = 600.0) -> ExposureRequest:
    """Build a row of dark frames.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(frame_type="DARK", exposure_s=exposure_s, count=count)


def plan(night: Night, date: str, *rows: ExposureRequest, **members: list) -> ObservationSchedule:
    """Make a night's schedule with darks of its own.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.
    """
    schedule = night.planner.schedules.create(date, members.get("observations", []))
    return night.planner.schedules.update(schedule, calibration=list(rows))


def refresh_on(night: Night, number: int) -> None:
    """Run the move as the background refresh does, on an evening."""
    night.now = evening(number)
    move_unfinished_darks(night.planner._context)


def counts(night: Night, date: str) -> list[tuple[float, int, int]]:
    """Read a night's own darks.

    Returns
    -------
    rows : `list` [`tuple`]
        The exposure, the count and the frames taken of each.
    """
    schedule = night.planner.schedules.get(date)
    return [
        (item.exposure_s, item.count, taken)
        for item, taken in zip(schedule.calibration, schedule.calibration_taken, strict=True)
    ]


def status(night: Night, date: str) -> tuple[str, str]:
    """Read a night's status, after the kept reads are old.

    Returns
    -------
    status, reason : `str`, `str`
        As the schedule says.
    """
    night.now += timedelta(hours=1)
    schedule = night.planner.schedules.query(night=date)[0]
    return schedule.status, schedule.reason


def test_what_is_missing_moves_and_the_old_night_keeps_the_rest(night: Night, darks: Darks) -> None:
    """12 of 20 taken: 8 move."""
    plan(night, FIRST, dark())
    darks.take(12, evening(0, 3))

    refresh_on(night, 1)

    assert counts(night, FIRST) == [(600.0, 12, 12)]
    assert counts(night, SECOND) == [(600.0, 8, 0)]
    assert status(night, FIRST) == ("complete", "Dark frames not taken moved on to a later night.")
    assert status(night, SECOND)[0] == "planned"


def test_a_row_with_nothing_taken_leaves_the_old_night(night: Night, darks: Darks) -> None:
    """All 20 move, and the old night does not read incomplete."""
    plan(night, FIRST, dark(), dark(3, 5.0))
    darks.take(3, evening(0, 3), exposure_s=5.0)

    refresh_on(night, 1)

    assert counts(night, FIRST) == [(5.0, 3, 3)]
    assert counts(night, SECOND) == [(600.0, 20, 0)]
    assert status(night, FIRST)[0] == "complete"


def test_a_night_of_nothing_but_moved_darks_is_complete(night: Night, darks: Darks) -> None:
    """It holds no row any more."""
    plan(night, FIRST, dark())

    refresh_on(night, 1)

    assert counts(night, FIRST) == []
    assert status(night, FIRST) == ("complete", "Its dark frames moved on to a later night.")


def test_darks_all_taken_stay_where_they_are(night: Night, darks: Darks) -> None:
    """Also when a frame is set aside later: the night was dealt with."""
    plan(night, FIRST, dark())
    darks.take(20, evening(0, 3))

    refresh_on(night, 1)
    assert night.planner.schedules.get(SECOND).id == ""
    del darks.frames[:5]
    refresh_on(night, 2)

    assert counts(night, FIRST) == [(600.0, 20, 20)]
    assert night.planner.schedules.get(THIRD).id == ""
    assert status(night, FIRST) == ("complete", "Every dark frame was taken.")


@pytest.mark.parametrize(("asked", "kept"), [(20, 20), (5, 8)], ids=["more are asked", "more are missing"])
def test_moved_darks_merge_with_the_new_nights_row(night: Night, darks: Darks, asked: int, kept: int) -> None:
    """The larger count, never the sum; other settings stay apart."""
    plan(night, FIRST, dark())
    plan(night, SECOND, dark(asked), dark(2, 5.0))
    darks.take(12, evening(0, 3))

    refresh_on(night, 1)

    assert counts(night, SECOND) == [(600.0, kept, 0), (5.0, 2, 0)]


def test_darks_removed_on_the_new_night_stay_removed(night: Night, darks: Darks) -> None:
    """The old night was dealt with once."""
    plan(night, FIRST, dark())
    refresh_on(night, 1)
    schedule = night.planner.schedules.get(SECOND)

    night.planner.schedules.update(schedule, calibration=[])
    refresh_on(night, 1)
    refresh_on(night, 2)

    assert counts(night, SECOND) == []
    assert night.planner.schedules.get(THIRD).id == ""


def test_a_changed_count_keeps_counting_from_the_first_night(night: Night, darks: Darks) -> None:
    """A row edited after the move still knows what the old night kept."""
    plan(night, FIRST, dark())
    darks.take(12, evening(0, 3))
    refresh_on(night, 1)
    schedule = night.planner.schedules.get(SECOND)

    night.planner.schedules.update(schedule, calibration=[dark(10)])
    darks.take(4, evening(1, 2))

    assert counts(night, SECOND) == [(600.0, 10, 4)]


def test_darks_move_over_several_nights_without_the_app(night: Night, darks: Darks) -> None:
    """Straight to tonight, and on again with what is still missing."""
    plan(night, FIRST, dark())
    darks.take(12, evening(0, 3))

    refresh_on(night, 2)
    assert night.planner.schedules.get(SECOND).id == ""
    assert counts(night, THIRD) == [(600.0, 8, 0)]

    darks.take(3, evening(2, 3))
    assert counts(night, THIRD) == [(600.0, 8, 3)]
    refresh_on(night, 3)

    assert counts(night, THIRD) == [(600.0, 3, 3)]
    assert counts(night, FOURTH) == [(600.0, 5, 0)]
    darks.take(5, evening(3, 1))
    assert counts(night, FOURTH) == [(600.0, 5, 5)]


def test_darks_downloaded_late_count_for_tonight(night: Night, darks: Darks) -> None:
    """Taken on the first night, they were not in the library at the move."""
    plan(night, FIRST, dark())
    refresh_on(night, 1)
    assert counts(night, SECOND) == [(600.0, 20, 0)]

    darks.take(20, evening(0, 3))

    assert counts(night, SECOND) == [(600.0, 20, 20)]


def test_darks_of_the_morning_after_count_for_the_old_night(night: Night, darks: Darks) -> None:
    """The observing night changes at noon."""
    plan(night, FIRST, dark())
    darks.take(20, evening(0, 12))

    refresh_on(night, 1)

    assert counts(night, FIRST) == [(600.0, 20, 20)]
    assert night.planner.schedules.get(SECOND).id == ""


@pytest.mark.parametrize("busy", ["darks wait", "the telescope works", "not looked at yet"])
def test_nothing_moves_while_a_session_may_be_on(night: Night, darks: Darks, busy: str) -> None:
    """It moves once the session ends, with what it took for the old night."""
    plan(night, FIRST, dark())
    context = night.planner._context
    if busy == "darks wait":
        context.holds_darks = lambda: True
    elif busy == "the telescope works":
        context.telescope_night = lambda: TelescopeNight(FIRST, {"M 57": (5, 1)}, "M 57")
    else:
        context.session_seen = lambda: False
    refresh_on(night, 1)
    assert counts(night, FIRST) == [(600.0, 20, 0)]
    assert night.planner.schedules.get(SECOND).id == ""

    # The waiting session takes them the next afternoon.
    darks.take(15, evening(0, 22))
    context.holds_darks, context.telescope_night = (lambda: False), (lambda: None)
    context.session_seen = lambda: True
    refresh_on(night, 1)

    assert counts(night, FIRST) == [(600.0, 15, 15)]
    assert counts(night, SECOND) == [(600.0, 5, 0)]


def test_reading_moves_nothing_and_a_second_run_changes_nothing(night: Night, darks: Darks) -> None:
    """Only the refresh writes, and each night once."""
    plan(night, FIRST, dark())
    night.now = evening(1)

    night.planner.schedules.get(FIRST)
    night.planner.schedules.query()
    assert night.planner.schedules.get(SECOND).id == ""
    assert [item.count for item in night.planner.schedules.get(FIRST).calibration] == [20]

    refresh_on(night, 1)
    revisions = [night.planner.schedules.get(date).revision for date in (FIRST, SECOND)]
    refresh_on(night, 1)

    assert [night.planner.schedules.get(date).revision for date in (FIRST, SECOND)] == revisions
    assert counts(night, SECOND) == [(600.0, 20, 0)]


def test_nothing_moves_when_the_darks_cannot_be_listed(night: Night, darks: Darks) -> None:
    """None read is not none taken."""
    plan(night, FIRST, dark())

    def fail(kind: str) -> list:
        """Fail as an unreadable library does.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("disk unreadable")

    night.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=fail))

    refresh_on(night, 1)

    assert [item.count for item in night.planner.schedules.get(FIRST).calibration] == [20]
    assert night.planner.schedules.get(SECOND).id == ""


def test_the_dark_rows_of_an_observation_stay_with_it(night: Night, darks: Darks) -> None:
    """Only the night's own darks move."""
    observation = night.planner.observations.create(night.target(), [row(5), dark(10, 60.0)])
    plan(night, FIRST, dark(), observations=[observation])

    refresh_on(night, 1)

    old = night.planner.schedules.get(FIRST)
    assert [(item.exposure_s, item.count) for item in old.observations[0].plan.exposures] == [
        (60.0, 5),
        (60.0, 10),
    ]
    assert night.planner.schedules.get(SECOND).observations == []
    assert counts(night, SECOND) == [(600.0, 20, 0)]


def test_the_background_refresh_moves_them(
    night: Night, darks: Darks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``suggest`` does it before its slow part."""
    plan(night, FIRST, dark())
    seen: list[str] = []

    def rest(*_arguments: object) -> list[str]:
        """Note what tonight holds when the suggestions would be worked out.

        Returns
        -------
        notes : `list` [`str`]
            None.
        """
        seen.append(night.planner.schedules.get(SECOND).id)
        return []

    monkeypatch.setattr(suggestion_refresh, "_refresh", rest)
    night.now = evening(1)

    night.planner.suggest()

    assert seen != [""]
    assert counts(night, SECOND) == [(600.0, 20, 0)]


def test_flats_stay_with_their_night(night: Night, darks: Darks) -> None:
    """Darks and biases move on; flats do not, and the night is incomplete."""
    flat = ExposureRequest(frame_type="FLAT", exposure_s=None, count=10)
    bias = ExposureRequest(frame_type="BIAS", exposure_s=None, count=5)
    plan(night, FIRST, flat, dark(4), bias)

    refresh_on(night, 1)

    left = night.planner.schedules.get(FIRST)
    moved = night.planner.schedules.get(SECOND)
    assert [str(row.frame_type.value) for row in left.calibration] == ["FLAT"]
    assert sorted(str(row.frame_type.value) for row in moved.calibration) == ["BIAS", "DARK"]
    assert status(night, FIRST) == ("incomplete", "Flats not taken do not move to a later night.")


def test_a_schedule_of_darks_stored_before_flats_still_loads(night: Night, darks: Darks) -> None:
    """A stored row has its exposure and names no filter."""
    stored = plan(night, FIRST, dark(4)).model_dump(mode="json")

    loaded = ObservationSchedule.model_validate(stored)

    assert [(row.exposure_s, row.count) for row in loaded.calibration] == [(600.0, 4)]
