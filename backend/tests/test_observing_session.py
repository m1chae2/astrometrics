"""Purpose: Test the rules of an observing session.

Description: Each state allows its buttons, a running session refuses every
other command of the telescope and the camera, Park and Stop always act, and
the state is read again after a restart. A stand-in observatory takes the
library's place.
"""

import contextlib
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import ConflictError, HardwareError, PermissionDeniedError
from astrometricslib.jobs import registered_job
from backend.services.observatory import target_imaging_executor
from backend.services.observatory.session_rules import (
    SessionState,
    is_locked_command,
    session_actions,
    session_phase,
    step_label,
)
from backend.services.observatory.setup_clock import SetupClock
from backend.services.observatory.target_imaging_executor import (
    TargetImagingExecutor,
    _frames_left,
    _LibraryRun,
    _picture_step,
)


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

    def run(self, package: Any) -> Any:
        """Accept a plan and return at once.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted run.
        """
        self._call("run")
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


def _package() -> Any:
    """Build tonight's package with one observation left.

    Returns
    -------
    package : `SimpleNamespace`
        The package.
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
    plan_service = SimpleNamespace(current_package=_package)
    return TargetImagingExecutor(SimpleNamespace(observatory=observatory), plan_service, **services)


@pytest.mark.parametrize(
    ("phase", "expected"),
    [
        ("idle", {"start", "park"}),
        ("done", {"start", "park"}),
        ("running", {"pause", "skip", "stop", "park"}),
        ("pausing", {"skip", "stop", "park"}),
        ("paused", {"start", "stop", "park"}),
        ("stopping", {"park"}),
        ("offline", {"park"}),
    ],
)
def test_each_state_allows_its_buttons(phase: str, expected: set[str]) -> None:
    """The backend says which buttons both apps offer."""
    can = session_actions(phase, is_going=False, has_work=True, can_command=True, can_skip=True)
    assert {name for name, is_on in can.model_dump().items() if is_on} == expected
    none = session_actions(phase, is_going=False, has_work=True, can_command=False, can_skip=True)
    assert not any(none.model_dump().values())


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
    """A library with no report is answered from the run and the package."""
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
        ("library:call", {"library": "wayfinder", "path": "observatory.mount.slew"}),
    ],
)
def test_a_running_session_refuses_a_command(method: str, params: dict[str, Any]) -> None:
    """Commands of the telescope and camera are refused in one sentence."""
    executor = _executor(_Observatory())
    executor.get_status()
    with pytest.raises(ConflictError, match="only Park and Stop") as refusal:
        executor.refuse_if_locked(method, params)
    assert refusal.value.details == {"sessionLocked": True}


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
    assert state["targetName"] == "Bode's Galaxy"
    assert state["exposure"] == {"filter": "L", "exposureS": 60.0, "framesTaken": 3, "framesPlanned": 10}
    assert (state["remainingS"], state["nextTargetName"], state["step"]) == (420.0, "M 13", "imaging")
    assert state["controlsLocked"]
    assert state["can"] == {"start": False, "pause": True, "skip": True, "stop": True, "park": True}
    assert sent == [state]


def test_a_restart_reads_the_state_again() -> None:
    """A new service finds the session that runs on the telescope computer."""
    observatory = _Observatory("paused")
    state = _executor(observatory).get_status()
    assert (state["state"], state["targetId"], state["controlsLocked"]) == ("paused", "M 81", True)


def test_a_session_out_of_reach_stays_locked() -> None:
    """A computer that stops answering is offline, not finished."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    observatory.state = "offline"
    state = executor.get_status()
    assert (state["state"], state["controlsLocked"], state["can"]["park"]) == ("offline", True, True)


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


def test_a_run_of_the_app_itself_is_worked_out_here() -> None:
    """With no night on the telescope, the run and the package tell."""
    observatory = _Observatory("idle")
    release = threading.Event()
    observatory.run = lambda package: release.wait(5) and SimpleNamespace(outcome="ran", reason="")
    executor = _executor(observatory)
    executor._library._is_own_run = True
    executor._library._thread = threading.Thread(target=observatory.run, args=(None,))
    executor._library._thread.start()
    state = executor.get_status()
    release.set()
    assert (state["state"], state["targetId"], state["controlsLocked"]) == ("running", "M 81", True)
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

    def run(package: Any) -> Any:
        """Accept the plan and return.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted night.
        """
        observatory.state = "running"
        return SimpleNamespace(outcome="ran", reason="")

    observatory.run = run
    executor = _executor(observatory)
    state = executor.begin_imaging()
    executor._library._thread.join(timeout=5.0)
    assert (state["state"], state["controlsLocked"]) == ("running", True)
    assert executor.get_status()["state"] == "running"
    assert not executor.is_running()


@pytest.mark.parametrize("state", ["paused", "pausing", "stopping"])
def test_a_session_that_is_not_running_freely_stays_locked(state: str) -> None:
    """Going on does not align again, so nothing may move the telescope."""
    executor = _executor(_Observatory(state))
    assert executor.get_status()["controlsLocked"]
    with pytest.raises(ConflictError, match="only Park and Stop"):
        executor.refuse_if_locked("telescope:slew_target", {})


def test_a_paused_run_of_the_app_is_locked_at_once() -> None:
    """The lock holds from the moment the run call returns, until Stop."""
    observatory = _Observatory("idle")
    release = threading.Event()

    def run(package: Any) -> Any:
        """Wait for the pause.

        Returns
        -------
        result : `SimpleNamespace`
            A paused run.
        """
        with registered_job(job_type="observation_run", target_id="tonight"):
            release.wait(5)
        return SimpleNamespace(outcome="stopped", reason="")

    observatory.run = run
    observatory.pause = release.set
    executor = _executor(observatory)
    executor.get_status()
    executor.begin_imaging()
    executor.pause_imaging()
    executor._library._thread.join(timeout=5.0)
    assert executor.get_status()["state"] == "paused"
    with pytest.raises(ConflictError, match="paused"):
        executor.refuse_if_locked("telescope:unpark", {})
    executor.stop_imaging()
    executor.refuse_if_locked("telescope:unpark", {})


def _telescope(connection: str) -> Any:
    """Build a telescope service that was polled once.

    Returns
    -------
    telescope : `SimpleNamespace`
        With the given connection.
    """
    return SimpleNamespace(get_last_status=lambda: {"connectionStatus": connection})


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
    assert not executor.get_status()["controlsLocked"]


@pytest.mark.parametrize("after_job", [False, True])
def test_a_rejected_start_is_told_until_the_next_start(after_job: bool) -> None:
    """Every app reads why a start was refused, before or after the job."""
    observatory = _Observatory("idle")
    sent: list[dict[str, Any]] = []
    release = threading.Event()

    def reject(package: Any) -> Any:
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

    observatory.run = reject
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
    del observatory.run
    executor.begin_imaging()
    assert (sent[-1]["failed"], sent[-1]["message"]) == (False, None)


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


@pytest.mark.parametrize(
    ("method", "params", "is_refused"),
    [
        ("plan:add_to_tonight", {"observation_id": "other"}, True),
        ("plan:edit_package", {"package_id": "tonight", "observation_ids": []}, True),
        ("plan:edit_observation", {"observation_id": "mine"}, True),
        ("plan:edit_observation", {"observation_id": "other"}, False),
        ("plan:current_package", {}, False),
    ],
)
def test_a_session_refuses_changes_of_tonight(method: str, params: dict[str, Any], is_refused: bool) -> None:
    """What the telescope was sent cannot be reordered, edited or added to."""
    package = _package()
    package.observations[0].id = "mine"
    executor = _executor(_Observatory())
    executor._plan_service = SimpleNamespace(current_package=lambda: package)
    executor.get_status()
    if is_refused:
        with pytest.raises(ConflictError, match="tonight's plan cannot change"):
            executor.refuse_if_locked(method, params)
    else:
        executor.refuse_if_locked(method, params)


def test_the_night_totals_count_the_measured_setup() -> None:
    """Once a target's setup was timed, the targets to come include it."""
    clock = SetupClock()
    assert clock.time_left_s(["M 81", "M 13"], 0.0) == pytest.approx(840.0)
    clock.observe("M 81", "moving", 0.0)
    clock.observe("M 81", "guiding", 60.0)
    clock.observe("M 81", "imaging", 100.0)
    clock.observe("M 81", "guiding", 130.0)
    assert clock.time_left_s(["M 81", "M 13"], 200.0) == pytest.approx(100.0)
    clock.observe("M 13", "moving", 200.0)
    assert clock.time_left_s(["M 13"], 230.0) == pytest.approx(70.0)


def test_the_session_adds_up_tonight() -> None:
    """Both apps read the same totals from the session."""
    package = _package()
    package.observations[0].plan = SimpleNamespace(exposures=[object()], exposure_s=600.0)
    package.observations[0].remaining = SimpleNamespace(time_s=420.0, exposures=[])
    executor = _executor(_Observatory())
    executor._plan_service = SimpleNamespace(current_package=lambda: package)
    state = executor.get_status()
    assert (state["nightExposureS"], state["nightLeftS"], state["nightSetupS"]) == (600.0, 420.0, 0.0)
    assert state["nightEndsAt"]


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
        )

    executor = SimpleNamespace(
        _setup_clock=SimpleNamespace(observe=lambda *a: None, time_left_s=lambda *a: None),
        _package_read=(0.0, datetime.now(UTC)),
    )
    observations = [
        item("planned", "", 60.0),
        item("incomplete", "Left out tonight: it was skipped.", 70.0),
        item("complete", "", 0.0),
        item("incomplete", "Skipped by you after 1 of 8 pictures.", 0.0),
    ]

    totals = TargetImagingExecutor._night_totals(executor, SessionState(state="running"), observations)

    assert totals["night_left_s"] == pytest.approx(60.0)


def test_the_setup_times_are_kept_for_the_next_night(tmp_path: Path) -> None:
    """The first target's longer time, with calibration, is known at once."""
    path = tmp_path / "setup.json"
    clock = SetupClock(path)
    clock.observe("M 27", "moving", 0.0)
    clock.observe("M 27", "imaging", 600.0)
    clock.observe("M 57", "moving", 1000.0)
    clock.observe("M 57", "imaging", 1100.0)

    later = SetupClock(path)

    assert later.time_left_s(["M 1", "M 2"], 0.0) == pytest.approx(700.0)


@pytest.mark.parametrize(
    ("step", "guiding_state", "label"),
    [
        ("guiding", "calibrating", "Calibrating"),
        ("guiding", "settling", "Starting guiding"),
        ("imaging", "settling", "Taking pictures"),
        ("dithering", "settling", "Dithering"),
        (None, None, None),
    ],
)
def test_the_session_words_the_step_for_every_app(
    step: str | None, guiding_state: str | None, label: str | None
) -> None:
    """The laptop and the phone show the same words."""
    assert step_label(step, guiding_state, is_parking=False) == label
    assert step_label(step, guiding_state, is_parking=True) == "Parking"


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
        _setup_clock=SimpleNamespace(observe=lambda *a: None, time_left_s=lambda ids, now: 240.0 * len(ids)),
        _package_read=(0.0, datetime.now(UTC)),
    )
    state = SessionState(state="running", step="parking")

    totals = TargetImagingExecutor._night_totals(executor, state, [observation])

    assert totals["night_left_s"] == pytest.approx(0.0)
    assert totals["night_ends_at"] is None


def test_the_darks_are_downloaded_from_their_own_folder() -> None:
    """While the session takes them, not from the last target's folder."""
    executor = SimpleNamespace(_library=SimpleNamespace(reported=SessionState(targetName="Darks")))
    assert TargetImagingExecutor.dark_folder(executor) == "Dark"

    executor._library.reported = SessionState(targetName="M 27")
    assert TargetImagingExecutor.dark_folder(executor) is None


def test_darks_left_keep_start_on_and_a_later_day_keeps_the_package() -> None:
    """Darks left are still work, and keep the package a day later."""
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
        _plan_service=SimpleNamespace(current_package=lambda: None, last_package=lambda: earlier),
        _library=SimpleNamespace(dark_folder_wanted=True),
    )
    assert TargetImagingExecutor._session_package(executor) is earlier


def test_nothing_is_said_about_command_until_the_telescope_answers() -> None:
    """Just after a start, "another program" is only not known yet."""
    telescope = SimpleNamespace(status={"connectionStatus": "Disconnected"})
    telescope.get_last_status = lambda: telescope.status
    observatory = _Observatory("idle")
    observatory.get_status = lambda *, parts: (
        SimpleNamespace(safety=_policy("MONITORING"))
        if parts == ["safety"]
        else _Observatory.get_status(observatory, parts=parts)
    )
    executor = _executor(observatory, telescope_service=telescope)

    assert executor.get_status()["message"] != "The telescope is run by another program."
    with pytest.raises(PermissionDeniedError, match="Checking"):
        executor.skip_target()

    telescope.status = {"connectionStatus": "Connected"}
    assert executor.get_status()["message"] == "The telescope is run by another program."


def test_observations_of_one_target_in_a_row_are_set_up_once() -> None:
    """They are one job; the same target later in the night has its own."""
    ids = ["M 57", "M 57", "M 57", "M 81", "M 57"]

    assert SetupClock().times_s(ids, 0.0) == [540.0, 0.0, 0.0, 300.0, 300.0]


def test_a_paused_target_keeps_its_start_and_its_setup() -> None:
    """A pause moves only the end."""
    observatory = _Observatory()
    executor = _executor(observatory)
    executor.get_status()
    before = executor._run_progress()

    observatory.state = "paused"
    executor.get_status()
    after = executor._run_progress()

    assert (after.target_id, after.began, after.is_running) == (before.target_id, before.began, True)
    assert after.setup_s(["M 81"]) == [0.0]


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
        _setup_clock=SetupClock(),
        _package=SimpleNamespace(night_darks=[SimpleNamespace(exposure_s=30.0, count=1, frames_taken=0)]),
        _package_read=(0.0, datetime.now(UTC)),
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
    """No target of the package is named while the darks are being started."""
    observatory = _Observatory("idle")
    release = threading.Event()

    def run(package: Any) -> Any:
        """Wait before answering.

        Returns
        -------
        result : `SimpleNamespace`
            A run that ended.
        """
        release.wait(timeout=5.0)
        return SimpleNamespace(outcome="ran", reason="")

    observatory.run = run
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

    assert (state.target_name, state.target_id, state.step) == ("Darks", None, "waiting")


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
    read = executor._session_package

    def changed_meanwhile() -> Any:
        """Read the package while another thread reports a change.

        Returns
        -------
        package : `object`
            The package.
        """
        executor.note_plan_changed()
        return read()

    executor._session_package = changed_meanwhile

    executor.get_status()

    assert isinstance(executor._package_read[0], float)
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

    def run(package: Any) -> Any:
        """Stay busy, as while Ekos connects.

        Returns
        -------
        result : `SimpleNamespace`
            An accepted night.
        """
        observatory._call("run")
        release.wait(timeout=5.0)
        observatory.state = "running"
        return SimpleNamespace(outcome="ran", reason="")

    observatory.run = run
    executor = _executor(observatory, telescope_service=_telescope("Disconnected"))
    read = executor._session_package

    def slow_read() -> Any:
        """Look at the state while the plan is being read.

        Returns
        -------
        package : `SimpleNamespace`
            Tonight's package.
        """
        if executor._library.is_starting and not seen:
            seen.append(executor._publish()["state"])
        return read()

    monkeypatch.setattr(executor, "_session_package", slow_read)

    first = executor.begin_imaging()
    second = executor.begin_imaging()
    release.set()
    executor._library._thread.join(timeout=5.0)

    assert seen == ["running"]
    assert (first["state"], first["can"]["start"]) == ("running", False)
    assert second["state"] == "running"
    assert observatory.calls.count("run") == 1
    assert executor.get_status()["state"] == "running"


def test_a_new_start_times_the_target_anew(monkeypatch: pytest.MonkeyPatch) -> None:
    """The time of the send before belongs to another job."""
    monkeypatch.setattr(target_imaging_executor, "START_WAIT_SECONDS", 0.05)
    executor = _executor(_Observatory("idle"))
    earlier = datetime.now(UTC) - timedelta(hours=1)
    executor._on_target = ("M 81", earlier)

    executor.begin_imaging()
    executor._library._thread.join(timeout=5.0)

    assert executor._on_target[1] > earlier


def test_a_target_that_waits_is_not_timed_until_it_sets_up() -> None:
    """Waiting for dark is neither time on the target nor setup."""
    observatory = _Observatory("running")
    steps = ["waiting"]
    answer = observatory.get_status

    def get_status(*, parts: list[str]) -> Any:
        """Report the step of the test.

        Returns
        -------
        status : `SimpleNamespace`
            The part.
        """
        status = answer(parts=parts)
        if parts == ["session"]:
            status.session.step = steps[-1]
        return status

    observatory.get_status = get_status
    executor = _executor(observatory)
    executor.get_status()
    assert executor._on_target == ("M 81", None)

    steps.append("moving")
    executor.get_status()
    began = executor._on_target[1]
    assert began is not None

    steps.append("waiting")
    executor.get_status()
    assert executor._on_target == ("M 81", began)

    clock = SetupClock()
    clock.observe("M 81", "waiting", 0.0)
    clock.observe("M 81", "moving", 7200.0)
    clock.observe("M 81", "imaging", 7500.0)
    assert clock.taken_s == pytest.approx(300.0)
