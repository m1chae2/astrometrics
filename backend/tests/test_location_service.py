"""Purpose: Test finding the observatory's position for the Settings button.

Description: The computer's location service is the one source. The GeoClue
question runs here only against a stand-in on a
private bus, never the computer's own, so no real place is read. Every
position is made up.
"""

import logging
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.services.infrastructure.location_service import LocationService, run_geoclue

COMPUTER = {"latitude": 11.0, "longitude": 22.0, "accuracy_m": 30.0, "elevation": 5.0}


def _service(computer: dict | None = None, offline: bool = False) -> tuple[LocationService, MagicMock]:
    """Build the service over a stand-in location service.

    Returns
    -------
    built : `tuple`
        The service and the stand-in.
    """
    ask = MagicMock(return_value=computer or {})
    return LocationService(ask_computer=ask, is_offline=lambda: offline), ask


def test_the_answer_is_passed_on_and_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    """What was found reaches the app, and no value reaches the log."""
    service, _ = _service(computer=COMPUTER)

    with caplog.at_level(logging.DEBUG):
        found = service.locate()

    assert found == {"found": True, "latitude": 11.0, "longitude": 22.0, "elevation": 5.0}
    assert "11.0" not in caplog.text


@pytest.mark.parametrize("computer", [{}, {**COMPUTER, "accuracy_m": 25000.0}])
def test_no_answer_or_a_rough_one_is_not_found(computer: dict) -> None:
    """Worse than 5 km is no use to the mount's check."""
    assert _service(computer=computer)[0].locate() == {"found": False}


def test_a_launch_that_sends_nothing_does_not_ask_the_computer() -> None:
    """The simulator never asks for a position."""
    service, ask = _service(computer=COMPUTER, offline=True)

    assert service.locate() == {"found": False}
    ask.assert_not_called()


@pytest.mark.parametrize(
    ("computer", "offline", "expected"),
    [
        ({"available": True}, False, {"available": True, "reason": None}),
        ({"available": True}, True, {"available": False, "reason": "offline"}),
        ({}, False, {"available": False, "reason": "no_service"}),
        ({}, True, {"available": False, "reason": "no_service"}),
    ],
)
def test_asking_whether_it_can_locate_gives_the_reason_and_asks_for_no_position(
    computer: dict, offline: bool, expected: dict
) -> None:
    """Only the look for the service runs, also in the simulator."""
    service, ask = _service(computer=computer, offline=offline)

    assert service.is_available() == expected
    ask.assert_called_once_with("check")


FAKE_GEOCLUE = textwrap.dedent(
    """
    from gi.repository import Gio, GLib

    XML = '''<node>
      <interface name="org.freedesktop.GeoClue2.Manager">
        <method name="CreateClient"><arg type="o" direction="out"/></method>
        <method name="DeleteClient"><arg type="o" direction="in"/></method>
      </interface>
      <interface name="org.freedesktop.GeoClue2.Client">
        <method name="Start"/><method name="Stop"/>
        <property name="DesktopId" type="s" access="readwrite"/>
        <property name="RequestedAccuracyLevel" type="u" access="readwrite"/>
        <signal name="LocationUpdated"><arg type="o"/><arg type="o"/></signal>
      </interface>
      <interface name="org.freedesktop.GeoClue2.Location">
        <property name="Latitude" type="d" access="read"/>
        <property name="Longitude" type="d" access="read"/>
        <property name="Accuracy" type="d" access="read"/>
        <property name="Altitude" type="d" access="read"/>
      </interface>
    </node>'''
    interfaces = {item.name: item for item in Gio.DBusNodeInfo.new_for_xml(XML).interfaces}
    client, place = "/client/1", "/location/1"
    values = {"Latitude": 11.0, "Longitude": 22.0, "Accuracy": 30.0, "Altitude": -1.7976931348623157e308}

    def call(bus, sender, path, interface, method, arguments, invocation):
        if method == "CreateClient":
            invocation.return_value(GLib.Variant("(o)", (client,)))
            return
        invocation.return_value(None)
        if method == "Start":
            bus.emit_signal(None, client, "org.freedesktop.GeoClue2.Client", "LocationUpdated",
                            GLib.Variant("(oo)", ("/", place)))

    def get(bus, sender, path, interface, name):
        return GLib.Variant("d", values[name]) if name in values else GLib.Variant("s", "")

    def on_bus(bus, name):
        for path, interface in (("/org/freedesktop/GeoClue2/Manager", "Manager"), (client, "Client"),
                                (place, "Location")):
            bus.register_object(path, interfaces["org.freedesktop.GeoClue2." + interface], call, get,
                                lambda *args: True)

    Gio.bus_own_name(Gio.BusType.SYSTEM, "org.freedesktop.GeoClue2", Gio.BusNameOwnerFlags.NONE,
                     on_bus, lambda *args: print("ready", flush=True), None)
    GLib.MainLoop().run()
    """
)


@pytest.fixture
def stand_in_bus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run a private bus with a stand-in GeoClue, as the system bus.

    Yields
    ------
    nothing : `None`
        While both run.
    """
    python = "/usr/bin/python3"
    has_gio = (
        Path(python).exists()
        and not subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [python, "-I", "-c", "from gi.repository import Gio"], capture_output=True, check=False
        ).returncode
    )
    if sys.platform != "linux" or not has_gio or shutil.which("dbus-daemon") is None:
        pytest.skip("needs Linux with Gio and dbus-daemon")
    bus = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],  # ruff: ignore[start-process-with-partial-path]
        stdout=subprocess.PIPE,
        text=True,
    )
    fake = None
    try:
        monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", bus.stdout.readline().strip())
        script = tmp_path / "fake_geoclue.py"
        script.write_text(FAKE_GEOCLUE, encoding="utf-8")
        fake = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [python, "-I", str(script)], stdout=subprocess.PIPE, text=True
        )
        assert fake.stdout.readline().strip() == "ready"
        yield
    finally:
        for process in (fake, bus):
            if process is not None:
                process.terminate()
                process.wait(timeout=10)


@pytest.mark.usefixtures("stand_in_bus")
def test_the_question_to_geoclue_works_against_a_stand_in() -> None:
    """One connection: a client is made, started, read and removed."""
    assert run_geoclue("check") == {"available": True}
    assert run_geoclue("ask", "io.github.example", "5") == {
        "latitude": 11.0,
        "longitude": 22.0,
        "accuracy_m": 30.0,
    }
