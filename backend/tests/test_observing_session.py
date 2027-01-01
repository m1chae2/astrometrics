"""Purpose: Test the rules of an observing session.

Description: Each state allows its buttons, a running session refuses every
other command of the telescope and the camera, Park and Stop always act, and
the state is read again after a restart. A stand-in observatory takes the
library's place.
"""

import asyncio
import contextlib
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration, FilterType
from astrometricslib.exceptions import ConflictError, HardwareError, PermissionDeniedError
from astrometricslib.jobs import registered_job
from backend.container import container
from backend.routers import rpc_router
from backend.services.observatory import plan_service, session_rules, target_imaging_executor
from backend.services.observatory.session_rules import (
    SessionExposure,
    SessionState,
    connects_device,
    is_locked_command,
    session_actions,
    session_phase,
    step_label,
    waits_for_guiding,
)
from backend.services.observatory.target_imaging_executor import (
    TargetImagingExecutor,
    _frames_left,
    _LibraryRun,
    _picture_step,
)
from backend.services.observatory.telescope_service import TelescopeService
from wayfindinglib.api.observatory import Observatory


def _policy(state: str = "AUTHORITATIVE") -> Any:
    """Build the safety part of a status.

    Returns
    -------
    safety : `SimpleNamespace`
        With the mount and the camera in the given state.
    """
    entries = [
        SimpleNamespace(capability=name, state=state) for name in ("MOUNT_CONTROL", "CAPTURE_ORCHESTRATION")
    ]
    return SimpleNamespace(delegation_policy=SimpleNamespace(capability_delegations=entries))


class _Observatory:
    """A library that reports the session."""

    def __init__(self, state: str = "running") -> None:
        """Start in a state."""
        self.calls: list[Any] = []
        self.failing: set[Any] = set()
        self.state = state
        self.mount = SimpleNamespace(park=lambda: self._call("mount.park"))

    def _call(self, call: Any) -> None:
        """Record a call, and fail it if it is set to fail.

        Raises
        ------
        HardwareError
            If the call is set to fail.
        """
        self.calls.append(call)
        if call in self.failing:
            raise HardwareError("The telescope did not answer.")

    def get_status(self, *, parts: list[str]) -> Any:
        """Answer the safety or the session part.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        if parts == ["safety"]:
            return SimpleNamespace(safety=_policy())
        session = SimpleNamespace(
            state=self.state,
            target_id="M 81",
            target_name="Bode's Galaxy",
            step="imaging",
            exposure=SimpleNamespace(filter="L", exposure_s=60.0, frames_taken=3, frames_planned=10),
            remaining_s=420.0,
            next_target_name="M 13",
            message="",
            since="2026-12-24T03:00:00+00:00",
        )
        return SimpleNamespace(session=session)

    def start(self, schedule: Any) -> Any:
        """Accept a plan and return at once.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted run.
        """
        self._call("start")
        self.state = "running"
        return SimpleNamespace(outcome="ran", reason="")

    def pause(self) -> None:
        """Record the pause."""
        self._call("pause")

    def skip(self) -> None:
        """Record the skip."""
        self._call("skip")

    def stop(self, *, park: bool = False) -> None:
        """Record the stop."""
        self._call(("stop", park))
        self.state = "idle"


def _schedule() -> Any:
    """Build tonight's schedule with one observation left.

    Returns
    -------
    schedule : `SimpleNamespace`
        The schedule.
    """
    observation = SimpleNamespace(
        target_id="M 81",
        status="planned",
        plan=SimpleNamespace(exposures=[object()]),
        remaining=None,
    )
    return SimpleNamespace(id="tonight", observations=[observation])


def _executor(observatory: _Observatory, **services: Any) -> TargetImagingExecutor:
    """Build the service over a stand-in.

    Returns
    -------
    executor : `TargetImagingExecutor`
        The service.
    """
    plan_service = SimpleNamespace(current_schedule=_schedule)
    return TargetImagingExecutor(SimpleNamespace(observatory=observatory), plan_service, **services)


@pytest.mark.parametrize(
    ("phase", "expected"),
    [
        ("idle", {"start", "park"}),
        ("done", {"start", "park"}),
        ("running", {"pause", "skip", "stop", "park"}),
        ("pausing", {"start", "skip", "stop", "park"}),
        ("paused", {"start", "stop", "park"}),
        ("stopping", {"park"}),
        ("offline", {"park"}),
    ],
)
def test_each_state_allows_its_buttons(phase: str, expected: set[str]) -> None:
    """The backend says which buttons both apps offer."""
    can = session_actions(phase, is_going=False, has_work=True, can_command=True, can_skip=True)
    assert {name for name, is_on in can.model_dump().items() if is_on} == expected
    none = session_actions(
        phase, is_going=False, has_work=True, can_command=False, can_skip=True, has_darks=True
    )
    assert not any(none.model_dump().values())
    # With darks missing, the question after Stop offers them.
    with_darks = session_actions(
        phase, is_going=False, has_work=True, can_command=True, can_skip=True, has_darks=True
    )
    assert with_darks.take_darks == ("stop" in expected)


@pytest.mark.parametrize(
    ("facts", "phase"),
    [
        ({}, "idle"),
        ({"is_complete": True}, "done"),
        ({"is_going": True}, "running"),
        ({"is_going": True, "pause_requested": True}, "pausing"),
        ({"is_going": True, "stop_requested": True}, "stopping"),
        ({"pause_requested": True, "has_work": True}, "paused"),
        ({"is_offline": True}, "offline"),
    ],
)
def test_the_state_without_a_report(facts: dict[str, bool], phase: str) -> None:
    """A library with no report is answered from the run and the schedule."""
    given = dict.fromkeys(
        ("is_going", "pause_requested", "stop_requested", "has_work", "is_complete", "is_offline"), False
    )
    assert session_phase(**{**given, **facts}) == phase


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("telescope:slew_target", {}),
        ("telescope:slew_coordinates", {}),
        ("telescope:set_tracking", {"enabled": False}),
        ("telescope:manual_move", {"direction": "n", "start": True}),
        ("guiding:start", {}),
        ("guiding:stop", {}),
        ("imaging:capture", {}),
        ("imaging:stop_capture", {}),
        ("telescope:set_indi_property", {"property_name": "CCD_TEMPERATURE"}),
        ("telescope:focus_move", {}),
        ("telescope:set_filter", {}),
        ("telescope:warm_camera", {}),
        ("library:call", {"library": "wayfinder", "path": "observatory.imaging.warm_camera"}),
        ("library:call", {"library": "wayfinder", "path": "observatory.mount.slew"}),
    ],
)
def test_a_running_session_refuses_a_command(method: str, params: dict[str, Any]) -> None:
    """Commands of the telescope and camera are refused in one sentence."""
    executor = _executor(_Observatory())
    executor.get_status()
    with pytest.raises(ConflictError, match="only Park and Stop") as refusal:
        executor.refuse_if_locked(method, params)
    assert refusal.value.details == {"session_locked": True}


_CONNECT = {"device": "Camera", "name": "CONNECTION", "value": "On", "element": "CONNECT"}
"""The write of the Connect button."""


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("telescope:set_indi_property", {**_CONNECT, "element": "DISCONNECT"}),
        ("telescope:set_indi_property", {**_CONNECT, "value": "Off"}),
        ("telescope:set_indi_property", {**_CONNECT, "name": "CCD_COOLER"}),
        ("telescope:set_indi_property", {**_CONNECT, "device": ""}),
        ("telescope:slew_coordinates", _CONNECT),
        (
            "library:call",
            {"library": "wayfinder", "path": "observatory.equipment.set_device_property"},
        ),
    ],
)
def test_only_the_connect_write_counts_as_one(method: str, params: dict[str, Any]) -> None:
    """Anything else that looks like it stays locked."""
    assert connects_device(method, params) is None
    assert connects_device("telescope:set_indi_property", _CONNECT) == "Camera"


@pytest.mark.parametrize(
    ("state", "connection", "change", "is_allowed"),
    [
        ("running", "Off", {}, True),
        ("paused", "Off", {}, True),
        ("running", "On", {}, False),
        ("paused", "On", {}, False),
        ("running", "Off", {"element": "DISCONNECT"}, False),
        ("running", "Off", {"name": "CCD_TEMPERATURE"}, False),
    ],
)
def test_a_session_lets_only_a_dropped_device_be_connected(
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    connection: str,
    change: dict[str, str],
    is_allowed: bool,
) -> None:
    """Through the real dispatch: the command runs, or is refused."""
    executor = _executor(_Observatory(state))
    executor.get_status()
    camera = {
        "DRIVER_INFO": {"elements": {"DRIVER_INTERFACE": "6"}},
        "CONNECTION": {"elements": {"CONNECT": connection}},
    }
    library = SimpleNamespace(
        get_status=lambda *, parts: SimpleNamespace(device_properties={"Camera": camera})
    )
    service = TelescopeService(wayfinder=SimpleNamespace(observatory=library, astrometrics=MagicMock()))
    ran: list[str] = []

    async def execute(method: str, params: dict[str, Any]) -> bool:
        """Stand in for the handler, and keep what ran.

        Returns
        -------
        result : `bool`
            `True`.
        """
        await asyncio.sleep(0)
        ran.append(method)
        return True

    monkeypatch.setattr(container, "target_imaging_executor", executor)
    monkeypatch.setattr(container, "telescope_service", service)
    monkeypatch.setattr(rpc_router.rpc_registry, "execute", execute)

    outcome = asyncio.run(rpc_router.dispatch_rpc("telescope:set_indi_property", {**_CONNECT, **change}))

    assert ran == (["telescope:set_indi_property"] if is_allowed else [])
    assert (outcome.error is None) is is_allowed
    if not is_allowed:
        assert outcome.error.code == "conflict"


def test_a_running_session_takes_a_refocus() -> None:
    """Refocus waits for the picture and goes on, so it is not locked."""
    executor = _executor(_Observatory())
    executor.get_status()
    assert not is_locked_command("telescope:refocus", {})
    executor.refuse_if_locked("telescope:refocus", {})


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("telescope:park", {}),
        ("sequencer:stop", {"park": True}),
        ("telescope:abort_motion", {}),
        ("telescope:manual_move", {"direction": "n", "start": False}),
        ("telescope:status", {}),
        ("library:call", {"library": "wayfinder", "path": "observatory.mount.park"}),
    ],
)
def test_park_and_stop_are_never_locked(method: str, params: dict[str, Any]) -> None:
    """A stop of any kind and every read go through."""
    assert not is_locked_command(method, params)


def test_the_report_is_passed_on_with_buttons_and_lock() -> None:
    """The library's session is what the apps read."""
    sent: list[dict[str, Any]] = []
    executor = _executor(_Observatory(), astrometrics_service=SimpleNamespace(update_session=sent.append))
    state = executor.get_status()
    assert state["state"] == "running"
    assert state["target_name"] == "Bode's Galaxy"
    assert state["exposure"] == {"filter": "L", "exposure_s": 60.0, "frames_taken": 3, "frames_planned": 10}
    assert (state["remaining_s"], state["next_target_name"], state["step"]) == (420.0, "M 13", "imaging")
    assert state["controls_locked"]
    offered = {name for name, is_on in state["can"].items() if is_on}
    assert offered == {"pause", "skip", "stop", "park"}
    assert sent == [state]


def test_a_restart_reads_the_state_again() -> None:
    """A new service finds the session that runs on the telescope computer."""
    observatory = _Observatory("paused")
    state = _executor(observatory).get_status()
    assert (state["state"], state["target_id"], state["controls_locked"]) == ("paused", "M 81", True)


def test_a_session_out_of_reach_stays_locked() -> None:
    """A computer that stops answering is offline, not finished."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    observatory.state = "offline"
    state = executor.get_status()
    assert (state["state"], state["controls_locked"], state["can"]["park"]) == ("offline", True, True)


@pytest.mark.parametrize(
    ("state", "phase"),
    [
        ("running", "running"),
        ("pausing", "running"),
        ("paused", "paused"),
        ("stopping", "closing"),
        ("idle", None),
        ("done", None),
    ],
)
def test_the_equipment_watch_hears_where_the_session_stands(state: str, phase: str | None) -> None:
    """Nothing is told before the first read; a stop is a closing down."""
    executor = _executor(_Observatory(state))
    assert executor.night_phase() is None
    executor.get_status()
    assert executor.night_phase() == phase


def test_skip_reaches_the_library_only_for_a_night_on_the_telescope() -> None:
    """Next target ends the target, or says plainly that it cannot."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    executor.skip_target()
    assert "skip" in observatory.calls
    own = _executor(_Observatory("idle"))
    own._library.is_going = lambda: True
    with pytest.raises(ConflictError, match="runs the night"):
        own.skip_target()


def test_a_start_under_way_is_worked_out_here() -> None:
    """Before the telescope reports the night, the schedule tells."""
    observatory = _Observatory("idle")
    release = threading.Event()
    observatory.start = lambda schedule: release.wait(5) and SimpleNamespace(outcome="ran", reason="")
    executor = _executor(observatory)
    executor._library._is_own_run = True
    executor._library._thread = threading.Thread(target=observatory.start, args=(None,))
    executor._library._thread.start()
    state = executor.get_status()
    release.set()
    assert (state["state"], state["target_id"], state["controls_locked"]) == ("running", "M 81", True)
    assert not state["can"]["skip"]


def test_park_still_acts_when_the_stop_fails() -> None:
    """The park goes ahead and the state says the session did not end."""
    observatory = _Observatory()
    observatory.failing = {("stop", False)}
    executor = _executor(observatory)
    executor.get_status()
    state = executor.stop_imaging(park=True)
    assert observatory.calls == [("stop", False), ("stop", True)]
    assert "could not be ended" in state["message"]


def test_the_mount_is_parked_when_the_stop_with_park_fails() -> None:
    """The plain park command is the last way."""
    observatory = _Observatory()
    observatory.failing = {("stop", False), ("stop", True)}
    executor = _executor(observatory)
    executor.stop_imaging(park=True)
    assert observatory.calls[-1] == "mount.park"


def test_the_plain_park_command_ends_the_session_first() -> None:
    """Park from any screen ends the session, and parks even if that fails."""
    observatory = _Observatory()
    observatory.failing = {("stop", False)}
    parked: list[bool] = []
    telescope = SimpleNamespace(
        park_telescope=lambda: parked.append(True) or True, get_last_status=lambda: None
    )
    executor = _executor(observatory, telescope_service=telescope)
    executor.get_status()
    assert executor.park_telescope()
    assert observatory.calls == [("stop", False)]
    assert parked == [True]
    assert "could not be ended" in executor.get_status()["message"]


def test_a_stop_that_fails_is_told_to_the_user() -> None:
    """A failed Stop is an error."""
    observatory = _Observatory()
    observatory.failing = {("stop", False)}
    with pytest.raises(HardwareError):
        _executor(observatory).stop_imaging()


@pytest.mark.parametrize(("step", "can_pause"), [("imaging", True), ("moving", False)])
def test_a_night_on_the_telescope_pauses_only_while_imaging(step: str, can_pause: bool) -> None:
    """Pause is on only while a picture is being taken."""
    observatory = _Observatory()
    read = observatory.get_status

    def get_status(*, parts: list[str]) -> Any:
        """Answer with the step of this case.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        status = read(parts=parts)
        if parts == ["session"]:
            status.session.step = step
        return status

    observatory.get_status = get_status
    assert _executor(observatory).get_status()["can"]["pause"] is can_pause


def test_a_handed_over_night_is_not_over_when_run_returns() -> None:
    """The report decides, and a restart would lose nothing."""
    observatory = _Observatory("idle")

    def run(schedule: Any) -> Any:
        """Accept the plan and return.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted night.
        """
        observatory.state = "running"
        return SimpleNamespace(outcome="ran", reason="")

    observatory.start = run
    executor = _executor(observatory)
    state = executor.begin_imaging()
    executor._library._thread.join(timeout=5.0)
    assert (state["state"], state["controls_locked"]) == ("running", True)
    assert executor.get_status()["state"] == "running"
    assert not executor.is_running()


@pytest.mark.parametrize("state", ["paused", "pausing", "stopping"])
def test_a_session_that_is_not_running_freely_stays_locked(state: str) -> None:
    """Going on does not align again, so nothing may move the telescope."""
    executor = _executor(_Observatory(state))
    assert executor.get_status()["controls_locked"]
    with pytest.raises(ConflictError, match="only Park and Stop"):
        executor.refuse_if_locked("telescope:slew_target", {})


def _telescope(connection: str) -> Any:
    """Build a telescope service that was polled once.

    Returns
    -------
    telescope : `SimpleNamespace`
        With the given connection.
    """
    return SimpleNamespace(get_last_status=lambda: {"connection_status": connection})


def test_commands_wait_for_the_first_read_of_a_reachable_telescope() -> None:
    """Park and Stop never wait, and an offline telescope holds nothing."""
    executor = _executor(_Observatory("idle"), telescope_service=_telescope("Connected"))
    with pytest.raises(ConflictError, match="Try again in a moment"):
        executor.refuse_if_locked("telescope:slew_target", {})
    executor.refuse_if_locked("telescope:park", {})
    executor.refuse_if_locked("telescope:abort_motion", {})
    executor.get_status()
    executor.refuse_if_locked("telescope:slew_target", {})
    offline = _executor(_Observatory("idle"), telescope_service=_telescope("Disconnected"))
    offline.refuse_if_locked("telescope:slew_target", {})


@pytest.mark.parametrize("failure", [HardwareError("x"), ValueError("x")])
def test_the_wait_ends_when_the_first_read_fails(failure: Exception) -> None:
    """Whatever the first read does, commands are not held for good."""
    observatory = _Observatory("idle")

    def get_status(*, parts: list[str]) -> Any:
        """Fail with the error of this case."""
        raise failure

    observatory.get_status = get_status
    executor = _executor(observatory, telescope_service=_telescope("Connected"))
    with contextlib.suppress(ValueError):
        executor.get_status()
    executor.refuse_if_locked("telescope:slew_target", {})


def test_a_stop_of_the_motion_ends_the_session() -> None:
    """Otherwise the session would move the telescope again."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    executor.end_for_stop()
    assert observatory.calls == [("stop", False)]
    assert not executor.get_status()["controls_locked"]


@pytest.mark.parametrize("after_job", [False, True])
def test_a_rejected_start_is_told_until_the_next_start(after_job: bool) -> None:
    """Every app reads why a start was refused, before or after the job."""
    observatory = _Observatory("idle")
    sent: list[dict[str, Any]] = []
    release = threading.Event()

    def reject(schedule: Any) -> Any:
        """Refuse the plan.

        Raises
        ------
        HardwareError
            Always.
        """
        if after_job:
            with registered_job(job_type="observation_run", target_id="tonight"):
                release.wait(5)
                raise HardwareError("The telescope did not take the plan.")
        raise HardwareError("The telescope did not take the plan.")

    observatory.start = reject
    executor = _executor(observatory, astrometrics_service=SimpleNamespace(update_session=sent.append))
    executor.get_status()
    if after_job:
        executor.begin_imaging()
        release.set()
    else:
        with pytest.raises(HardwareError):
            executor.begin_imaging()
    executor._library._thread and executor._library._thread.join(timeout=5.0)
    assert (sent[-1]["failed"], sent[-1]["message"]) == (True, "The telescope did not take the plan.")
    del observatory.start
    executor.begin_imaging()
    assert (sent[-1]["failed"], sent[-1]["message"]) == (False, None)


@pytest.mark.parametrize("after_job", [False, True])
def test_a_start_that_takes_nothing_says_why(after_job: bool) -> None:
    """The library raises nothing then, so the result is read."""
    why = "You skipped everything that was left, so there is nothing to take."
    observatory = _Observatory("idle")
    sent: list[dict[str, Any]] = []

    def take_nothing(schedule: Any) -> Any:
        """Answer that nothing was left to take.

        Returns
        -------
        result : `SimpleNamespace`
            A skipped run.
        """
        if after_job:
            with registered_job(job_type="observation_run", target_id="tonight"):
                pass
        return SimpleNamespace(outcome="skipped", reason=why)

    observatory.start = take_nothing
    executor = _executor(observatory, astrometrics_service=SimpleNamespace(update_session=sent.append))
    executor.get_status()

    executor.begin_imaging()
    executor._library._thread.join(timeout=5.0)

    assert (sent[-1]["failed"], sent[-1]["refused"], sent[-1]["message"]) == (True, True, why)
    del observatory.start
    executor.begin_imaging()
    assert (sent[-1]["failed"], sent[-1]["refused"], sent[-1]["message"]) == (False, False, None)


def test_a_start_ended_by_stop_is_no_failure() -> None:
    """You pressed Stop, so nothing needs to say why nothing was sent."""
    observatory = _Observatory("idle")
    release = threading.Event()

    def stopped(schedule: Any) -> Any:
        """Answer as the library does when Stop came first.

        Returns
        -------
        result : `SimpleNamespace`
            A skipped run.
        """
        with registered_job(job_type="observation_run", target_id="tonight"):
            release.wait(5)
        return SimpleNamespace(outcome="skipped", reason="Stopped before the night was sent.")

    observatory.start = stopped
    executor = _executor(observatory)
    executor.get_status()
    executor.begin_imaging()

    executor.stop_imaging()
    release.set()
    executor._library._thread.join(timeout=5.0)

    status = executor.get_status()
    assert (status["failed"], status["message"]) == (False, None)


def test_a_refused_start_is_named_so() -> None:
    """A refusal began no session, which the words say."""
    observatory = _Observatory("idle")
    sent: list[dict[str, Any]] = []

    def reject(schedule: Any) -> Any:
        """Refuse the plan.

        Raises
        ------
        HardwareError
            Always.
        """
        raise HardwareError("The telescope did not take the plan.")

    observatory.start = reject
    executor = _executor(observatory, astrometrics_service=SimpleNamespace(update_session=sent.append))
    executor.get_status()

    with pytest.raises(HardwareError):
        executor.begin_imaging()

    assert (sent[-1]["failed"], sent[-1]["refused"]) == (True, True)


def test_next_target_skips_only_the_target_the_user_saw() -> None:
    """A late Next target never ends the target after the one meant."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    with pytest.raises(ConflictError, match="already moved on"):
        executor.skip_target(target_id="M 13")
    assert "skip" not in observatory.calls
    executor.skip_target(target_id="M 81")
    assert "skip" in observatory.calls


def test_finishing_the_target_being_taken_ends_it_first() -> None:
    """The telescope goes on with the next, and the observation is complete."""
    observatory = _Observatory()
    schedule = _schedule()
    schedule.observations[0].id = "mine"
    executor = _executor(observatory)
    edits: list[tuple[str, str]] = []
    executor._plan_service = SimpleNamespace(
        current_schedule=lambda: schedule,
        edit_observation=lambda key, status: edits.append((key, status)),
    )
    executor.get_status()

    executor.finish_observation("mine")

    assert "skip" in observatory.calls
    assert edits == [("mine", "complete")]


@pytest.mark.parametrize(("frame_type", "has_work"), [("LIGHT", False), ("DARK", True)])
def test_a_finished_observation_leaves_only_its_darks_to_take(frame_type: str, has_work: bool) -> None:
    """Pictures of the sky it is short of do not turn Start on."""
    observation = SimpleNamespace(
        status="complete",
        reason="",
        plan=SimpleNamespace(exposures=[SimpleNamespace(frame_type=frame_type)]),
        remaining=SimpleNamespace(exposures=[SimpleNamespace(frames_taken=3, frames_planned=10)]),
    )

    assert _frames_left(observation) is has_work


def test_a_later_target_is_finished_without_ending_the_running_one() -> None:
    """The library takes it out of the night; nothing is skipped."""
    observatory = _Observatory()
    schedule = _schedule()
    schedule.observations[0].id = "mine"
    executor = _executor(observatory)
    edits: list[tuple[str, str]] = []
    executor._plan_service = SimpleNamespace(
        current_schedule=lambda: schedule,
        edit_observation=lambda key, status: edits.append((key, status)),
    )
    executor.get_status()

    executor.finish_observation("another")

    assert "skip" not in observatory.calls
    assert edits == [("another", "complete")]


@pytest.mark.parametrize(
    ("method", "params", "is_refused"),
    [
        ("plan:add_to_tonight", {"observation_id": "other"}, False),
        ("plan:edit_schedule", {"schedule_id": "tonight", "observation_ids": []}, False),
        ("plan:edit_observation", {"observation_id": "mine"}, False),
        ("plan:arrange_schedule", {}, True),
        ("plan:current_schedule", {}, False),
    ],
)
def test_a_session_refuses_only_arranging_tonight(
    method: str, params: dict[str, Any], is_refused: bool
) -> None:
    """The library refuses the changes a running night cannot take."""
    executor = _executor(_Observatory())
    executor.get_status()
    if is_refused:
        with pytest.raises(ConflictError, match="tonight's plan cannot change"):
            executor.refuse_if_locked(method, params)
    else:
        executor.refuse_if_locked(method, params)


@pytest.mark.parametrize(("state", "is_sent"), [("running", True), ("pausing", False), ("paused", False)])
def test_a_change_is_sent_to_a_running_night_only(state: str, is_sent: bool) -> None:
    """A paused one gets it with Resume, which a send would press."""
    observatory = _Observatory(state=state)
    executor = _executor(observatory)
    executor.get_status()
    observatory.calls.clear()

    executor.send_change()
    if executor._send_thread is not None:
        executor._send_thread.join(timeout=10)

    assert ("start" in observatory.calls) == is_sent


def test_a_change_made_while_one_is_being_sent_is_sent_after_it() -> None:
    """The click is answered at once, and no two sends run together."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor._plan_service = SimpleNamespace(current_schedule=_schedule, note_sent=lambda: None)
    executor.get_status()
    release, sending = threading.Event(), threading.Event()
    sends: list[str] = []

    def slow_start(schedule: Any) -> Any:
        """Hold the first send until let go.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted run.
        """
        sends.append("start")
        sending.set()
        release.wait(timeout=10)
        return SimpleNamespace(outcome="ran", reason="")

    observatory.start = slow_start
    executor.send_change()
    assert sending.wait(timeout=10)
    executor.send_change()
    executor.send_change()
    assert sends == ["start"]
    release.set()
    executor._send_thread.join(timeout=10)

    assert sends == ["start", "start"]


def test_the_session_adds_up_tonight() -> None:
    """Both apps read the same totals from the session."""
    schedule = _schedule()
    schedule.observations[0].plan = SimpleNamespace(exposures=[object()], exposure_s=600.0)
    schedule.observations[0].remaining = SimpleNamespace(time_s=420.0, exposures=[])
    schedule.observations[0].light_left_s = 420.0
    executor = _executor(_Observatory())
    executor._plan_service = SimpleNamespace(current_schedule=lambda: schedule)
    state = executor.get_status()
    assert (state["night_exposure_s"], state["night_left_s"], state["night_setup_s"]) == (600.0, 420.0, 0.0)
    assert state["night_ends_at"]


def test_the_night_totals_leave_out_what_the_night_left_behind() -> None:
    """A skipped or given up target adds no time; a finished one neither."""

    def item(status: str, reason: str, left_s: float) -> SimpleNamespace:
        """Make one observation with time left.

        Returns
        -------
        observation : `SimpleNamespace`
            The parts that the totals read.
        """
        return SimpleNamespace(
            target_id=reason or status,
            status=status,
            reason=reason,
            plan=SimpleNamespace(exposures=[object()], exposure_s=100.0),
            remaining=SimpleNamespace(time_s=left_s),
            light_left_s=left_s,
            light_frames=8,
            light_frames_taken=8 if status == "complete" else 1,
        )

    executor = SimpleNamespace(
        _schedule_read=(0.0, datetime.now(UTC)),
    )
    observations = [
        item("planned", "", 60.0),
        item("incomplete", "Alignment failure", 0.0),
        item("complete", "", 0.0),
        item("incomplete", "Skipped", 0.0),
    ]

    totals = TargetImagingExecutor._night_totals(executor, SessionState(state="running"), observations)

    assert totals["night_left_s"] == pytest.approx(60.0)


@pytest.mark.parametrize(
    ("step", "guiding_state", "label"),
    [
        ("guiding", "calibrating", "Calibrating"),
        ("guiding", "settling", "Starting guiding"),
        ("imaging", "settling", "Taking pictures"),
        ("dithering", "settling", "Dithering"),
        ("parking", None, "Parking"),
        (None, None, None),
    ],
)
def test_the_session_words_the_step_for_every_app(
    step: str | None, guiding_state: str | None, label: str | None
) -> None:
    """The laptop and the phone show the same words."""
    assert step_label(step, guiding_state, is_parking=False) == label
    assert step_label(step, guiding_state, is_parking=True) == "Parking"


@pytest.mark.parametrize(
    ("step", "camera", "guiding_state", "dra", "waits"),
    [
        # The night of 2026-12-29: RA stood still and Ekos held the pictures.
        ("imaging", "Idle", "guiding", 1280.6, True),
        ("imaging", "Exposing (3s)", "guiding", 1280.6, False),
        # Between two pictures of a good run.
        ("imaging", "Idle", "guiding", 0.7, False),
        ("imaging", "Idle", "lost", 0.7, True),
        ("aligning", "Idle", "guiding", 1280.6, False),
    ],
)
def test_held_pictures_are_told_from_the_gap_between_two(
    step: str, camera: str, guiding_state: str, dra: float, waits: bool
) -> None:
    """The card does not say "Taking pictures" while none is taken."""
    telescope = {
        "camera_status": camera,
        "guiding_state": guiding_state,
        "guiding_history": [{"dra": 0.4, "ddec": -0.2}, {"dra": dra, "ddec": -0.3}],
    }
    assert waits_for_guiding(step, telescope) is waits
    assert waits_for_guiding("imaging", {"camera_status": "Idle"}) is False


def test_no_time_is_left_while_the_mount_parks() -> None:
    """No setup time is added for a target whose count is not in yet."""
    observation = SimpleNamespace(
        target_id="M 81",
        status="running",
        reason="",
        plan=SimpleNamespace(exposures=[object()], exposure_s=240.0),
        remaining=SimpleNamespace(time_s=30.0),
    )
    executor = SimpleNamespace(
        _schedule=SimpleNamespace(
            night_events=[SimpleNamespace(kind="setup", state="next", duration_s=240.0, end_utc=None)]
        ),
        _schedule_read=(0.0, datetime.now(UTC)),
    )
    state = SessionState(state="running", step="parking")

    totals = TargetImagingExecutor._night_totals(executor, state, [observation])

    assert totals["night_left_s"] == pytest.approx(0.0)
    assert totals["night_ends_at"] is None


@pytest.mark.parametrize(
    ("events", "waits"),
    [
        ([("gap", "running")], True),
        ([("gap", "next"), ("target", "running")], False),
        ([], False),
    ],
)
def test_a_wait_for_a_set_time_is_read_from_the_nights_layout(
    events: list[tuple[str, str]], waits: bool
) -> None:
    """Only a gap that is under way."""
    app = _executor(_Observatory())
    app._schedule = SimpleNamespace(
        night_events=[SimpleNamespace(kind=kind, state=state) for kind, state in events]
    )

    assert app.waits_for_time() is waits


@pytest.mark.parametrize(
    ("state", "step", "is_parking", "unasked"),
    [
        ("running", "parking", False, True),
        ("stopping", "parking", False, False),
        ("running", "parking", True, False),
        ("running", "waiting", False, False),
    ],
    ids=["every target given up", "Ekos closes", "a park of yours", "another step"],
)
def test_parking_that_nobody_asked_for_is_told_apart(
    state: str, step: str, is_parking: bool, unasked: bool
) -> None:
    """Only an end that is under way counts as one."""
    app = _executor(_Observatory())
    app._has_read, app._is_parking = True, is_parking
    app._publish = lambda: {"state": state, "step": step}

    assert app.reads_unasked_park() is unasked


def test_the_darks_are_downloaded_from_their_own_folder() -> None:
    """While the session takes them, not from the last target's folder."""
    reported = SessionState(target_name="Calibration")
    executor = SimpleNamespace(_library=SimpleNamespace(reported=reported), _calibration_folder="Dark")
    assert TargetImagingExecutor.dark_folder(executor) == "Dark"

    # The frames being taken name the folder, and it is kept through a pause.
    for name, folder in (("Flat L", "Flat"), ("Bias", "Bias"), ("Dark", "Dark"), ("Flat SPEC", "Flat")):
        exposure = SessionExposure(filter=name, exposure_s=1.0, frames_taken=0, frames_planned=2)
        executor._library.reported = reported.model_copy(update={"exposure": exposure})
        assert TargetImagingExecutor.dark_folder(executor) == folder
        executor._library.reported = reported
        assert TargetImagingExecutor.dark_folder(executor) == folder

    executor._library.reported = SessionState(target_name="M 27")
    assert TargetImagingExecutor.dark_folder(executor) is None


def test_darks_left_keep_start_on_and_a_later_day_keeps_the_schedule() -> None:
    """Darks left are still work, and keep the schedule a day later."""
    row = SimpleNamespace(frames_taken=0, frames_planned=10)
    observation = SimpleNamespace(
        status="complete",
        reason="",
        plan=SimpleNamespace(exposures=[object()]),
        remaining=SimpleNamespace(exposures=[row]),
    )
    assert _frames_left(observation)
    row.frames_taken = 10
    assert not _frames_left(observation)

    earlier = object()
    executor = SimpleNamespace(
        _plan_service=SimpleNamespace(current_schedule=lambda: None, last_schedule=lambda: earlier),
        _library=SimpleNamespace(dark_folder_wanted=True),
    )
    assert TargetImagingExecutor._session_schedule(executor) is earlier


@pytest.mark.parametrize(("state", "can_start"), [("idle", True), ("offline", False)])
def test_start_is_offered_while_only_the_devices_are_disconnected(state: str, can_start: bool) -> None:
    """Ekos closed at the end of a night; the computer itself answers."""
    executor = _executor(_Observatory(state), telescope_service=_telescope("Disconnected"))

    shown = executor.get_status()

    assert (shown["state"], shown["can"]["start"]) == (state, can_start)


def test_a_telescope_another_program_runs_is_no_message() -> None:
    """The buttons say it; just after a start it is only not known yet."""
    telescope = SimpleNamespace(status={"connection_status": "Disconnected"})
    telescope.get_last_status = lambda: telescope.status
    observatory = _Observatory("idle")
    observatory.get_status = lambda *, parts: (
        SimpleNamespace(safety=_policy("MONITORING"))
        if parts == ["safety"]
        else _Observatory.get_status(observatory, parts=parts)
    )
    executor = _executor(observatory, telescope_service=telescope)

    assert executor.get_status()["message"] is None
    with pytest.raises(PermissionDeniedError, match="Checking"):
        executor.skip_target()

    telescope.status = {"connection_status": "Connected"}
    assert executor.get_status()["message"] is None


def test_only_darks_left_take_only_their_time() -> None:
    """A finished target adds nothing, and darks need no move."""
    row = SimpleNamespace(frames_taken=5, frames_planned=5)
    done = SimpleNamespace(
        target_id="M 81",
        status="complete",
        reason="",
        plan=SimpleNamespace(exposures=[SimpleNamespace(frame_type="LIGHT")], exposure_s=300.0),
        remaining=SimpleNamespace(time_s=0.0, exposures=[row]),
    )
    owing = SimpleNamespace(
        target_id="M 13",
        status="complete",
        reason="",
        plan=SimpleNamespace(exposures=[SimpleNamespace(frame_type="DARK")], exposure_s=30.0),
        remaining=SimpleNamespace(time_s=30.0, exposures=[SimpleNamespace(frames_taken=0, frames_planned=1)]),
    )
    executor = SimpleNamespace(
        _schedule=SimpleNamespace(night_darks=[SimpleNamespace(exposure_s=30.0, count=1, frames_taken=0)]),
        _schedule_read=(0.0, datetime.now(UTC)),
    )

    totals = TargetImagingExecutor._night_totals(executor, SessionState(state="running"), [done, owing])

    assert (totals["night_left_s"], totals["night_setup_s"]) == (30.0, 0.0)


@pytest.mark.parametrize("step", ["imaging", "parking"])
def test_next_target_is_off_while_the_telescope_parks(step: str) -> None:
    """There is no target to leave."""
    observatory = _Observatory()
    read = observatory.get_status

    def get_status(*, parts: list[str]) -> Any:
        """Answer with the step of this case.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        status = read(parts=parts)
        if parts == ["session"]:
            status.session.step = step
        return status

    observatory.get_status = get_status
    can = _executor(observatory).get_status()["can"]

    assert can["skip"] is (step == "imaging")


def test_a_move_is_called_slewing() -> None:
    """The word every screen shows."""
    assert step_label("moving", None, is_parking=False) == "Slewing"


def test_a_start_with_only_darks_left_shows_the_darks_at_once() -> None:
    """No target of the schedule is named while the darks are being started."""
    observatory = _Observatory("idle")
    release = threading.Event()

    def run(schedule: Any) -> Any:
        """Wait before answering.

        Returns
        -------
        result : `SimpleNamespace`
            A run that ended.
        """
        release.wait(timeout=5.0)
        return SimpleNamespace(outcome="ran", reason="")

    observatory.start = run
    owing = SimpleNamespace(
        target_id="M 13",
        status="complete",
        reason="",
        plan=SimpleNamespace(exposures=[SimpleNamespace(frame_type="DARK")], exposure_s=30.0),
        remaining=SimpleNamespace(time_s=30.0, exposures=[SimpleNamespace(frames_taken=0, frames_planned=1)]),
    )
    executor = _executor(observatory)
    executor._library._is_own_run = True
    executor._library._thread = threading.Thread(target=run, args=(None,))
    executor._library._thread.start()
    executor._library._has_ended = False

    state = executor._library.read([owing], {})
    release.set()

    assert (state.target_name, state.target_id, state.step) == ("Calibration", None, "waiting")


@pytest.mark.parametrize(("phase", "message"), [("idle", "The darks were not taken.")])
def test_what_became_of_the_darks_reaches_the_screen(phase: str, message: str) -> None:
    """The library's sentence is passed on as it is."""
    observatory = _Observatory(phase)
    read = observatory.get_status

    def get_status(*, parts: list[str]) -> Any:
        """Answer with the message of this case.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        status = read(parts=parts)
        if parts == ["session"]:
            status.session.message = message
        return status

    observatory.get_status = get_status

    assert _executor(observatory).get_status()["message"] == message


def test_a_dither_counts_as_taking_pictures_for_all_but_the_label() -> None:
    """A pause stays on offer, and no setup time is taken from it."""
    assert _picture_step("dithering") == "imaging"
    assert _picture_step("aligning") == "aligning"
    night = SimpleNamespace(_reported_going=True, _reported=SimpleNamespace(step="dithering"))
    assert _LibraryRun.can_pause.fget(night)


def test_a_plan_change_during_a_read_leaves_the_read_its_time() -> None:
    """The plan is read again next time, and this answer is still whole."""
    executor = _executor(_Observatory())
    read = executor._session_schedule

    def changed_meanwhile() -> Any:
        """Read the schedule while another thread reports a change.

        Returns
        -------
        schedule : `object`
            The schedule.
        """
        executor.note_plan_changed()
        return read()

    executor._session_schedule = changed_meanwhile

    executor.get_status()

    assert isinstance(executor._schedule_read[0], float)
    assert executor._read_at is None


@pytest.mark.parametrize(("state", "is_going"), [("running", True), ("paused", True), ("idle", False)])
def test_a_session_is_going_while_it_runs_or_is_paused(state: str, is_going: bool) -> None:
    """The nightly refresh waits for it."""
    executor = _executor(_Observatory(state))
    executor.get_status()

    assert executor.is_session_going() is is_going


def test_from_the_press_of_start_the_session_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """While the plan is read and sent, not idle or offline; no second send."""
    monkeypatch.setattr(target_imaging_executor, "START_WAIT_SECONDS", 0.05)
    observatory = _Observatory("done")
    release = threading.Event()
    seen: list[str] = []

    def run(schedule: Any) -> Any:
        """Stay busy, as while Ekos connects.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted night.
        """
        observatory._call("start")
        release.wait(timeout=5.0)
        observatory.state = "running"
        return SimpleNamespace(outcome="ran", reason="")

    observatory.start = run
    executor = _executor(observatory, telescope_service=_telescope("Disconnected"))
    read = executor._session_schedule

    def slow_read() -> Any:
        """Look at the state while the plan is being read.

        Returns
        -------
        schedule : `SimpleNamespace`
            Tonight's schedule.
        """
        if executor._library.is_starting and not seen:
            seen.append(executor._publish()["state"])
        return read()

    monkeypatch.setattr(executor, "_session_schedule", slow_read)

    first = executor.begin_imaging()
    second = executor.begin_imaging()
    release.set()
    executor._library._thread.join(timeout=5.0)

    assert seen == ["running"]
    assert (first["state"], first["can"]["start"]) == ("running", False)
    assert second["state"] == "running"
    assert observatory.calls.count("start") == 1
    assert executor.get_status()["state"] == "running"


def test_every_locked_library_path_exists() -> None:
    """A name that is gone would leave the call open during a session."""
    observatory = Observatory(AppConfiguration())
    for path in session_rules._LOCKED_LIBRARY_PATHS:
        found: Any = SimpleNamespace(observatory=observatory)
        for name in path.split("."):
            found = getattr(found, name, None)
        assert callable(found), path


def test_the_time_left_ends_where_the_last_event_of_the_schedule_ends() -> None:
    """Setups and waits are in it, the spare darkness is not."""
    now = datetime.now(UTC)

    def event(kind: str, minutes: float) -> SimpleNamespace:
        """Make an event of the night that ends after some minutes.

        Returns
        -------
        event : `SimpleNamespace`
            The parts that the totals read.
        """
        return SimpleNamespace(
            kind=kind, state="next", duration_s=None, end_utc=now + timedelta(minutes=minutes)
        )

    schedule = _schedule()
    schedule.observations[0].plan = SimpleNamespace(exposures=[object()], exposure_s=600.0)
    schedule.observations[0].remaining = SimpleNamespace(time_s=420.0, exposures=[])
    schedule.observations[0].light_left_s = 420.0
    schedule.night_events = [event("setup", 9), event("gap", 18), event("target", 51), event("dark", 500)]
    executor = _executor(_Observatory())
    executor._plan_service = SimpleNamespace(current_schedule=lambda: schedule)

    state = executor.get_status()

    assert state["night_left_s"] == pytest.approx(51 * 60, abs=5)
    ends = datetime.fromisoformat(state["night_ends_at"])
    assert abs((ends - schedule.night_events[2].end_utc).total_seconds()) < 2


class _Starting(_Observatory):
    """A telescope that takes a while to take the first job."""

    def __init__(self) -> None:
        """Start idle, with nothing read of a night."""
        super().__init__("idle")
        self.step: str | None = None
        self.target: str | None = None
        self.taken = 0

    def get_status(self, *, parts: list[str]) -> Any:
        """Answer as Ekos does while it loads and starts a schedule.

        Returns
        -------
        status : `SimpleNamespace`
            The part asked for.
        """
        if parts == ["safety"]:
            return SimpleNamespace(safety=_policy())
        exposure = SimpleNamespace(filter="SPEC", exposure_s=15.0, frames_taken=self.taken, frames_planned=3)
        session = SimpleNamespace(
            state=self.state,
            target_id=self.target,
            target_name=self.target,
            step=self.step,
            exposure=None if self.target is None else exposure,
            remaining_s=None,
            next_target_name=None,
            message="",
            since="2026-12-24T03:00:00+00:00",
        )
        return SimpleNamespace(session=session)


def test_until_the_first_job_is_taken_the_session_says_one_thing() -> None:
    """What Ekos still shows of the last night does not reach the screens."""
    observatory = _Starting()
    executor = _executor(observatory)
    executor.begin_imaging()
    seen = []
    for state, step, target in (
        ("running", "waiting", None),
        ("running", "imaging", "M 81"),
        ("idle", None, None),
    ):
        observatory.state, observatory.step, observatory.target = state, step, target
        answer = executor.get_status()
        seen.append((answer["state"], answer["step"], answer["target_name"], answer["can"]))
    assert seen[0] == seen[1]
    assert seen[0][:3] == ("running", "waiting", "M 81")
    assert not seen[0][3]["pause"] and not seen[0][3]["skip"] and seen[0][3]["stop"]

    observatory.state, observatory.step, observatory.target = "running", "moving", "M 81"
    moving = executor.get_status()

    assert (moving["step"], moving["can"]["skip"]) == ("moving", True)


def test_a_call_that_still_watches_the_night_does_not_hold_next_target_off() -> None:
    """The night was sent once it waits on a target."""
    observatory = _Starting()
    observatory.state, observatory.step, observatory.target = "running", "waiting", "M 81"
    executor = _executor(observatory)
    watching = threading.Event()
    run = executor._library
    run._thread = threading.Thread(target=watching.wait, args=(10,), daemon=True)
    run._has_ended, run._is_taking = False, True
    run._thread.start()

    state = executor.get_status()
    watching.set()

    assert state["can"]["skip"]


def test_a_filter_has_one_short_name_in_both_sources() -> None:
    """A run worked out by the app names a filter as Ekos does."""
    row = SimpleNamespace(filter=FilterType.SPEC, exposure_s=15.0, frames_taken=0, frames_planned=3)

    assert target_imaging_executor._exposure(row).filter == "SPEC"


def test_a_command_that_is_not_offered_is_refused() -> None:
    """A pause while the telescope waits, from either way, reaches nothing."""
    observatory = _Starting()
    observatory.state, observatory.step, observatory.target = "running", "waiting", "M 81"
    executor = _executor(observatory)
    executor._library.refresh()

    with pytest.raises(ConflictError, match="only be paused"):
        executor.pause_imaging()
    with pytest.raises(ConflictError, match="only be paused"):
        executor.refuse_if_locked("library:call", {"library": "wayfinder", "path": "observatory.pause"})

    assert "pause" not in observatory.calls


def test_start_takes_a_planned_pause_back() -> None:
    """A night that is still pausing goes on."""
    observatory = _Starting()
    observatory.state, observatory.step, observatory.target = "pausing", "imaging", "M 81"
    executor = _executor(observatory)
    executor._library.refresh()
    assert executor.get_status()["can"]["start"]

    executor.begin_imaging()

    assert observatory.calls.count("start") == 1
    assert not executor._library._is_taking


def test_a_moved_start_time_is_announced_once_a_minute_at_most(monkeypatch: pytest.MonkeyPatch) -> None:
    """While nothing runs, both apps read the plan again when times move."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(plan_service.time, "monotonic", lambda: clock["now"])
    events: list[tuple[str, Any]] = []
    sockets = SimpleNamespace(broadcast_ui_event_sync=lambda name, payload: events.append((name, payload)))
    service = plan_service.PlanService(SimpleNamespace(), sockets)
    start = datetime(2026, 12, 26, 5, 0, tzinfo=UTC)

    def schedule(seconds: float, left_s: float = 60.0) -> SimpleNamespace:
        """Make tonight's schedule with one start moved by some seconds.

        Returns
        -------
        schedule : `SimpleNamespace`
            The parts that are read.
        """
        item = SimpleNamespace(
            id="a", light_left_s=left_s, expected_start_utc=start + timedelta(seconds=seconds)
        )
        return SimpleNamespace(id="s1", revision=3, observations=[item])

    for later_s, moved_s in ((0, 0), (90, 30), (90, 90), (100, 200), (200, 200), (600, 200)):
        clock["now"] = 1000.0 + later_s
        service.announce_moved_times(schedule(moved_s))
    service.announce_moved_times(schedule(900, left_s=0.0))

    assert events == [("plan:changed", {"schedule_id": "s1", "revision": 3, "changed": ["times"]})] * 2


@pytest.mark.parametrize(
    ("ends_in_h", "starts_in_h", "darks_left", "offered"),
    [(1, 0.5, 0, True), (1, 2.0, 0, False), (-1, -2.0, 0, False), (-1, -2.0, 3, True)],
    ids=["in time", "too late", "past dawn", "darks left"],
)
def test_start_is_offered_only_while_something_can_be_taken(
    ends_in_h: float, starts_in_h: float, darks_left: int, offered: bool
) -> None:
    """The button and the refusal of a start agree."""
    now = datetime.now(UTC)
    schedule = _schedule()
    schedule.dark_ends_utc = now + timedelta(hours=ends_in_h)
    schedule.observations[0].expected_start_utc = now + timedelta(hours=starts_in_h)
    schedule.night_darks = [SimpleNamespace(count=darks_left, frames_taken=0, exposure_s=60.0)]
    executor = _executor(_Observatory("idle"))
    executor._plan_service = SimpleNamespace(current_schedule=lambda: schedule)

    assert executor.get_status()["can"]["start"] is offered


def _day_schedule(problem: str | None) -> Any:
    """Make tonight's schedule as read while the Sun is up.

    Returns
    -------
    schedule : `SimpleNamespace`
        One observation left, the dark hours ahead.
    """
    now = datetime.now(UTC)
    schedule = _schedule()
    schedule.sunset_utc = now + timedelta(hours=3)
    schedule.sunrise_utc = now + timedelta(hours=15)
    schedule.dark_ends_utc = now + timedelta(hours=14)
    schedule.observations[0].problem_kind = problem
    return schedule


@pytest.mark.parametrize(("problem", "near"), [(None, []), ("near_sun", ["M 81"])], ids=["day", "near sun"])
def test_the_session_says_what_a_start_has_to_confirm(problem: str | None, near: list[str]) -> None:
    """Both apps ask once, before they send."""
    executor = _executor(_Observatory("idle"))
    executor._plan_service = SimpleNamespace(current_schedule=lambda: _day_schedule(problem))

    state = executor.get_status()

    assert state["can"]["start"]
    assert (state["start_needs_daylight"], state["start_needs_solar_filter"], state["start_near_sun"]) == (
        True,
        bool(near),
        near,
    )


def test_the_confirmations_reach_the_library() -> None:
    """Only those given are passed on."""
    observatory = _Observatory("idle")
    given: list[dict[str, bool]] = []
    observatory.start = lambda schedule, **leaves: (
        given.append(leaves) or SimpleNamespace(outcome="ran", reason="")
    )
    executor = _executor(observatory)
    executor.begin_imaging(in_daylight=True)
    executor._library._thread.join(timeout=5.0)

    assert given == [{"in_daylight": True}]


@pytest.mark.parametrize(
    ("state", "confirmed", "asks"),
    [("pausing", set(), False), ("paused", set(), True), ("paused", {"in_daylight"}, False)],
    ids=["a planned pause", "paused", "confirmed before"],
)
def test_resume_asks_only_when_the_mount_will_move(state: str, confirmed: set[str], asks: bool) -> None:
    """Taking back a planned pause moves nothing."""
    executor = _executor(_Observatory(state))
    executor._plan_service = SimpleNamespace(current_schedule=lambda: _day_schedule("near_sun"))
    executor._confirmed = frozenset(confirmed)

    answer = executor.get_status()

    assert answer["start_needs_daylight"] is asks
    assert answer["start_needs_solar_filter"] is (state == "paused")


def test_next_target_waits_for_a_change_that_is_being_sent() -> None:
    """A target added just before it is not left out of the night."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor._plan_service = SimpleNamespace(current_schedule=_schedule, note_sent=lambda: None)
    executor.get_status()
    release, sending = threading.Event(), threading.Event()
    order: list[str] = []

    def slow_start(schedule: Any) -> Any:
        """Hold the send until let go.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted run.
        """
        sending.set()
        release.wait(timeout=10)
        order.append("sent")
        return SimpleNamespace(outcome="ran", reason="")

    observatory.start = slow_start
    observatory.skip = lambda: order.append("skipped")
    executor.send_change()
    assert sending.wait(timeout=10)
    threading.Timer(0.2, release.set).start()

    executor.skip_target()

    assert order == ["sent", "skipped"]
