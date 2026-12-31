"""Purpose: Test connecting the devices after the telescope is switched on.

Description: `FakeTelescope` is `FakeEkos` with what tells one start of KStars
from the next, and an Ekos that may fail to get its devices. It keeps every
call it was sent, so a test can prove that nothing else was commanded.
`FakePhd2` has only the two calls that may be used, so any other one fails.
"""

import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from wayfindinglib.drivers.ekos import dark_files
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply, SshTransport
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import (
    ekos_auto_connect,
    ekos_session,
    guider_equipment,
    night_darks,
)
from wayfindinglib.observation.execution.test.test_ekos_session import FakeEkos, Rig, rig
from wayfindinglib.observatory.control import hardware_operations, observing_run

__all__ = ["rig"]

ALL_NEEDED = (*observing_run.RUN_CAPABILITIES, ObservatoryCapability.AUTOGUIDING)
"""What the app must command to connect the devices and PHD2."""

_READS = {"NameHasOwner", "GetId", "GetNameOwner", "Get", "getOption"}
"""Methods that only read."""


class FakeTelescope(FakeEkos):
    """An Ekos that was not started yet, on a computer just switched on."""

    def __init__(self) -> None:
        """Start with KStars open and nothing connected."""
        super().__init__()
        self.indi_status = 0
        self.ekos_status = 0
        self.bus_id = "boot1"
        self.kstars_name = ":1.20"
        self.devices_come = True
        """Whether the devices connect when they are asked to."""
        self.status_on_failure = 3
        self.ekos_log: list[str] = []
        self.calls: list[tuple[str, str]] = []
        """Every call, as the tool's name and the method."""
        self.clock: Callable[[], float] = time.time
        """The time of this computer."""
        self.clock_off_s = 0.0
        """How far the telescope computer's clock is from it."""

    def read_clock(self) -> float:
        """Give the time on the telescope computer.

        Returns
        -------
        time_s : `float`
            This computer's time plus the difference.
        """
        return self.clock() + self.clock_off_s

    def switch_on_again(self) -> None:
        """Be as after the telescope computer was switched off and on."""
        self.bus_id = "boot2"
        self.kstars_name = ":1.7"
        self.indi_status = self.ekos_status = 0

    def commands(self) -> list[str]:
        """Give the calls that are not reads.

        Returns
        -------
        commands : `list` [`str`]
            As ``Tool.method``.
        """
        return [
            f"{tool}.{method}"
            for tool, method in self.calls
            if method not in _READS and (tool, method) != ("Focus", "status")
        ]

    def _answer(self, call: Call) -> Reply:
        """Answer one call, and keep it.

        Returns
        -------
        reply : `Reply`
            The answer.
        """
        tool = call.path.rsplit("/", 1)[1]
        self.calls.append((tool, call.method))
        if call.method == "GetId":
            return Reply(ok=True, values=[self.bus_id])
        if call.method == "GetNameOwner":
            return Reply(ok=True, values=[self.kstars_name])
        if call.method == "Get" and call.arguments[1] == "logText" and tool == "Ekos":
            return Reply(ok=True, values=[{"type": "as", "data": list(self.ekos_log)}])
        if tool == "Ekos" and call.method in ("start", "connectDevices"):
            assert call.no_reply == (call.method == "connectDevices"), "Ekos answers only to start"
            self.log.append(f"Ekos.{call.method}")
            if self.devices_come:
                self.indi_status = self.ekos_status = 2
            else:
                self.ekos_status = self.status_on_failure
                self.ekos_log.insert(
                    0,
                    "2026-12-30T20:00:00 Unable to establish:\n+ ZWO CCD ASI533MM Pro\n"
                    "Please ensure the device is connected and powered on.",
                )
            return Reply(ok=True)
        return super()._answer(call)


class FakePhd2:
    """A PHD2 with only the calls that connecting may use."""

    def __init__(self) -> None:
        """Start open, with its equipment off."""
        self.app_state, self.stopping = "Stopped", False
        self.connected = False
        self.works = True
        self.reachable = True
        self.answers = True
        """Off for a forwarded port with no PHD2 behind it: it opens, and every
        call then fails."""
        self.asked: list[str] = []

    def __enter__(self) -> FakePhd2:
        """Give the session.

        Returns
        -------
        session : `FakePhd2`
            This one.
        """
        return self

    def __exit__(self, *_details: object) -> None:
        """Close nothing."""

    def open(self) -> FakePhd2:
        """Open a session.

        Returns
        -------
        session : `FakePhd2`
            This one.

        Raises
        ------
        OSError
            When PHD2 is set to be closed.
        """
        if not self.reachable:
            raise OSError("Connection refused")
        return self

    def get_connected(self) -> bool:
        """Say whether the equipment is connected.

        Returns
        -------
        connected : `bool`
            As set.

        Raises
        ------
        ExternalServiceError
            When it is set not to answer.
        """
        self.asked.append("get_connected")
        if not self.answers:
            raise ExternalServiceError("PHD2 closed the connection during get_connected.", report="status")
        return self.connected

    def set_connected(self, connected: bool = True, timeout_seconds: float = 120.0) -> None:
        """Connect the equipment.

        Raises
        ------
        ExternalServiceError
            When it is set to fail.
        """
        self.asked.append(f"set_connected({connected})")
        if not self.works:
            raise ExternalServiceError("PHD2 refused set_connected: no camera", report="status")
        if self.app_state != "Stopped":
            raise ExternalServiceError(
                "PHD2 refused set_connected: cannot connect equipment when capture is active", report="status"
            )
        self.connected = connected

    def get_app_state(self) -> str:
        """Give PHD2's state.

        Returns
        -------
        state : `str`
            As set. A stop takes effect at the second look, as PHD2 first
            finishes its exposure.
        """
        state = self.app_state
        if self.stopping:
            self.stopping, self.app_state = False, "Stopped"
        return state

    def stop_capture(self, timeout_seconds: float = 30.0) -> None:
        """Ask guiding to stop."""
        self.asked.append("stop_capture")
        self.stopping = True


class Scene:
    """A telescope just switched on, an app that may command it, and PHD2."""

    def __init__(self, rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put the fakes in the rig and stop the clock."""
        self.rig = rig
        self.ekos = FakeTelescope()
        rig.ekos = self.ekos
        self.phd2 = FakePhd2()
        self.now = 1_000_000.0
        self.connecting = 0
        monkeypatch.setattr(ekos_auto_connect, "time", SimpleNamespace(time=lambda: self.now))
        monkeypatch.setattr(ekos_session, "_CONNECT_TRIES", 2)
        self.ekos.clock = lambda: self.now
        self.restart_app()
        rig.allow(*ALL_NEEDED)

    def restart_app(self) -> None:
        """Start the app again: its memory is gone, its files are not."""
        self.observatory = self.rig.restart()
        context = self.observatory._context
        context.night_session.transport = self.ekos
        context.night_session.open_guider = self.phd2.open
        self.context = context

    def look(self) -> None:
        """Do what the app does every few seconds."""
        ekos_auto_connect.connect_after_start(self.context, on_connecting=self._note)

    def _note(self) -> None:
        """Count the tries that were announced."""
        self.connecting += 1

    def failure(self) -> HardwareError:
        """Look once, and expect the status of a try that failed.

        Returns
        -------
        error : `HardwareError`
            The status.
        """
        with pytest.raises(HardwareError) as caught:
            self.look()
        return caught.value


@pytest.fixture
def scene(rig: Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Scene:
    """Set up a scene with a data folder of its own.

    Returns
    -------
    scene : `Scene`
        The scene.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return Scene(rig, monkeypatch)


def test_it_connects_once_after_the_telescope_is_switched_on(scene: Scene) -> None:
    """Ekos is started, PHD2 gets its devices, and later looks send nothing."""
    scene.look()

    assert scene.ekos.commands() == ["Ekos.start"] + ["KStars.setOption"] * 4
    assert scene.ekos.indi_status == 2
    assert scene.phd2.asked == ["get_connected", "set_connected(True)"]
    assert scene.connecting == 2

    scene.ekos.calls.clear()
    scene.look()
    scene.now += 3600.0
    scene.look()

    assert scene.ekos.commands() == []
    assert len(scene.phd2.asked) == 2


def test_the_window_of_ekos_is_opened_first_when_it_is_not(scene: Scene) -> None:
    """Without the Ekos window, its menu entry is used once."""
    scene.ekos.missing = dict.fromkeys(("Scheduler", "Capture"), "No such object path")

    scene.look()

    assert scene.ekos.commands()[:2] == ["KStars.activateAction", "Ekos.start"]


def test_a_disconnect_of_yours_is_never_undone(scene: Scene) -> None:
    """Neither the devices nor PHD2 are connected again in this start."""
    scene.look()
    scene.ekos.indi_status = 0
    scene.phd2.connected = False
    scene.ekos.calls.clear()
    scene.phd2.asked.clear()

    for ekos_status in (2, 0):
        scene.ekos.ekos_status = ekos_status
        scene.now += 3600.0
        scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


def test_devices_connected_by_hand_are_left_as_they_are(scene: Scene) -> None:
    """Nothing is sent, and a later disconnect is not undone either."""
    scene.ekos.indi_status = scene.ekos.ekos_status = 2
    scene.look()
    scene.ekos.indi_status = scene.ekos.ekos_status = 0
    scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


def test_it_connects_again_after_the_telescope_was_switched_off(scene: Scene) -> None:
    """A new start of KStars begins afresh."""
    scene.look()
    scene.ekos.switch_on_again()
    scene.ekos.calls.clear()

    scene.look()

    assert scene.ekos.commands()[0] == "Ekos.start"


def test_a_restart_of_the_app_changes_nothing(scene: Scene) -> None:
    """With the devices connected, and after you disconnected them."""
    scene.look()
    scene.ekos.calls.clear()
    scene.phd2.asked.clear()

    scene.restart_app()
    scene.look()
    scene.ekos.indi_status = scene.ekos.ekos_status = 0
    scene.restart_app()
    scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


@pytest.mark.parametrize(
    "allowed",
    [(), (ObservatoryCapability.MOUNT_CONTROL,), (ObservatoryCapability.CAPTURE_ORCHESTRATION,)],
    ids=["safe mode", "mount only", "capture only"],
)
def test_it_sends_nothing_when_the_app_may_not_command(scene: Scene, allowed: tuple) -> None:
    """Safe Mode and monitor mode send no command to Ekos or PHD2."""
    scene.rig.allow(*allowed)

    scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


def test_a_connect_by_hand_in_safe_mode_is_still_noted(scene: Scene) -> None:
    """Allowing commands later does not undo your disconnect."""
    scene.rig.allow()
    scene.ekos.indi_status = scene.ekos.ekos_status = 2
    scene.look()
    scene.ekos.indi_status = scene.ekos.ekos_status = 0
    scene.rig.allow(*ALL_NEEDED)

    scene.look()

    assert scene.ekos.commands() == []


def _night(scene: Scene) -> None:
    """Run a night on the telescope."""
    scene.ekos.status = 2


def _start_at_work(scene: Scene) -> None:
    """Connect for a night that Start is about to send."""
    scene.context.night_session.connecting = True


def _ekos_in_use(scene: Scene) -> None:
    """Hold the lock of a caller that opens Ekos."""
    scene.context.night_session.ekos_lock.acquire()


def _stop_at_work(scene: Scene) -> None:
    """End a night."""
    scene.context.night_session.ending = True


def _focus(scene: Scene) -> None:
    """Have the telescope focus."""
    scene.context.night_session.focus_lock.acquire()


def _darks(scene: Scene) -> None:
    """Start darks alone."""
    scene.context.night_session.darks_starting = True


@pytest.mark.parametrize(
    "busy",
    [_night, _start_at_work, _ekos_in_use, _stop_at_work, _focus, _darks],
    ids=lambda item: item.__name__,
)
def test_it_waits_while_something_else_is_at_work(scene: Scene, busy: Callable[[Scene], None]) -> None:
    """A night, a Start, a Stop, a focus and darks all come first."""
    busy(scene)

    scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


def test_darks_that_wait_for_you_count_as_a_night(scene: Scene) -> None:
    """The marks on the telescope computer hold the connect back."""
    folder = night_darks.darks_folder(scene.context)
    scene.ekos.files[f"{folder}/{dark_files.HOLDING_NAME}"] = "send"
    scene.ekos.files[f"{folder}/{dark_files.WAITING_NAME}"] = "send"

    scene.look()

    assert scene.ekos.commands() == []


@pytest.mark.parametrize("ekos_status", [1, 2, 3])
def test_an_ekos_that_you_started_is_yours(scene: Scene, ekos_status: int) -> None:
    """Without a try of the app's own, a started Ekos is not touched."""
    scene.ekos.ekos_status = ekos_status

    scene.look()

    assert scene.ekos.commands() == []


def test_it_gives_up_after_its_tries_and_names_what_is_missing(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Four tries with longer pauses, then only the status, and no error."""
    mount = {"CONNECTION": {"elements": {"CONNECT": "Off"}}}
    diagnostics = SimpleNamespace(get_devices=lambda: ["Mount"], get_properties=lambda _name: mount)
    monkeypatch.setattr(type(scene.context), "indi_diagnostics", diagnostics)
    scene.ekos.devices_come = False

    with caplog.at_level(logging.DEBUG):
        error = scene.failure()
        assert (error.report, error.details["gave_up"]) == ("status", False)
        assert error.details["missing"] == ["ZWO CCD ASI533MM Pro", "Mount"]
        for pause_s in (30.0, 60.0, 120.0):
            scene.ekos.calls.clear()
            scene.now += pause_s - 1.0
            scene.failure()
            assert scene.ekos.commands() == []
            scene.now += 1.0
            error = scene.failure()
            # Ekos is not started a second time.
            assert scene.ekos.commands() == ["Ekos.connectDevices"]
        assert error.details["gave_up"] is True
        scene.ekos.calls.clear()
        scene.now += 3600.0
        scene.restart_app()
        assert scene.failure().details["gave_up"] is True

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_devices_that_come_late_end_the_status(scene: Scene) -> None:
    """Connected between two tries, PHD2 follows."""
    scene.ekos.devices_come = False
    scene.failure()
    scene.ekos.indi_status = scene.ekos.ekos_status = 2

    scene.look()

    assert scene.phd2.connected


def test_a_stop_of_yours_ends_the_tries(scene: Scene) -> None:
    """You pressed Stop in Ekos after a failed try."""
    scene.ekos.devices_come = False
    scene.failure()
    scene.ekos.ekos_status = 0
    scene.ekos.calls.clear()
    scene.now += 3600.0

    scene.look()

    assert scene.ekos.commands() == []


def test_an_ekos_that_reset_itself_is_started_again(scene: Scene) -> None:
    """Ekos was idle right after the failed try, so nobody stopped it."""
    scene.ekos.devices_come = False
    scene.ekos.status_on_failure = 0
    scene.failure()
    scene.ekos.calls.clear()
    scene.now += 30.0

    scene.failure()

    assert scene.ekos.commands() == ["Ekos.start"]


def test_start_can_still_connect_after_a_failed_try(scene: Scene) -> None:
    """Ekos ignores ``start`` once it runs, so the devices are asked for."""
    scene.ekos.devices_come = False
    scene.ekos.status_on_failure = 2
    scene.failure()
    scene.ekos.devices_come = True
    scene.ekos.calls.clear()

    transport = scene.ekos
    ekos_session.open_and_connect(scene.context, transport, ekos_session.look(transport))

    assert scene.ekos.commands()[0] == "Ekos.connectDevices"


def test_no_mount_camera_or_cooler_command_is_ever_sent(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All commands, over a success, a failure and a new start."""
    writes: list[tuple[str, str]] = []
    mount = {
        "EQUATORIAL_EOD_COORD": {},
        "ALIGNSYNCMODE": {"elements": {"ALIGNSTANDARDSYNC": "Off"}},
        "CONNECTION": {"elements": {"CONNECT": "On"}},
    }
    diagnostics = SimpleNamespace(get_devices=lambda: ["Mount"], get_properties=lambda _name: mount)
    monkeypatch.setattr(type(scene.context), "indi_diagnostics", diagnostics)
    monkeypatch.setattr(
        hardware_operations,
        "set_device_property",
        lambda _context, _device, name, value="On", element=None: writes.append((name, element)),
    )
    scene.ekos.devices_come = False
    scene.failure()
    scene.ekos.devices_come = True
    scene.now += 30.0
    scene.look()
    scene.ekos.switch_on_again()
    scene.look()

    assert set(scene.ekos.commands()) == {"Ekos.start", "Ekos.connectDevices", "KStars.setOption"}
    # The only writes to the mount: keep one sync, and clear the list.
    assert set(writes) == {("ALIGNSYNCMODE", "ALIGNSTANDARDSYNC"), ("ALIGNLIST", "ALIGNLISTCLEAR")}
    assert set(scene.phd2.asked) == {"get_connected", "set_connected(True)"}


def test_phd2_that_has_its_devices_is_left_alone(scene: Scene) -> None:
    """Only asked."""
    scene.phd2.connected = True

    scene.look()

    assert scene.phd2.asked == ["get_connected"]


def test_phd2_is_tried_again_and_given_up(scene: Scene) -> None:
    """The devices stay connected, and a connect by hand ends the status."""
    scene.phd2.works = False
    error = scene.failure()
    assert (error.details["part"], error.details["gave_up"]) == ("guider", False)
    scene.ekos.calls.clear()
    for pause_s in (30.0, 60.0, 120.0):
        scene.now += pause_s
        error = scene.failure()
    assert error.details["gave_up"] is True
    assert scene.phd2.asked.count("set_connected(True)") == 4
    scene.now += 3600.0
    scene.failure()
    assert scene.phd2.asked.count("set_connected(True)") == 4
    assert scene.ekos.commands() == []

    scene.phd2.connected = True
    scene.look()
    scene.look()


def test_phd2_that_is_not_open_yet_is_a_status(scene: Scene) -> None:
    """Refused connections count as tries."""
    scene.phd2.reachable = False
    scene.failure()
    scene.phd2.reachable = True
    scene.now += 30.0

    scene.look()

    assert scene.phd2.connected


def test_phd2_needs_the_app_to_command_the_guiding(scene: Scene) -> None:
    """Without that, only the devices are connected."""
    scene.rig.allow(*observing_run.RUN_CAPABILITIES)

    scene.look()

    assert scene.ekos.indi_status == 2
    assert scene.phd2.asked == []


def test_an_offline_computer_is_a_status_and_closed_kstars_is_nothing(scene: Scene) -> None:
    """Nothing is sent in either case."""
    scene.ekos.offline = True
    with pytest.raises(ExternalServiceError) as caught:
        scene.look()
    assert caught.value.report == "status"

    scene.ekos.offline = False
    scene.ekos.open = False
    scene.look()

    assert scene.ekos.commands() == []


def test_a_telescope_without_ekos_is_left_alone(scene: Scene) -> None:
    """The built-in test telescope has no transport."""
    scene.context.night_session.transport = None

    scene.look()

    assert scene.ekos.calls == []


def test_nothing_is_sent_when_it_cannot_be_noted(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the note, a restart of the app could not tell of the try."""

    def refuse(*_arguments: object) -> None:
        """Fail as a full disk does.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("No space left on device")

    monkeypatch.setattr(ekos_auto_connect, "write_record", refuse)

    with pytest.raises(OSError, match="No space"):
        scene.look()

    assert scene.ekos.commands() == []


def test_the_calls_are_made_in_this_order(scene: Scene) -> None:
    """Pin the order of the commands and of the few reads that decide."""
    scene.look()

    names: Sequence[str] = [f"{tool}.{method}" for tool, method in scene.ekos.calls]
    assert names[:3] == ["DBus.NameHasOwner", "DBus.GetId", "DBus.GetNameOwner"]
    assert names.index("Ekos.start") < names.index("KStars.getOption")


def test_a_wrong_clock_holds_the_connect_back(scene: Scene) -> None:
    """Nothing is sent until the clocks agree, and then it connects."""
    scene.ekos.clock_off_s = -5 * 3600.0

    error = scene.failure()

    assert (error.details["part"], error.details["gave_up"], error.report) == ("clock", False, "status")
    assert scene.ekos.commands() == []
    assert scene.connecting == 0

    scene.ekos.clock_off_s = 0.0
    scene.now += 30.0
    scene.look()

    assert scene.ekos.commands()[0] == "Ekos.start"
    assert scene.phd2.connected


def test_a_clock_that_never_agrees_is_named(scene: Scene) -> None:
    """The waits use up the tries, and the clock stays the reason."""
    scene.ekos.clock_off_s = 90.0
    error = scene.failure()
    for pause_s in (30.0, 60.0, 120.0):
        scene.now += pause_s
        error = scene.failure()
    assert (error.details["part"], error.details["gave_up"]) == ("clock", True)

    scene.ekos.clock_off_s = 0.0
    scene.now += 3600.0
    assert scene.failure().details["part"] == "clock"

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


@pytest.mark.parametrize(("off_s", "connects"), [(4.0, True), (-4.0, True), (7.0, False), (-7.0, False)])
def test_a_few_seconds_of_difference_are_allowed(scene: Scene, off_s: float, connects: bool) -> None:
    """The reading is to the second, and clocks never agree exactly."""
    scene.ekos.clock_off_s = off_s

    if connects:
        scene.look()
    else:
        scene.failure()

    assert bool(scene.ekos.commands()) is connects


def test_an_ekos_started_by_hand_during_a_wait_for_the_clock_is_yours(scene: Scene) -> None:
    """A wait sends nothing, so it gives the app no claim to Ekos."""
    scene.ekos.clock_off_s = -3600.0
    scene.failure()
    scene.ekos.clock_off_s = 0.0
    scene.ekos.ekos_status = 1
    scene.now += 3600.0

    scene.look()
    scene.ekos.indi_status = scene.ekos.ekos_status = 2
    scene.look()

    assert scene.ekos.commands() == []
    assert scene.phd2.asked == []


@pytest.mark.parametrize(
    ("number", "words"), [(1, "parked (Ekos number 1)"), (4, "not parked (Ekos number 4)"), (0, "unknown")]
)
def test_the_park_state_is_logged_once_and_nothing_is_parked(
    scene: Scene, number: int, words: str, caplog: pytest.LogCaptureFixture
) -> None:
    """One line after connecting, so that an unpark by connecting shows."""
    scene.ekos.park_status = number

    with caplog.at_level(logging.INFO):
        scene.look()
        scene.look()

    lines = [record for record in caplog.records if "Park state" in record.getMessage()]
    assert [record.levelno for record in lines] == [logging.INFO]
    assert words in lines[0].getMessage()
    assert not [command for command in scene.ekos.commands() if command.startswith("Mount.")]


def test_the_park_state_is_logged_when_the_devices_come_late(
    scene: Scene, caplog: pytest.LogCaptureFixture
) -> None:
    """Also when a later look finds that the try worked after all."""
    scene.ekos.devices_come = False
    scene.failure()
    scene.ekos.indi_status = scene.ekos.ekos_status = 2

    with caplog.at_level(logging.INFO):
        scene.look()

    assert len([record for record in caplog.records if "Park state" in record.getMessage()]) == 1


def test_phd2_that_does_not_answer_is_tried_a_few_times_then_shown(
    scene: Scene, caplog: pytest.LogCaptureFixture
) -> None:
    """A stuck PHD2 behind the forwarded port, seen on 2026-12-30."""
    scene.phd2.answers = False

    with caplog.at_level(logging.INFO):
        error = scene.failure()
        for pause_s in (30.0, 60.0, 120.0):
            scene.now += pause_s
            error = scene.failure()
        for _ in range(3):
            scene.now += 15.0
            scene.failure()

    assert (error.details["part"], error.details["gave_up"]) == ("guider", True)
    assert "set_connected(True)" not in scene.phd2.asked
    assert len([record for record in caplog.records if "PHD2 does not answer" in record.getMessage()]) == 4


def test_the_ssh_transport_reads_the_clock() -> None:
    """One command, whose answer is the seconds since 1970."""
    scripts: list[str] = []

    def run_remote_command(script: str) -> str:
        """Answer as the telescope computer does.

        Returns
        -------
        output : `str`
            The time and the exit code.
        """
        scripts.append(script)
        return "1798675200\n\n::rc=0"

    transport = SshTransport(SimpleNamespace(run_remote_command=run_remote_command))

    assert int(transport.read_clock()) == 1798675200
    assert "date +%s 2>&1" in scripts[0]


def test_a_clock_that_is_not_told_is_a_status() -> None:
    """A shell without the program gives no number."""
    silent = SimpleNamespace(run_remote_command=lambda _script: "date: not found\n::rc=127")

    with pytest.raises(ExternalServiceError) as caught:
        SshTransport(silent).read_clock()

    assert caught.value.report == "status"


GUIDE = "ZWO CCD ASI120MC-S"
"""The guide camera's name on the telescope computer."""

MAIN = "ZWO CCD ASI533MM Pro"
MOUNT_NAME = "EQMod Mount"

_INTERFACES = {MOUNT_NAME: "5", GUIDE: "6", MAIN: "6", "Focuser": "8"}
"""What each device says it is, in INDI's ``DRIVER_INTERFACE``."""

_ON = {"elements": {"CONNECT": "On"}, "state": "Ok"}
_OFF = {"elements": {"CONNECT": "Off"}, "state": "Idle"}


class Connect:
    """A guide camera that dropped out, and the Connect that brings it back."""

    def __init__(self, scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put a camera and the writes to it in the scene, on a fake clock."""
        self.scene = scene
        self.sent: list[tuple[str, str, str | None]] = []
        self.comes_back = True
        """Whether the camera connects when it is asked to."""
        self.switches = dict.fromkeys(_INTERFACES, _ON)
        self.switches[GUIDE] = _OFF
        self.waited_s = 0.0
        diagnostics = SimpleNamespace(get_devices=lambda: list(_INTERFACES), get_properties=self._properties)
        monkeypatch.setattr(type(scene.context), "indi_diagnostics", diagnostics)
        monkeypatch.setattr(hardware_operations, "set_device_property", self._write)
        monkeypatch.setattr(
            ekos_auto_connect, "time", SimpleNamespace(monotonic=lambda: self.waited_s, sleep=self._sleep)
        )
        camera = SimpleNamespace(name="ZWO ASI120MC-S")
        cameras = {GUIDE: camera, "ZWO CCD ASI533MM Pro": SimpleNamespace(name="ZWO ASI 533MM Pro")}
        monkeypatch.setattr(scene.context, "active_guide_camera", lambda: camera, raising=False)
        monkeypatch.setattr(ekos_auto_connect, "find_camera", lambda _library, name: cameras.get(name))

    def _properties(self, name: str) -> dict[str, object]:
        """Give one device's settings.

        Returns
        -------
        properties : `dict`
            What it is, and its connection.
        """
        information = {"elements": {"DRIVER_INTERFACE": _INTERFACES[name]}}
        return {"DRIVER_INFO": information, "CONNECTION": dict(self.switches[name])}

    def _write(
        self, _context: object, device: str, name: str, value: object = "On", element: str | None = None
    ) -> None:
        """Keep a write, and connect the device when it works."""
        self.sent.append((device, name, element))
        if element == "CONNECT" and self.comes_back:
            self.switches[device] = _ON
        elif element == "CONNECT":
            self.switches[device] = {"elements": {"CONNECT": "Off"}, "state": "Alert"}

    def _sleep(self, seconds: float) -> None:
        """Let the fake clock pass."""
        self.waited_s += seconds

    def press(self, device: str = GUIDE, element: str = "CONNECT") -> None:
        """Press the button in the Observatory Manager."""
        ekos_auto_connect.set_device_property(self.scene.context, device, "CONNECTION", "On", element)


@pytest.fixture
def connect(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> Connect:
    """Set up a dropped guide camera with PHD2 reachable.

    Returns
    -------
    connect : `Connect`
        The setup.
    """
    return Connect(scene, monkeypatch)


def test_phd2_gets_the_guide_camera_back_after_connect(connect: Connect) -> None:
    """PHD2 is asked, then told to connect. Nothing else is sent."""
    connect.press()

    assert connect.scene.phd2.asked == ["get_connected", "get_connected", "set_connected(True)"]
    assert connect.scene.phd2.connected
    assert connect.sent == [(GUIDE, "CONNECTION", "CONNECT")]
    assert connect.scene.ekos.commands() == []


def test_phd2_is_connected_again_in_a_night_too(connect: Connect) -> None:
    """A running night changes nothing: no guiding is started or stopped."""
    connect.scene.context.night_session.active = True
    connect.scene.context.night_session.connecting = True
    connect.press()

    assert connect.scene.phd2.asked == ["get_connected", "get_connected", "set_connected(True)"]
    assert connect.scene.ekos.commands() == []


def test_a_refusal_because_ekos_was_first_is_no_error(
    connect: Connect, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PHD2 refuses the second connect, and has its equipment all the same."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        """Connect as if Ekos did it, and refuse this call.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        connect.scene.phd2.connected = True
        raise ExternalServiceError("PHD2 refused set_connected: busy", report="status")

    monkeypatch.setattr(connect.scene.phd2, "set_connected", refuse)

    connect.press()


def test_a_phd2_that_has_its_equipment_is_left_alone(connect: Connect) -> None:
    """Only the question is asked."""
    connect.scene.phd2.connected = True
    connect.press()

    assert connect.scene.phd2.asked == ["get_connected"]


@pytest.mark.parametrize(
    ("device", "element"),
    [(MAIN, "CONNECT"), ("Focuser", "CONNECT"), (GUIDE, "DISCONNECT")],
)
def test_only_the_guide_camera_and_the_mount_reach_phd2(connect: Connect, device: str, element: str) -> None:
    """Another device, or a Disconnect, does nothing more."""
    connect.press(device, element)

    assert connect.scene.phd2.asked == []
    assert connect.sent == [(device, "CONNECTION", element)]


def test_phd2_comes_back_after_a_connect_of_the_mount(connect: Connect) -> None:
    """PHD2 lost everything with the mount. Only the connect switch is sent."""
    connect.switches.update({GUIDE: _ON, MOUNT_NAME: _OFF})
    connect.press(MOUNT_NAME)

    assert connect.scene.phd2.asked == ["get_connected", "get_connected", "set_connected(True)"]
    assert connect.sent == [(MOUNT_NAME, "CONNECTION", "CONNECT")]
    assert connect.scene.ekos.commands() == []


@pytest.mark.parametrize(("first", "second"), [(GUIDE, MOUNT_NAME), (MOUNT_NAME, GUIDE)])
def test_phd2_waits_until_both_are_back(connect: Connect, first: str, second: str) -> None:
    """The first Connect only asks; the second one has PHD2 connect."""
    connect.switches.update({GUIDE: _OFF, MOUNT_NAME: _OFF})
    connect.press(first)

    assert connect.scene.phd2.asked == ["get_connected"]

    connect.press(second)

    assert connect.scene.phd2.asked[-1] == "set_connected(True)"
    assert connect.scene.phd2.connected


def test_a_refusal_after_the_mount_names_the_mount(connect: Connect) -> None:
    """The words are about the button that was pressed."""
    connect.switches.update({GUIDE: _ON, MOUNT_NAME: _OFF})
    connect.scene.phd2.works = False

    with pytest.raises(HardwareError) as raised:
        connect.press(MOUNT_NAME)

    assert str(raised.value) == (
        "The mount is connected, but PHD2 did not connect to it. Check PHD2 on the telescope computer."
    )


def test_a_camera_that_does_not_connect_leaves_phd2_alone(connect: Connect) -> None:
    """A connect that fails is given up soon."""
    connect.comes_back = False
    connect.press()

    assert connect.scene.phd2.asked == []
    assert connect.waited_s == ekos_auto_connect._DEVICE_FAILED_SECONDS


@pytest.mark.parametrize("reachable", [False, True])
def test_a_phd2_that_does_not_answer_is_no_error(connect: Connect, reachable: bool) -> None:
    """Closed, or only a forwarded port: a status, not a failed action."""
    connect.scene.phd2.reachable = reachable
    connect.scene.phd2.answers = False
    connect.press()

    assert "set_connected(True)" not in connect.scene.phd2.asked


def test_a_phd2_that_refuses_is_told_in_plain_words(connect: Connect) -> None:
    """The error says what did work and what did not."""
    connect.scene.phd2.works = False

    with pytest.raises(HardwareError) as raised:
        connect.press()

    assert str(raised.value) == (
        "The guide camera is connected, but PHD2 did not connect to it. Check PHD2 on the telescope computer."
    )
    assert raised.value.details == {"setting_taken": True}


def test_phd2_is_not_touched_while_the_app_may_not_guide(connect: Connect) -> None:
    """The connect itself is as before."""
    connect.scene.rig.allow(*observing_run.RUN_CAPABILITIES)
    connect.scene.context.delegation_policy = lambda: SimpleNamespace(is_authoritative=lambda _name: False)
    connect.press()

    assert connect.scene.phd2.asked == []


def test_the_guide_camera_is_known_by_its_name_on_the_telescope(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shipped camera profiles match the names the INDI server lists."""
    sensor = {"pixel_size_μm": "3.75", "sensor_width_px": "1280", "sensor_height_px": "960"}
    cameras = ("ZWO ASI533MM Pro", "ZWO ASI120MC-S")
    context = scene.context
    context.config.update_config({
        "Observatory.Camera": {
            "models": ", ".join(cameras),
            "default_primary_camera": cameras[0],
            "default_guide_camera": cameras[1],
        },
        **{f"Observatory.Camera.{name}": {"name": name, **sensor} for name in cameras},
    })
    library = SimpleNamespace(config=context.config)
    monkeypatch.setattr(type(context), "astrometrics", library)

    assert ekos_auto_connect._is_guide_camera(context, "ZWO CCD ASI120MC-S")
    assert not ekos_auto_connect._is_guide_camera(context, "ZWO CCD ASI533MM Pro")
    assert not ekos_auto_connect._is_guide_camera(context, "ZWO EAF")


def test_guiding_left_running_without_its_equipment_is_stopped_first(scene: Scene) -> None:
    """PHD2 connects nothing while it takes pictures."""
    scene.phd2.app_state = "LostLock"
    guider_equipment.is_connected(scene.context, connect=True)

    assert scene.phd2.asked[-3:] == ["set_connected(True)", "stop_capture", "set_connected(True)"]
    assert scene.phd2.connected
