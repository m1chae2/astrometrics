"""Purpose: Unit tests of the mount controller's INDI writes.

Description: Checks what the controller sends, in which order, and that it
believes only what the mount reports afterwards. The gate is the real one,
over a made-up mount that answers each write as a test chooses. The rules of
the gate itself are tested in ``test_motion_gate.py``.
"""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import HardwareError
from wayfindinglib.drivers.indi import motion_gate, mount_controller
from wayfindinglib.drivers.indi.mount_controller import MountController
from wayfindinglib.drivers.indi.mount_writes import PendingWrite, StopTimes
from wayfindinglib.drivers.indi.pyindi_compatibility import PyIndi
from wayfindinglib.drivers.indi.test import motion_gate_support as support
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError


class FakeElement:
    """One element of an INDI property, as the client library shows it."""

    def __init__(self, name: str, value: float | bool) -> None:
        """Set the element's name and value.

        Parameters
        ----------
        name : `str`
            The name.
        value : `float` or `bool`
            The value.
        """
        self.name, self.value = name, value

    def getName(self) -> str:
        """Return the name.

        Returns
        -------
        value : `str`
            The name.
        """
        return self.name

    def getLabel(self) -> str:
        """Return the label.

        Returns
        -------
        value : `str`
            The name again.
        """
        return self.name


class FakeSwitch(FakeElement):
    """A switch element."""

    def getState(self) -> int:
        """Return the switch state.

        Returns
        -------
        value : `int`
            On or off.
        """
        return PyIndi.ISS_ON if self.value else PyIndi.ISS_OFF


class FakeVector(list):
    """A property with its name."""

    def __init__(self, name: str, elements: list[FakeElement]) -> None:
        """Set the name and the elements.

        Parameters
        ----------
        name : `str`
            The property's name.
        elements : `list` [`FakeElement`]
            Its elements.
        """
        super().__init__(elements)
        self.name = name

    def getName(self) -> str:
        """Return the name.

        Returns
        -------
        value : `str`
            The name.
        """
        return self.name


class FakeMount:
    """A mount and the client that sends to it, in one object.

    ``answers`` holds, for a property, the state of the report that follows a
    write: "ok", "busy", "alert", or `None` for a mount that says nothing.
    """

    def __init__(self, config: AppConfiguration) -> None:
        """Start with a parked mount that takes every command.

        Parameters
        ----------
        config : `AppConfiguration`
            Settings with a site.
        """
        self.config = config
        self.stop_times = StopTimes()
        self.made_up = support.MadeUpMount(config)
        self.motion_gate = self.made_up.gate
        self.sent: list[tuple[str, list[Any]]] = []
        self.answers: dict[str, str | None] = {"EQUATORIAL_EOD_COORD": "busy"}
        self.made_up.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False})
        self.made_up.report("ON_COORD_SET", {"TRACK": True, "SLEW": False, "SYNC": False})
        self.made_up.report("TELESCOPE_MOTION_NS", {"MOTION_NORTH": False, "MOTION_SOUTH": False})
        self.made_up.report("TELESCOPE_MOTION_WE", {"MOTION_WEST": False, "MOTION_EAST": False})
        self.made_up.report("TELESCOPE_ABORT_MOTION", {"ABORT": False})

    def getDeviceName(self) -> str:
        """Return the mount's name.

        Returns
        -------
        name : `str`
            The name.
        """
        return support.MOUNT

    def getSwitch(self, name: str) -> FakeVector | None:
        """Return a switch as last reported.

        Returns
        -------
        switch : `FakeVector` or `None`
            The switch.
        """
        reading = self.motion_gate.readings.get(support.MOUNT, name)
        if reading is None:
            return None
        return FakeVector(name, [FakeSwitch(key, bool(value)) for key, value in reading.values.items()])

    def getNumber(self, name: str) -> FakeVector | None:
        """Return a number property as last reported.

        Returns
        -------
        numbers : `FakeVector` or `None`
            The property.
        """
        reading = self.motion_gate.readings.get(support.MOUNT, name)
        if reading is None:
            return None
        return FakeVector(name, [FakeElement(key, float(value)) for key, value in reading.values.items()])

    def send_values(
        self, device_name: str, name: str, values: Mapping[str, Any], asked: object = None
    ) -> None:
        """Check a write as the client does, note it, and let the mount answer.

        Parameters
        ----------
        device_name, name : `str`
            Where it goes.
        values : `~collections.abc.Mapping`
            The values.
        asked : `object`, optional
            Not used.
        """
        write = PendingWrite(device_name, name, dict(values))
        self.motion_gate.note_sent(write, self.motion_gate.check(write))
        is_switch = all(isinstance(value, bool) for value in values.values())
        shown = [key for key, value in values.items() if value] if is_switch else list(values.values())
        self.sent.append((name, shown))
        answer = self.answers.get(name, "ok")
        if answer is None:
            return
        state = {"ok": PyIndi.IPS_OK, "busy": PyIndi.IPS_BUSY, "alert": PyIndi.IPS_ALERT}[answer]
        before = self.motion_gate.readings.get(device_name, name)
        self.made_up.report(name, dict(before.values if answer == "alert" else values), state=state)


@pytest.fixture
def mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeMount:
    """Build a parked mount that takes every command.

    Returns
    -------
    mount : `FakeMount`
        The mount and its client.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    monkeypatch.setattr(motion_gate, "computer_clock_is_synchronized", lambda: True)
    monkeypatch.setattr(mount_controller, "_ANSWER_SECONDS", 0.2)
    monkeypatch.setattr(mount_controller, "_EARLIEST_ANSWER_SECONDS", 0.0)
    config = AppConfiguration()
    config.update_config(support.SITE_SETTINGS)
    return FakeMount(config)


def target(hour_angle: float = -2.0, dec_deg: float = 40.0) -> tuple[float, float]:
    """Return coordinates that are at an hour angle now.

    Returns
    -------
    ra_hours, dec_deg : `tuple` [`float`, `float`]
        The coordinates.
    """
    return support.right_ascension(hour_angle), dec_deg


def test_a_slew_unparks_then_sends_the_target(mount: FakeMount) -> None:
    """The writes of an accepted slew, in order."""
    ra_hours, dec_deg = target()
    assert MountController(mount).slew(mount, ra_hours, dec_deg) is True
    assert mount.sent == [
        ("TELESCOPE_PARK", ["UNPARK"]),
        ("ON_COORD_SET", ["TRACK"]),
        ("EQUATORIAL_EOD_COORD", [ra_hours, dec_deg]),
    ]


def test_a_refused_target_sends_nothing(mount: FakeMount) -> None:
    """A parked mount stays parked, and in the mode it was in."""
    with pytest.raises(UnsafeMotionError):
        MountController(mount).slew(mount, *target(-9.0, -10.0))
    with pytest.raises(UnsafeMotionError):
        MountController(mount).sync_coordinates(mount, *target(-9.0, -10.0))
    assert mount.sent == []


@pytest.mark.parametrize("answer", ["alert", None])
def test_a_slew_does_not_go_on_when_the_mount_stays_parked(mount: FakeMount, answer: str | None) -> None:
    """Neither a refusal nor silence counts as unparked."""
    mount.answers["TELESCOPE_PARK"] = answer
    controller = MountController(mount)
    unpark = controller.unpark
    controller.unpark = lambda telescope, **options: unpark(telescope, timeout=0.2, **options)
    with pytest.raises(HardwareError):
        controller.slew(mount, *target())
    assert [name for name, _values in mount.sent] == ["TELESCOPE_PARK"]


@pytest.mark.parametrize("answer", ["alert", None])
def test_no_coordinates_go_out_in_a_mode_the_mount_did_not_take(mount: FakeMount, answer: str | None) -> None:
    """In sync mode the coordinates of a slew would be a sync."""
    mount.answers["ON_COORD_SET"] = answer
    with pytest.raises(HardwareError):
        MountController(mount).slew(mount, *target())
    assert "EQUATORIAL_EOD_COORD" not in [name for name, _values in mount.sent]


def test_a_slew_the_driver_refuses_is_an_error(mount: FakeMount) -> None:
    """The driver answers "alert"."""
    mount.answers["EQUATORIAL_EOD_COORD"] = "alert"
    with pytest.raises(HardwareError, match="refused"):
        MountController(mount).slew(mount, *target())


def test_a_slew_the_mount_does_not_confirm_is_an_error(
    mount: FakeMount, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may or may not move, and the user has to know."""
    monkeypatch.setattr(mount_controller, "_SLEW_ANSWER_SECONDS", 0.2)
    mount.answers["EQUATORIAL_EOD_COORD"] = None
    with pytest.raises(HardwareError, match="did not confirm"):
        MountController(mount).slew(mount, *target())


def test_a_slew_that_is_over_before_the_first_report_counts(mount: FakeMount) -> None:
    """The mount says "ok" at the target."""
    mount.answers["EQUATORIAL_EOD_COORD"] = "ok"
    assert MountController(mount).slew(mount, *target()) is True


def sync(mount: FakeMount) -> bool:
    """Sync the mount half a degree from where it says it points.

    Returns
    -------
    success : `bool`
        What the controller returned.
    """
    return MountController(mount).sync_coordinates(mount, *target(-3.0, 40.5))


def test_a_sync_is_believed_when_the_mount_shows_it(mount: FakeMount) -> None:
    """The next report has the new position."""
    mount.answers["EQUATORIAL_EOD_COORD"] = "ok"
    assert sync(mount) is True
    assert [name for name, _values in mount.sent] == ["ON_COORD_SET", "EQUATORIAL_EOD_COORD"]


def test_a_sync_the_driver_refuses_is_an_error(mount: FakeMount) -> None:
    """EQMod refuses a sync while the mount does not track."""
    mount.answers["EQUATORIAL_EOD_COORD"] = "alert"
    with pytest.raises(HardwareError, match="do not track"):
        sync(mount)


@pytest.mark.parametrize(
    ("command", "prop"),
    [
        (lambda controller, mount: controller.park(mount, timeout=0.2), "TELESCOPE_PARK"),
        (
            lambda controller, mount: controller.set_tracking(mount, False, timeout=0.2),
            "TELESCOPE_TRACK_STATE",
        ),
    ],
    ids=["park", "tracking off"],
)
def test_a_command_is_confirmed_by_the_mount_only(
    mount: FakeMount, command: Callable[[MountController, FakeMount], bool], prop: str
) -> None:
    """Silence is no confirmation, and a refusal is an error."""
    mount.made_up.report("TELESCOPE_PARK", {"PARK": False, "UNPARK": True})
    controller = MountController(mount)
    mount.answers[prop] = None
    assert command(controller, mount) is False
    mount.answers[prop] = "alert"
    with pytest.raises(HardwareError, match="refused"):
        command(controller, mount)
    mount.answers[prop] = "busy"
    assert command(controller, mount) is True


def test_a_second_park_during_a_park_is_not_sent(mount: FakeMount) -> None:
    """INDI would take it as "abort the park"."""
    mount.made_up.report("TELESCOPE_PARK", {"PARK": True, "UNPARK": False}, state=PyIndi.IPS_BUSY)
    assert MountController(mount).park(mount) is True
    assert mount.sent == []


def test_a_mount_without_equatorial_coordinates_is_not_sent_any(mount: FakeMount) -> None:
    """Right ascension never goes into a property for altitude and azimuth."""
    mount.motion_gate.readings.forget(support.MOUNT, "EQUATORIAL_EOD_COORD")
    mount.made_up.report("HORIZONTAL_COORD", {"ALT": 50.0, "AZ": 90.0})
    assert MountController(mount).slew(mount, *target()) is False
    assert mount.sent == []


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        ("N", [["MOTION_NORTH"]]),
        ("SE", [["MOTION_SOUTH"], ["MOTION_EAST"]]),
        ("north", [["MOTION_NORTH"]]),
        ("south", [["MOTION_SOUTH"]]),
        ("east", [["MOTION_EAST"]]),
        ("west", [["MOTION_WEST"]]),
    ],
)
def test_a_hand_move_turns_on_the_named_direction(
    mount: FakeMount, direction: str, expected: list[list[str]]
) -> None:
    """Letters and words both work, and no word is read as its letters."""
    assert MountController(mount).move(mount, direction) is True
    assert [values for _name, values in mount.sent] == expected


@pytest.mark.parametrize(("direction", "writes"), [("N", 1), ("west", 1), ("NE", 2), ("STOP", 2)])
def test_the_end_of_a_hand_move_is_always_sent(mount: FakeMount, direction: str, writes: int) -> None:
    """The stop goes out even when the axis is believed to stand still."""
    assert MountController(mount).move(mount, direction, start=False) is True
    assert [values for _name, values in mount.sent] == [[]] * writes
