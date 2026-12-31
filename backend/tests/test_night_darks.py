"""Purpose: Test the darks of a night that has no target for them.

Description: The plan service sets and counts them over the real planner on a
temporary store, and the session service starts them and says when they are
done, over stand-ins. No telescope is reached. Also the "done about" time and
the times on the cards: both take off the part of the picture under way.
"""

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import InvalidArgumentError
from backend.routers import rpc_router
from backend.rpc_inputs import check_inputs, handler_function
from backend.services.observatory.plan_service import PlanService
from backend.services.observatory.plan_views import (
    NightEvent,
    Observation,
    ObservationSchedule,
    end_by,
    stretch_end,
)
from backend.services.observatory.target_imaging_executor import TargetImagingExecutor
from backend.tests.test_observing_session import _Observatory
from backend.tests.test_plan_service import ROWS, service
from wayfindinglib import ExposureRequest
from wayfindinglib.shared.test.frame_library_helpers import make_frame

__all__ = ["service"]


def _dark(count: int = 20, exposure_s: float = 600.0) -> ExposureRequest:
    """Make a row of dark frames.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    return ExposureRequest(frame_type="DARK", exposure_s=exposure_s, count=count)


def _library_darks(service: PlanService, *taken: datetime, exposure_s: float = 600.0) -> None:
    """Let dark frames taken at these moments be in the calibration library."""
    frames = [make_frame(0, exposure_s=exposure_s, taken=moment) for moment in taken]
    service.wayfinder.astrometrics.calibration = SimpleNamespace(
        frames=SimpleNamespace(query=lambda **_kind: frames)
    )


def _night_darks(schedule: Any) -> list[tuple[float, int, int]]:
    """Give the merged dark rows as short words.

    Returns
    -------
    rows : `list` [`tuple`]
        The exposure, the count and the frames taken of each.
    """
    return [(row.exposure_s, row.count, row.frames_taken) for row in schedule.night_darks]


def test_darks_make_tonights_schedule_when_there_is_none(service: PlanService) -> None:
    """No target is needed."""
    schedule = service.edit_schedule(calibration=[_dark()])

    assert schedule.observations == []
    assert [(row.exposure_s, row.count) for row in schedule.calibration] == [(600.0, 20)]
    assert _night_darks(schedule) == [(600.0, 20, 0)]
    assert schedule.night == observing_night_id(time.time())
    assert ("plan:changed", ["observations_changed"]) in service.sockets.kinds()
    assert service.current_schedule().calibration == schedule.calibration


def test_the_library_darks_of_tonight_count_as_taken(service: PlanService) -> None:
    """Also after a restart; yesterday's do not."""
    now = datetime.now(UTC)
    _library_darks(service, now, now, now, now - timedelta(days=2))

    schedule = service.edit_schedule(calibration=[_dark()])

    assert _night_darks(schedule) == [(600.0, 20, 3)]
    again = PlanService(service.wayfinder, service.sockets).current_schedule()
    assert _night_darks(again) == [(600.0, 20, 3)]
    # The library counts them, row by row.
    assert (schedule.calibration_taken, again.calibration_taken) == ([3], [3])
    assert _night_darks(service.last_schedule()) == [(600.0, 20, 3)]


def test_a_dark_of_an_observation_is_one_row_with_the_nights(service: PlanService) -> None:
    """The larger count, and never both."""
    dark = {"frame_type": "DARK", "exposure_s": 600.0, "count": 10}
    observation = service.create_observation("M 81", exposures=[*ROWS, dark])
    service.add_to_tonight(observation.id)

    schedule = service.edit_schedule(calibration=[_dark()])

    assert _night_darks(schedule) == [(600.0, 20, 0)]
    assert len(schedule.observations) == 1


def test_darks_and_observations_change_together_or_alone(service: PlanService) -> None:
    """What is not given stays."""
    schedule = service.add_to_tonight(service.create_observation("M 57", ROWS).id)
    schedule = service.edit_schedule(calibration=[_dark()], expected_revision=schedule.revision)
    ids = [item.id for item in schedule.observations]

    reordered = service.edit_schedule(schedule.night, ids, schedule.revision)
    assert _night_darks(reordered) == [(600.0, 20, 0)]

    cleared = service.edit_schedule(schedule.night, [], reordered.revision, calibration=[])
    assert (cleared.observations, cleared.calibration, cleared.night_darks) == ([], [], [])


def test_a_call_with_nothing_to_change_is_refused(service: PlanService) -> None:
    """The caller is told."""
    with pytest.raises(InvalidArgumentError, match="observation_ids or calibration"):
        service.edit_schedule("2026-12-30")


def test_the_method_takes_dark_rows_as_the_app_sends_them() -> None:
    """Plain values become exposure rows; no night or ids are needed."""
    row = {"frame_type": "DARK", "exposure_s": 600, "count": 20}

    values = check_inputs(
        "plan:edit_schedule",
        handler_function(rpc_router.HANDLERS["plan:edit_schedule"]),
        {"calibration": [row]},
    )

    assert values["calibration"] == [_dark()]


def _schedule_of_darks(taken: int = 0, count: int = 20) -> SimpleNamespace:
    """Make tonight's schedule of darks alone, as the service reads it.

    Returns
    -------
    schedule : `types.SimpleNamespace`
        With no observation.
    """
    return SimpleNamespace(
        id="tonight",
        observations=[],
        night_darks=[SimpleNamespace(exposure_s=600.0, count=count, frames_taken=taken)],
        night_events=[],
    )


class _Telescope:
    """The last polled status of the telescope."""

    def __init__(self, camera_status: str = "Idle") -> None:
        """Start connected."""
        self.camera_status = camera_status

    def get_last_status(self) -> dict[str, str]:
        """Give what the camera does.

        Returns
        -------
        status : `dict`
            The fields the session reads.
        """
        return {"connection_status": "Connected", "camera_status": self.camera_status}


def _session(state: str, schedule: Any, camera: str = "Idle") -> TargetImagingExecutor:
    """Build the session service over stand-ins that take darks.

    Returns
    -------
    executor : `TargetImagingExecutor`
        The service.
    """
    observatory = _Observatory(state)
    read = observatory.get_status

    def get_status(*, parts: list[str]) -> Any:
        """Say that the 600 s darks are on.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        status = read(parts=parts)
        if parts == ["session"] and status.session.state != "idle":
            status.session.target_name = "Calibration"
            status.session.target_id = None
            status.session.exposure = SimpleNamespace(
                filter="Dark", exposure_s=600.0, frames_taken=3, frames_planned=20
            )
        return status

    observatory.get_status = get_status
    return TargetImagingExecutor(
        SimpleNamespace(observatory=observatory),
        SimpleNamespace(current_schedule=lambda: schedule),
        telescope_service=_Telescope(camera),
    )


def test_a_night_of_darks_alone_can_be_started() -> None:
    """Start is offered, and it is sent to the library."""
    executor = _session("idle", _schedule_of_darks())

    state = executor.get_status()

    assert state["can"]["start"]
    assert not state["start_needs_daylight"]
    assert (state["night_left_s"], state["night_exposure_s"]) == (12000.0, 12000.0)
    executor.begin_imaging()
    assert "start" in executor._library._wayfinder.observatory.calls


def test_darks_alone_are_named_while_they_are_being_started() -> None:
    """Before the telescope reports them."""
    executor = _session("idle", _schedule_of_darks())
    executor._library._is_own_run = True

    state = executor._library.read([], {}, has_darks_left=True)

    assert state.state in ("idle", "done", "paused")
    executor._library.is_starting = True
    state = executor._library.read([], {}, has_darks_left=True)
    assert (state.state, state.target_name, state.step) == ("running", "Calibration", "waiting")


def _ends_in_s(state: dict[str, Any]) -> float:
    """Say how long from now the session says it ends.

    Returns
    -------
    seconds : `float`
        The time.
    """
    return (datetime.fromisoformat(state["night_ends_at"]) - datetime.now(UTC)).total_seconds()


def test_the_time_left_leaves_out_what_is_over_of_the_picture_under_way() -> None:
    """17 darks are left, and 500 s of the first of them are over."""
    executor = _session("running", _schedule_of_darks(taken=3), "Exposing (100s)")

    state = executor.get_status()

    assert _ends_in_s(state) == pytest.approx(17 * 600.0 - 500.0, abs=3)
    assert state["night_left_s"] == pytest.approx(17 * 600.0 - 500.0, abs=3)


def test_the_time_left_holds_while_the_picture_is_saved() -> None:
    """It does not jump back by a whole exposure between two pictures."""
    executor = _session("running", _schedule_of_darks(taken=3), "Exposing (100s)")
    first = executor.get_status()["night_ends_at"]

    executor._telescope_service.camera_status = "Downloading"
    assert executor.get_status()["night_ends_at"] == first

    executor._telescope_service.camera_status = "Idle"
    assert executor.get_status()["night_ends_at"] == first


def test_counts_older_than_the_picture_are_read_again_first() -> None:
    """A picture saved since the last read would count twice."""
    schedule = _schedule_of_darks(taken=3)
    executor = _session("running", schedule, "Exposing (100s)")
    first = executor.get_status()["night_ends_at"]

    # The next picture began 10 s ago, after the counts were read.
    executor._counts_read_at = datetime.now(UTC) - timedelta(seconds=60)
    executor._telescope_service.camera_status = "Exposing (590s)"
    schedule.night_darks[0].frames_taken = 3
    assert executor._publish()["night_ends_at"] == first
    assert executor._read_at is None

    schedule.night_darks[0].frames_taken = 4
    state = executor.get_status()

    assert _ends_in_s(state) == pytest.approx(16 * 600.0 - 10.0, abs=3)


def test_the_darks_of_an_earlier_start_count_with_those_of_this_one() -> None:
    """Ekos counts only the job that it was sent the last time."""
    executor = _session("running", _schedule_of_darks(taken=5))
    executor.get_status()
    job = SimpleNamespace(filter="Dark", exposure_s=600.0, frames_taken=2, frames_planned=15)

    executor._note_darks(SimpleNamespace(target_name="Calibration", state="running", exposure=job))

    assert executor._darks_taken_tonight() == {("DARK", "", 600.0): 7}


def test_a_paused_or_waiting_night_has_no_end() -> None:
    """Nothing is under way."""
    executor = _session("paused", _schedule_of_darks(taken=3), "Idle")

    state = executor.get_status()

    assert state["night_ends_at"] is None
    assert state["night_left_s"] == pytest.approx(17 * 600.0)


def _events(now: datetime) -> list[NightEvent]:
    """Lay out a running target, a wait for a set time and a later target.

    Returns
    -------
    events : `list` [`NightEvent`]
        In running order, with minutes from `now`.
    """

    def event(kind: str, state: str, start: float, end: float, key: str | None = None) -> NightEvent:
        """Make one event.

        Returns
        -------
        event : `NightEvent`
            The event.
        """
        return NightEvent(
            kind=kind,
            state=state,
            start_utc=now + timedelta(minutes=start),
            end_utc=now + timedelta(minutes=end),
            duration_s=(end - start) * 60.0,
            observation_id=key,
        )

    return [
        event("target", "running", -20, 40, "a"),
        event("gap", "next", 40, 100),
        event("target", "next", 100, 130, "b"),
    ]


def _cards(events: list[NightEvent]) -> ObservationSchedule:
    """Make a schedule with a card for each target of the events.

    Returns
    -------
    schedule : `ObservationSchedule`
        As the apps read it, without the rest.
    """
    observations = [
        Observation.model_construct(
            id=item.observation_id, expected_start_utc=item.start_utc, expected_end_utc=item.end_utc
        )
        for item in events
        if item.observation_id
    ]
    return ObservationSchedule.model_construct(observations=observations, night_events=events)


def test_the_cards_end_when_the_session_says() -> None:
    """What waits for a set time does not move; the wait lasts longer."""
    now = datetime.now(UTC)
    schedule = _cards(_events(now))
    assert stretch_end(schedule.night_events) == now + timedelta(minutes=40)

    moved = end_by(schedule, now + timedelta(minutes=31), 660.0)

    first, wait, later = moved.night_events
    assert (first.start_utc, first.end_utc) == (now - timedelta(minutes=20), now + timedelta(minutes=31))
    assert (wait.start_utc, wait.end_utc, wait.duration_s) == (first.end_utc, later.start_utc, 69 * 60.0)
    assert later.end_utc == now + timedelta(minutes=130)
    running, waiting = moved.observations
    assert (running.expected_start_utc, running.expected_end_utc) == (first.start_utc, first.end_utc)
    assert waiting.expected_end_utc == later.end_utc
    # The schedule that was read is as it was: it may be given to others.
    assert schedule.night_events[0].end_utc == now + timedelta(minutes=40)
    assert schedule.observations[0].expected_end_utc == now + timedelta(minutes=40)


def test_a_move_that_one_picture_cannot_explain_is_not_made() -> None:
    """The counts and the countdown are then of different moments."""
    now = datetime.now(UTC)
    schedule = _cards(_events(now))

    assert end_by(schedule, now + timedelta(minutes=10), 660.0) is schedule
    assert end_by(schedule, now + timedelta(minutes=40), 660.0) is schedule


def test_the_header_and_the_cards_take_off_the_same_time() -> None:
    """The read that the apps use is moved; the session's own is not."""
    now = datetime.now(UTC)
    events = _events(now)[:1]
    schedule = _schedule_of_darks(taken=3)
    schedule.night_events = events
    schedule.observations = [
        SimpleNamespace(
            id="a",
            target_id="M 81",
            status="running",
            reason="",
            plan=SimpleNamespace(exposures=[], exposure_s=0.0),
            remaining=None,
            light_left_s=2400.0,
        )
    ]
    executor = _session("running", schedule, "Exposing (100s)")

    state = executor.get_status()
    end, exposure_s = executor._end_under_way()

    assert exposure_s == pytest.approx(600.0)
    assert _ends_in_s(state) == pytest.approx(40 * 60 - 500, abs=3)
    cards = end_by(_cards(_events(now)[:1]), end, exposure_s + 60.0)
    ends = datetime.fromisoformat(state["night_ends_at"])
    assert abs((cards.night_events[0].end_utc - ends).total_seconds()) < 2
    assert events[0].end_utc == now + timedelta(minutes=40)


def test_the_apps_read_of_the_plan_is_moved_to_that_end(service: PlanService) -> None:
    """And the read the session makes is left as counted."""
    service.add_to_tonight(service.create_observation("M 57", ROWS).id)
    counted = service.current_schedule()
    end = stretch_end(counted.night_events)
    assert end is not None
    service.night_end_live = lambda: (end - timedelta(seconds=90), 600.0)

    read = service.read_current_schedule()

    assert abs((end - timedelta(seconds=90) - stretch_end(read.night_events)).total_seconds()) < 2
    assert abs((stretch_end(service.current_schedule().night_events) - end).total_seconds()) < 2


@pytest.mark.parametrize(("state", "is_unsettled"), [("idle", False), ("running", True), ("paused", True)])
def test_a_new_night_waits_until_the_telescope_was_looked_at(state: str, is_unsettled: bool) -> None:
    """Only then can the library tell that no earlier darks are being taken."""
    executor = _session(state, _schedule_of_darks())
    executor._telescope_service.get_last_status = lambda: {"connection_status": "Disconnected"}
    assert executor.is_night_unsettled()

    executor.get_status()

    assert executor.is_night_unsettled() is is_unsettled
