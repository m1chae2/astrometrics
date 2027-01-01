"""Purpose: Test the darks that a night holds of its own, with no target.

Description: ``schedules.update(schedule, calibration=[...])`` on a stored plan
in a temporary folder and a stand-in library. The tests read the darks back,
check what is refused, how they are counted and merged, and how they change
the night's status.
"""

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConflictError, InvalidArgumentError
from wayfindinglib import ExposureRequest, ObservationSchedule, Wayfinder
from wayfindinglib.api.test.test_planner_observations import NEXT_DAY, NIGHT, Night, night, row
from wayfindinglib.models.planning.stored_plan import StoredSchedule
from wayfindinglib.shared.remaining_time import TelescopeNight
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, make_frame

__all__ = ["night"]


def dark(count: int = 20, exposure_s: float = 600.0, **changes: object) -> ExposureRequest:
    """Build a row of dark frames.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(frame_type="DARK", exposure_s=exposure_s, count=count, **changes)


def take_lights(night: Night, *, gain: int, offset: int) -> None:
    """Put one light frame in the library, as the camera's newest."""
    library = night.library
    library.frames_by_target["M 106"] = [make_frame(0, target_id="M 106", gain=gain, offset=offset)]
    library.targets.query = lambda **_k: SimpleNamespace(items=(library.targets.get("M 106"),))


def take_darks(night: Night, count: int, exposure_s: float = 600.0, gain: int = 120) -> None:
    """Let dark frames of tonight be in the calibration library."""
    frames = [
        make_frame(minute, exposure_s=exposure_s, gain=gain, taken=NIGHT_START) for minute in range(count)
    ]
    night.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=lambda kind: frames))


def with_darks(night: Night, *rows: ExposureRequest, **members: list) -> ObservationSchedule:
    """Make tonight's schedule and give it darks of its own.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.
    """
    schedule = night.planner.schedules.create(NIGHT, members.get("observations", []))
    return night.planner.schedules.update(schedule, calibration=list(rows))


def darks_event(schedule: ObservationSchedule) -> tuple[str, float]:
    """Give the state and the time of the darks of a night.

    Returns
    -------
    state, duration_s : `str`, `float`
        Of the one ``darks`` event.
    """
    (event,) = [item for item in schedule.events or [] if item.kind == "darks"]
    return event.state, event.duration_s


def test_darks_are_stored_with_the_usual_settings_and_read_again(night: Night) -> None:
    """A gain and offset left out are those of the newest light frame."""
    take_lights(night, gain=100, offset=30)

    schedule = with_darks(night, dark(), dark(5, 60.0, gain=0, offset=7, binning=2))

    assert schedule.revision == 1
    read = night.planner.schedules.get(NIGHT)
    assert [
        (item.exposure_s, item.count, item.gain, item.offset, item.binning) for item in read.calibration
    ] == [
        (600.0, 20, 100, 30, 1),
        (60.0, 5, 0, 7, 2),
    ]
    assert read.observations == []
    assert night.planner.schedules.query(night=NIGHT)[0].calibration == read.calibration
    assert night.planner.schedules.update(read, calibration=[]).calibration == []


def test_a_schedule_stored_without_darks_has_none() -> None:
    """Records from before this field still load."""
    old = '{"id": "s1", "night": "2026-10-24", "configuration_id": "c", "observation_ids": []}'

    assert StoredSchedule.model_validate_json(old).calibration == []


@pytest.mark.parametrize(
    "rows",
    [
        lambda: [row(5)],
        lambda: [{"frame_type": "DARK", "exposure_s": 600.0, "count": 0}],
        lambda: [{"frame_type": "DARK", "exposure_s": 0.0, "count": 5}],
        lambda: [{"frame_type": "DARK", "count": 5}],
        lambda: [dark().model_copy(update={"count": 0})],
        lambda: 5,
    ],
    ids=["light", "no count", "no exposure", "exposure left out", "copied with no count", "not a list"],
)
def test_a_row_that_is_no_dark_is_refused(night: Night, rows: Callable[[], object]) -> None:
    """Nothing is stored."""
    schedule = with_darks(night, dark())

    with pytest.raises(InvalidArgumentError):
        night.planner.schedules.update(schedule, calibration=rows())

    assert [item.count for item in night.planner.schedules.get(NIGHT).calibration] == [20]


def test_a_stale_copy_and_a_running_session_cannot_change_the_darks(night: Night) -> None:
    """The same rules as for the observations."""
    old = night.planner.schedules.create(NIGHT)
    schedule = night.planner.schedules.update(old, calibration=[dark()])
    with pytest.raises(ConflictError, match="changed since you read it"):
        night.planner.schedules.update(old, calibration=[])

    night.now = NIGHT_START
    night.planner._context.telescope_night = lambda: TelescopeNight(NIGHT, {"M 57": (5, 1)}, "M 57")
    for rows in ([], [dark(30)]):
        with pytest.raises(ConflictError, match="session is running"):
            night.planner.schedules.update(schedule, calibration=rows)


def test_adding_an_observation_keeps_the_darks(night: Night) -> None:
    """Only what is given changes."""
    schedule = with_darks(night, dark())

    changed = night.planner.schedules.update(schedule, observations=[night.plan()])

    assert [item.count for item in changed.calibration] == [20]


def test_darks_of_the_night_and_of_observations_are_taken_once(night: Night) -> None:
    """One row for each setting, with the larger count."""
    observation = night.planner.observations.create(night.target(), [row(5), dark(10), dark(4, 60.0)])
    schedule = with_darks(night, dark(), observations=[observation])

    assert darks_event(schedule) == ("next", 20 * 600.0 + 4 * 60.0)

    take_darks(night, 3)
    night.now = NIGHT_START

    left_s = darks_event(night.planner.schedules.get(NIGHT))[1]
    assert left_s == pytest.approx(17 * 600.0 + 4 * 60.0)


def test_a_night_of_darks_alone_is_complete_once_they_are_taken(night: Night) -> None:
    """It says how many are there, before and after the night."""
    with_darks(night, dark())
    assert night.planner.schedules.get(NIGHT).status == "planned"
    assert darks_event(night.planner.schedules.get(NIGHT)) == ("next", 20 * 600.0)

    take_darks(night, 3)
    night.now = NEXT_DAY
    past = night.planner.schedules.query(night=NIGHT)[0]
    # Not incomplete: the refresh moves the rest on.
    assert (past.status, past.reason) == ("planned", "The dark frames not taken move on to the next night.")
    assert [item.count for item in past.calibration] == [20]

    take_darks(night, 20)
    # A kept answer is read again after some minutes.
    night.now = NEXT_DAY + timedelta(hours=1)
    past = night.planner.schedules.query(night=NIGHT)[0]
    assert (past.status, past.reason) == ("complete", "Every dark frame was taken.")


def test_darks_of_other_settings_do_not_count(night: Night) -> None:
    """Another exposure or gain is not the same dark."""
    with_darks(night, dark(2, gain=120))
    take_darks(night, 2, gain=0)

    assert night.planner.schedules.get(NIGHT).status == "planned"


def test_the_darks_of_the_night_count_as_planned_darks(night: Night) -> None:
    """An observation of the night then lacks none for them."""
    nothing = SimpleNamespace(problem="none", fallbacks=[], count=0)
    night.library.config = SimpleNamespace(
        get_cameras=list,
        get_library_path=lambda: "/nonexistent",
        get_minimum_calibration_frames=lambda: 3,
    )
    night.library.calibration = SimpleNamespace(
        query=lambda kind: [],
        match=lambda settings: [SimpleNamespace(dark=nothing, flat=nothing) for _ in settings],
    )
    schedule = night.planner.schedules.create(NIGHT, [night.plan()])
    night.planner.schedules.update(schedule, calibration=[dark(30, 60.0)])

    def lacking() -> list[str]:
        """Read which kinds of calibration the observation lacks.

        Returns
        -------
        kinds : `list` [`str`]
            The frame types of the missing rows.
        """
        (observation,) = night.planner.schedules.get(NIGHT).observations
        return [item.frame_type.value for item in observation.missing_calibration]

    assert lacking() == ["FLAT"]

    night.planner.schedules.update(night.planner.schedules.get(NIGHT), calibration=[])

    assert lacking() == ["DARK", "FLAT"]


def test_auto_schedule_fills_a_night_that_holds_only_darks(night: Night) -> None:
    """It keeps them, whether they are its own or an observation's."""
    holder = night.planner.observations.create(night.target("M 57"), [dark()])
    schedule = with_darks(night, dark(5, 60.0), observations=[holder])

    arranged = night.planner.schedules.arrange(schedule)

    assert holder.id in [item.id for item in arranged.observations]
    assert [item.count for item in arranged.calibration] == [5]


def test_each_row_says_how_many_of_it_are_taken(night: Night) -> None:
    """At most its count; a list of schedules does not work it out."""
    schedule = with_darks(night, dark(), dark(2, 60.0))
    assert schedule.calibration_taken == [0, 0]

    frames = [make_frame(minute, exposure_s=600.0, taken=NIGHT_START) for minute in range(3)]
    frames += [make_frame(minute, exposure_s=60.0, taken=NIGHT_START) for minute in range(5)]
    night.library.calibration = SimpleNamespace(frames=SimpleNamespace(query=lambda kind: frames))
    night.now = NIGHT_START

    assert night.planner.schedules.get(NIGHT).calibration_taken == [3, 2]
    assert night.planner.schedules.query(night=NIGHT)[0].calibration_taken is None
    assert night.planner.schedules.get("2026-10-27").calibration_taken == []


def test_the_count_of_darks_taken_cannot_be_set(night: Night) -> None:
    """It is worked out on each read."""
    schedule = with_darks(night, dark())

    with pytest.raises(InvalidArgumentError, match="Give one or more of"):
        night.planner.schedules.update(schedule, calibration_taken=[20])

    changed = night.planner.schedules.update(
        schedule.model_copy(update={"calibration_taken": [20]}), calibration=[dark()]
    )
    assert changed.calibration_taken == [0]


def test_a_finished_darks_observation_does_not_end_a_night_with_more_darks(night: Night) -> None:
    """The night's own darks are still missing."""
    holder = night.planner.observations.create(night.target(), [dark(3)])
    with_darks(night, dark(), observations=[holder])
    take_darks(night, 3)
    night.now = NIGHT_START

    schedule = night.planner.schedules.get(NIGHT)

    assert schedule.observations[0].status == "complete"
    assert schedule.status == "planned"
    take_darks(night, 20)
    night.now = NEXT_DAY
    assert night.planner.schedules.query(night=NIGHT)[0].status == "complete"


def test_wayfinder_gives_the_planner_what_the_observatory_saw(
    config_in_tmp_path: AppConfiguration, tmp_path: Path
) -> None:
    """The lock of the plan reads the session's memory of the darks."""
    config_in_tmp_path.update_config({"Wayfinding Library": {"path": str(tmp_path / "own_library")}})
    wayfinder = Wayfinder(config_in_tmp_path, astrometrics=MagicMock(), simulated=True)
    try:
        session = wayfinder.observatory._context.night_session
        seen = [wayfinder.planner._context.holds_darks()]
        for name in ("holds_darks", "darks_starting"):
            setattr(session, name, True)
            seen.append(wayfinder.planner._context.holds_darks())
            setattr(session, name, False)
    finally:
        wayfinder.close()

    assert seen == [False, True, True]
