"""Purpose: Check the added cooler switch, and a warm-up on the simulators.

Description: The first tests give `CameraCooler` the elements an INDI server
sends. The live tests start an ``indiserver`` of their own with the camera
simulator and the added switch, connect the real `IndiInterface` to it and
warm the simulated camera with the driver's own ramp. The ramp is made much
faster than the real one, and the simulator's clock is sped up, so that a
test takes seconds.
"""

import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from simulator import camera_cooler
from simulator.observatory import (
    choose_free_port,
    indi_home,
    indi_socket_name,
    indiserver_environment,
    is_listening,
)
from simulator.test import indi_server_support as support
from wayfindinglib.drivers.indi.camera_driver import IndiCameraDriver
from wayfindinglib.drivers.indi_interface import IndiInterface
from wayfindinglib.drivers.interfaces.camera_driver import CameraCooling
from wayfindinglib.observatory.control import camera_warm_up
from wayfindinglib.observatory.control.capture_runs import CaptureRuns

CAMERA = "CCD Simulator"


def _element(text: str) -> ElementTree.Element:
    """Read one element the way the server sends it.

    Returns
    -------
    element : `xml.etree.ElementTree.Element`
        The element.
    """
    return ElementTree.fromstring(text)


def test_the_switch_is_offered_for_its_camera_and_starts_off() -> None:
    """A request for the camera's properties is answered with the switch."""
    sent: list[str] = []
    cooler = camera_cooler.CameraCooler(CAMERA, sent.append)

    cooler.receive(_element('<getProperties version="1.7"/>'))
    cooler.receive(_element('<getProperties version="1.7" device="Guide Simulator"/>'))

    (definition,) = (_element(text) for text in sent)
    assert (definition.tag, definition.get("device"), definition.get("name")) == (
        "defSwitchVector",
        CAMERA,
        "CCD_COOLER",
    )
    assert {switch.get("name"): switch.text for switch in definition} == {
        "COOLER_ON": "Off",
        "COOLER_OFF": "On",
    }


@pytest.mark.parametrize(("name", "is_on"), [("COOLER_OFF", False), ("COOLER_ON", True)])
def test_a_new_position_is_kept_and_reported(name: str, is_on: bool) -> None:
    """The switch answers with where it now stands."""
    sent: list[str] = []
    cooler = camera_cooler.CameraCooler(CAMERA, sent.append)
    cooler.is_on = not is_on

    cooler.receive(
        _element(
            f'<newSwitchVector device="{CAMERA}" name="CCD_COOLER">'
            f'<oneSwitch name="{name}">On</oneSwitch></newSwitchVector>'
        )
    )

    assert cooler.is_on is is_on
    assert _element(sent[0]).tag == "setSwitchVector"


def test_a_new_set_temperature_switches_the_cooler_on() -> None:
    """As on the real camera."""
    sent: list[str] = []
    cooler = camera_cooler.CameraCooler(CAMERA, sent.append)

    cooler.receive(_element(f'<newNumberVector device="{CAMERA}" name="CCD_TEMPERATURE"/>'))

    assert cooler.is_on
    assert _element(sent[0]).tag == "setSwitchVector"


@pytest.mark.parametrize("is_on", [True, False])
def test_the_simulators_own_report_is_answered_with_the_switch_position(is_on: bool) -> None:
    """A position that no one asked for does not stand."""
    sent: list[str] = []
    cooler = camera_cooler.CameraCooler(CAMERA, sent.append)
    cooler.is_on = is_on
    name, other = ("COOLER_ON", "COOLER_OFF") if is_on else ("COOLER_OFF", "COOLER_ON")

    def report(on_element: str) -> ElementTree.Element:
        """Build what the camera simulator says.

        Returns
        -------
        element : `xml.etree.ElementTree.Element`
            A report with `on_element` on.
        """
        off_element = other if on_element == name else name
        return _element(
            f'<setSwitchVector device="{CAMERA}" name="CCD_COOLER">'
            f'<oneSwitch name="{on_element}">On</oneSwitch>'
            f'<oneSwitch name="{off_element}">Off</oneSwitch></setSwitchVector>'
        )

    cooler.receive(report(name))
    assert sent == []

    cooler.receive(report(other))
    assert cooler.is_on is is_on
    (answer,) = (_element(text) for text in sent)
    assert {switch.get("name"): switch.text for switch in answer}[name] == "On"


def test_other_settings_are_left_to_the_camera() -> None:
    """Nothing is answered for another property or device."""
    sent: list[str] = []
    cooler = camera_cooler.CameraCooler(CAMERA, sent.append)

    cooler.receive(_element(f'<newNumberVector device="{CAMERA}" name="CCD_BINNING"/>'))
    cooler.receive(_element('<newSwitchVector device="Guide Simulator" name="CCD_COOLER"/>'))

    assert sent == []
    assert not cooler.is_on


@contextmanager
def _camera_server(root: Path) -> Generator[int]:
    """Run an INDI server with the camera simulator and the added switch.

    Yields
    ------
    port : `int`
        The server's port on this computer.
    """
    port = choose_free_port()
    support.refuse_guarded_port(port)
    (indi_home(root) / ".indi").mkdir(parents=True)
    program = root / "camera_cooler"
    camera_cooler.write_program(program, sys.executable, CAMERA)
    with (root / "indiserver.log").open("wb") as log:
        server = subprocess.Popen(
            [
                "indiserver",
                "-p",
                str(port),
                "-u",
                indi_socket_name(root),
                support.CAMERA_DRIVER,
                str(program),
            ],
            env={**os.environ, **indiserver_environment(root)},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        _wait(lambda: is_listening(port))
        support.require_simulators(port, 1)
        yield port
    finally:
        server.terminate()
        server.wait(timeout=10)


def _wait(done: Callable[[], Any], seconds: float = 30.0) -> None:
    """Wait until something is so.

    Parameters
    ----------
    done : `~collections.abc.Callable`
        Says whether it is.
    seconds : `float`, optional
        The longest wait.
    """
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "It did not happen in time."
        time.sleep(0.1)


class _Live:
    """A warm-up on a real INDI client, and what it reads."""

    def __init__(self, session: IndiInterface, port: int, folder: Path) -> None:
        """Build the warm-up over the client."""
        self.folder = folder
        self.port = port
        self.driver = IndiCameraDriver(session)
        self.warm_up = camera_warm_up.CameraWarmUp()
        self.warm_up.poll_seconds = 0.2
        self.context: Any = SimpleNamespace(
            camera_driver=self.driver,
            camera_warm_up=self.warm_up,
            capture_runs=CaptureRuns(),
            night_session=SimpleNamespace(active=False),
            delegation_policy=lambda: SimpleNamespace(is_authoritative=lambda capability: True),
            config=SimpleNamespace(get_data_path=lambda: folder),
        )

    def restart_app(self) -> None:
        """Close the app's warm-up and start anew, with the same disk."""
        self.warm_up.close()
        time.sleep(3 * self.warm_up.poll_seconds)
        self.warm_up = camera_warm_up.CameraWarmUp()
        self.warm_up.poll_seconds = 0.2
        self.context.camera_warm_up = self.warm_up

    def cooling(self) -> CameraCooling:
        """Read the camera.

        Returns
        -------
        cooling : `CameraCooling`
            What it says now.
        """
        cooling = self.driver._read_cooling(CAMERA)
        assert cooling is not None
        return cooling

    def set(self, setting: str) -> None:
        """Set a property of the camera from another client, as Ekos would."""
        support.set_property(self.port, f"{CAMERA}.{setting}")


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Live]:
    """Connect a real `IndiInterface` to a camera server of its own.

    The ramp is ten times as fast as the real one.

    Yields
    ------
    live : `_Live`
        With the camera connected, at -3 C and its cooler on.
    """
    monkeypatch.setattr(camera_warm_up, "WARM_UP_RATE_C_PER_MINUTE", 30.0)
    with _camera_server(tmp_path) as port:
        config_path = support.write_settings(tmp_path, port)
        monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
        session = IndiInterface(config=AppConfiguration())
        session.connect_to_server()
        session.set_commands_allowed(False, True)
        try:
            support.set_property(port, f"{CAMERA}.CONNECTION.CONNECT=On")
            rig = _Live(session, port, tmp_path)
            _wait(lambda: rig.driver._read_cooling(None) is not None)
            rig.set("POLLING_PERIOD.PERIOD_MS=200")
            rig.set("CCD_TEMPERATURE.CCD_TEMPERATURE_VALUE=-3")
            _wait(lambda: rig.cooling().temperature_c == pytest.approx(-3.0) and rig.cooling().state == "Ok")
            _wait(lambda: rig.cooling().is_cooler_on)
            yield rig
            rig.warm_up.close()
        finally:
            session.close_callbacks()
            session.disconnectServer()
            time.sleep(0.3)


@support.needs_indi_simulators
def test_the_simulated_camera_is_warmed_and_its_cooler_switched_off(live: _Live) -> None:
    """The driver's ramp takes it to the target; the slope of 0 is put back."""
    start = live.cooling()
    assert (start.device, start.is_cooler_on, start.ramp_slope_c_per_min) == (CAMERA, True, 0.0)

    live.warm_up.begin(live.context, lambda: None)

    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(30.0))
    _wait(lambda: live.cooling().is_cooler_on is False)
    assert live.cooling().temperature_c >= 14.5
    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(0.0))


@support.needs_indi_simulators
def test_the_cooler_switched_off_by_another_client_ends_the_warm_up(live: _Live) -> None:
    """As from Ekos: the ramp stops and the slope goes back."""
    live.warm_up.begin(live.context, lambda: None)
    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(30.0))

    live.set("CCD_COOLER.COOLER_OFF=On")

    _wait(lambda: not live.warm_up.is_warming())
    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(0.0))
    assert live.cooling().is_cooler_on is False
    assert live.cooling().temperature_c < 14.5


@support.needs_indi_simulators
def test_after_the_app_closed_the_next_connection_finishes_the_warm_up(live: _Live) -> None:
    """The driver warms on by itself; the slope and the cooler follow later."""
    live.warm_up.begin(live.context, lambda: None)
    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(30.0))
    live.restart_app()

    _wait(lambda: live.cooling().temperature_c >= 14.5 and live.cooling().state == "Ok", 60.0)
    assert live.cooling().ramp_slope_c_per_min == pytest.approx(30.0)
    assert live.cooling().is_cooler_on

    live.warm_up.finish_left_over(live.context, lambda: None)

    _wait(lambda: live.cooling().is_cooler_on is False)
    _wait(lambda: live.cooling().ramp_slope_c_per_min == pytest.approx(0.0))
