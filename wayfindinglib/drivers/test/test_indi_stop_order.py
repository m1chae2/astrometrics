"""Purpose: Tests that a stop is never followed by the motion it stopped.

Description: A command first looks for the mount, which can take seconds. A
stop has a lane of its own and can go out in that time. These tests run the
real client over real PyIndi property objects, with a slow search for the
mount and a stop in the middle of it: once in this process, and once through
the worker process with its two lanes. No server is involved.
"""

import os
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers.indi.property_readings import read_elements
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi, PyIndiStub
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.indi_interface import IndiInterface
from wayfindinglib.drivers.indi_worker import IndiWorkerClient, RebuildingSession, serve_requests
from wayfindinglib.drivers.request_time import keeps_request_time

pytestmark = pytest.mark.skipif(isinstance(PyIndi, PyIndiStub), reason="PyIndi is not installed.")

SETTINGS_VARIABLE = "ASTROMETRICS_STOP_ORDER_TEST_SETTINGS"

SWITCHES = {
    "TELESCOPE_ABORT_MOTION": ("ABORT",),
    "TELESCOPE_PARK": ("UNPARK", "PARK"),
    "TELESCOPE_TRACK_STATE": ("TRACK_OFF", "TRACK_ON"),
    "TELESCOPE_MOTION_NS": ("MOTION_NORTH", "MOTION_SOUTH"),
    "TELESCOPE_MOTION_WE": ("MOTION_WEST", "MOTION_EAST"),
    "ON_COORD_SET": ("TRACK", "SLEW", "SYNC"),
}


class FakeDevice:
    """A mount as the client library shows it."""

    def __init__(self) -> None:
        """Build its properties. The first element of a switch is on."""
        self.vectors: dict[str, Any] = {}
        coordinates = PyIndi.PropertyNumber(2)
        for name, elements in {"EQUATORIAL_EOD_COORD": ("RA", "DEC"), **SWITCHES}.items():
            vector = coordinates if name == "EQUATORIAL_EOD_COORD" else PyIndi.PropertySwitch(len(elements))
            vector.setDeviceName(support.MOUNT)
            vector.setName(name)
            for index, element in enumerate(elements):
                vector[index].setName(element)
            if name in {"TELESCOPE_PARK", "TELESCOPE_TRACK_STATE", "ON_COORD_SET"}:
                vector[0].setState(PyIndi.ISS_ON)
            self.vectors[name] = vector
        # PyIndi's own names for the ways to ask for a property.
        self.getProperty = self.getSwitch = self.getNumber = self.vectors.get
        self.getDeviceName = lambda: support.MOUNT


class SlowClient(IndiInterface):
    """The real client, with a mount that takes a while to find."""

    def __init__(self, config: AppConfiguration, delay_seconds: float = 0.0) -> None:
        """Set up a mount that tracks high in the sky.

        Parameters
        ----------
        config : `AppConfiguration`
            Settings with a site.
        delay_seconds : `float`
            How long the search for the mount takes.
        """
        super().__init__(config)
        self.device = FakeDevice()
        self.deviceMap = {support.MOUNT: self.device}
        self.delay_seconds = delay_seconds
        self.during_search: Callable[[], object] = lambda: None
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.made_up = support.MadeUpMount(config)
        self.motion_gate.readings = self.made_up.readings
        self.status["CONNECTION_STATUS"] = "Connected"
        # PyIndi's own names again.
        self.getDevice = lambda name: self.device
        self.isServerConnected = lambda: True
        self._find_telescope_device = lambda: self.device

    def set_parked(self, parked: bool) -> None:
        """Let the mount say that it is parked, or not."""
        for element, value in (("PARK", parked), ("UNPARK", not parked)):
            index = SWITCHES["TELESCOPE_PARK"].index(element)
            state = PyIndi.ISS_ON if value else PyIndi.ISS_OFF
            self.device.vectors["TELESCOPE_PARK"][index].setState(state)
        self.made_up.report("TELESCOPE_PARK", {"PARK": parked, "UNPARK": not parked})

    def connect_to_telescope(self) -> FakeDevice:
        """Take a while, and let something else happen meanwhile.

        Returns
        -------
        device : `FakeDevice`
            The mount.
        """
        time.sleep(self.delay_seconds)
        self.during_search()
        return self.device

    def note_sent(self, vector: Any) -> None:
        """Note a message to the mount, which obeys and says so."""
        name, values = vector.getName(), read_elements(vector)
        self.sent.append((name, values))
        state = PyIndi.IPS_BUSY if name == "EQUATORIAL_EOD_COORD" else PyIndi.IPS_OK
        self.made_up.report(name, values, state=state)

    def get_sent(self) -> list[tuple[str, dict[str, Any]]]:
        """Return what went to the mount.

        Returns
        -------
        sent : `list`
            Property names with their values, in order.
        """
        return self.sent


def catch_messages(monkeypatch: pytest.MonkeyPatch | None = None) -> None:
    """Let the client library hand each message back instead of sending it."""
    for method in ("sendNewNumber", "sendNewSwitch"):
        if monkeypatch is None:
            setattr(PyIndi.BaseClient, method, lambda self, vector: self.note_sent(vector))
        else:
            monkeypatch.setattr(PyIndi.BaseClient, method, lambda self, vector: self.note_sent(vector))


def slow_worker(
    testing: bool,
    command_queue: Any,
    result_queue: Any,
    parent_pid: int,
    lifeline: Any = None,
    stop_queue: Any = None,
    commands_allowed: tuple[bool, bool] = (True, True),
) -> None:
    """Serve the slow client in a process of its own."""
    settings = Path(os.environ[SETTINGS_VARIABLE])
    AppConfiguration._find_config_file = lambda self: settings
    catch_messages()
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    session = RebuildingSession(lambda: SlowClient(config, delay_seconds=1.0))
    serve_requests(session, command_queue, result_queue, parent_pid, lifeline, stop_queue, commands_allowed)


COMMANDS = {
    "hand move": (("move", "N"), ("move", "N", False)),
    "hand move, stop button": (("move", "NE"), ("abort_motion",)),
    "slew": (("slew",), ("abort_motion",)),
    "unpark": (("unpark",), ("abort_motion",)),
    "park": (("park",), ("abort_motion",)),
    "tracking on": (("set_tracking", True), ("set_tracking", False)),
    "tracking on, stop button": (("set_tracking", True), ("abort_motion",)),
}


def full_command(command: tuple[Any, ...]) -> tuple[Any, ...]:
    """Add the target to a slew.

    Returns
    -------
    command : `tuple`
        The method and its arguments.
    """
    if command != ("slew",):
        return command
    values = support.slew(-2.0, 40.0).values
    return ("slew", values["RA"], values["DEC"])


def started_something(sent: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Return the names of the messages that could move the mount.

    Returns
    -------
    names : `list` [`str`]
        Empty when nothing but stops went out.
    """
    return [
        name
        for name, values in sent
        if name == "EQUATORIAL_EOD_COORD"
        or name == "TELESCOPE_PARK"
        or (name.startswith("TELESCOPE_MOTION") and any(values.values()))
        or values.get("TRACK_ON") is True
    ]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build settings with a site, in a folder of the test.

    Returns
    -------
    config : `AppConfiguration`
        The settings.
    """
    settings = tmp_path / "config.toml"
    monkeypatch.setenv(SETTINGS_VARIABLE, str(settings))
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: settings)
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    return config


@pytest.fixture
def client(config: AppConfiguration, monkeypatch: pytest.MonkeyPatch) -> Iterator[SlowClient]:
    """Build the client in this process.

    Yields
    ------
    client : `SlowClient`
        The client.
    """
    catch_messages(monkeypatch)
    client = SlowClient(config)
    yield client
    client.motion_watch.close()


@pytest.fixture
def worker(config: AppConfiguration) -> Iterator[IndiWorkerClient]:
    """Run the client in a worker process.

    Yields
    ------
    worker : `IndiWorkerClient`
        Its owner in this process.
    """
    worker = IndiWorkerClient(worker_target=slow_worker)
    worker.call_sync("get_sent", timeout=30.0)
    yield worker
    worker.stop()


@pytest.mark.parametrize("name", COMMANDS)
def test_a_stop_during_the_search_ends_the_command(client: SlowClient, name: str) -> None:
    """Without the worker process."""
    start, stop = COMMANDS[name]
    if name == "unpark":
        client.set_parked(True)
    client.during_search = lambda: getattr(client, stop[0])(*stop[1:])
    method, *arguments = full_command(start)
    if name.startswith("hand move"):
        assert getattr(client, method)(*arguments) is True
    else:
        with pytest.raises(HardwareError, match="stopped before"):
            getattr(client, method)(*arguments)
    assert client.sent
    assert started_something(client.sent) == []


@pytest.mark.parametrize("name", COMMANDS)
def test_a_stop_during_the_search_ends_the_command_in_the_worker(worker: IndiWorkerClient, name: str) -> None:
    """The stop overtakes the command that is already being carried out."""
    start, stop = COMMANDS[name]
    if name == "unpark":
        worker.call_sync("set_parked", True)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(worker.call_sync, *full_command(start))
        time.sleep(0.4)
        worker.call_sync(*stop)
        if name.startswith("hand move"):
            assert running.result() is True
        else:
            with pytest.raises(HardwareError, match="stopped before"):
                running.result()
    sent = worker.call_sync("get_sent")
    assert sent
    assert started_something(sent) == []


def test_a_command_right_after_a_stop_is_carried_out(worker: IndiWorkerClient) -> None:
    """Only what came before the stop ends."""
    worker.call_sync("move", "N", False)
    assert worker.call_sync("move", "N") is True
    assert started_something(worker.call_sync("get_sent")) == ["TELESCOPE_MOTION_NS"]


def test_a_cancelled_hand_move_is_not_watched(client: SlowClient) -> None:
    """The watch would end a move that never began, and warn about it."""
    client.during_search = lambda: client.move("N", start=False)
    client.move("N")
    assert not client.motion_watch.hand_move_is_on(support.MOUNT)


def on_a_thread(client: Any, method: str, *arguments: Any) -> None:
    """Ask for a command from another thread, and wait until it is done."""
    with ThreadPoolExecutor(1) as pool:
        pool.submit(ask, client, lambda: None, method, *arguments).result()


@keeps_request_time
def ask(client: Any, before: Callable[[], object], method: str, *arguments: Any) -> Any:
    """Ask for a command, and let something overtake it before it is sent on.

    Returns
    -------
    result : `Any`
        What the command returned.
    """
    before()
    call = getattr(client, "call_sync", None)
    return call(method, *arguments) if call is not None else getattr(client, method)(*arguments)


def test_a_release_that_arrives_before_its_press_still_ends_it(client: SlowClient) -> None:
    """The library reads the policy first, and there the release can win."""
    assert ask(client, lambda: on_a_thread(client, "move", "N", False), "move", "N") is True
    assert started_something(client.sent) == []


def test_a_release_that_arrives_first_ends_the_press_in_the_worker(worker: IndiWorkerClient) -> None:
    """The time goes with the request to the other process."""
    assert ask(worker, lambda: on_a_thread(worker, "move", "N", False), "move", "N") is True
    assert started_something(worker.call_sync("get_sent")) == []
