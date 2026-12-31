"""Purpose: Test the simulated motors of the mount, with a clock of our own."""

import pytest

from simulator.motor_controller import FASTEST_DEG_PER_SECOND, PARK_DEC_STEPS, STEP_ORIGIN, MotorController


class Motors:
    """Motors whose time passes only when the test says so."""

    def __init__(self) -> None:
        """Switch them on."""
        self.now = 0.0
        self.controller = MotorController(lambda: self.now)
        self.send("F3")

    def send(self, command: str) -> str:
        """Send one command.

        Returns
        -------
        answer : `str`
            What comes back.
        """
        return self.controller.answer(command)

    def position(self, axis: str) -> int:
        """Read the steps of an axis, from its start.

        Returns
        -------
        steps : `int`
            Signed.
        """
        answer = self.send(f"j{axis}")
        return int.from_bytes(bytes.fromhex(answer[1:]), "little") - STEP_ORIGIN


def _text(value: int) -> str:
    """Write a number as the driver sends it.

    Returns
    -------
    text : `str`
        Lowest byte first.
    """
    return value.to_bytes(3, "little").hex().upper()


@pytest.fixture
def motors() -> Motors:
    """Give fresh motors.

    Returns
    -------
    motors : `Motors`
        Standing still.
    """
    return Motors()


def test_the_values_of_the_real_mount_are_answered(motors: Motors) -> None:
    """Its version, its steps for a turn and its clock."""
    assert motors.send("e1") == "=032D0C"
    assert motors.send("a1") == f"={_text(3_628_800)}"
    assert motors.send("a2") == f"={_text(2_903_040)}"
    assert motors.send("b1") == f"={_text(16_000_000)}"


@pytest.mark.parametrize(("turn", "sign"), [("0", 1), ("1", -1)])
def test_a_slew_ends_exactly_at_its_target(motors: Motors, turn: str, sign: int) -> None:
    """Sixty degrees at 800 times the sky, and some time to start and stop."""
    distance = 60 * 8064
    motors.send(f"G20{turn}")
    motors.send(f"H2{_text(distance)}")
    motors.send("J2")
    assert motors.send("f2")[2] == "1"

    motors.now = 60 / FASTEST_DEG_PER_SECOND
    assert 0 < sign * motors.position("2") < distance
    motors.now += 2.5

    assert motors.position("2") == sign * distance
    assert motors.send("f2")[2] == "0"


def test_tracking_turns_once_in_a_day_of_the_stars(motors: Motors) -> None:
    """In the period that the driver works out for it."""
    motors.send("G110")
    motors.send(f"I1{_text(round(16_000_000 * 86164.1 / 3_628_800))}")
    motors.send("J1")

    motors.now = 3600.0

    assert motors.position("1") == pytest.approx(3_628_800 * 3600.0 / 86164.1, rel=1e-4)


def test_a_stop_slows_down_and_a_second_kind_is_at_once(motors: Motors) -> None:
    """K and L."""
    for command, coasts in (("K2", True), ("L2", False)):
        motors.send("G200")
        motors.send(f"H2{_text(90 * 8064)}")
        motors.send("J2")
        motors.now += 5.0
        before = motors.position("2")
        motors.send(command)
        motors.now += 3.0
        after = motors.position("2")
        assert (after > before) is coasts
        motors.now += 3.0
        assert motors.position("2") == after
        assert motors.send("f2")[2] == "0"


def test_wrong_commands_are_refused() -> None:
    """With the numbers of the protocol."""
    motors = MotorController(lambda: 0.0)
    assert motors.answer("G100") == "!4"
    motors.answer("F3")
    assert motors.answer("Z1") == "!0"
    assert motors.answer("H100") == "!1"
    assert motors.answer("H1ZZZZZZ") == "!3"
    motors.answer("G110")
    motors.answer("J1")
    assert motors.answer("G110") == "!2"


@pytest.mark.parametrize(("short_deg", "stops_at_deg"), [(0.0, 90.0), (29.0, 119.0)])
def test_a_park_can_stop_short_of_home(short_deg: float, stops_at_deg: float) -> None:
    """As on 29 December 2026: the move ends early, only for the park."""
    now = [0.0]
    motors = MotorController(lambda: now[0], park_short_deg=short_deg)
    motors.answer("F3")
    per_degree = 8064

    def slew(turn: str, degrees: float) -> float:
        """Slew the declination axis and wait for it.

        Returns
        -------
        degrees : `float`
            Where it stands then, from where the count began.
        """
        motors.answer(f"G20{turn}")
        motors.answer(f"H2{_text(round(degrees * per_degree))}")
        motors.answer("J2")
        now[0] += 60.0
        answer = motors.answer("j2")
        return (int.from_bytes(bytes.fromhex(answer[1:]), "little") - STEP_ORIGIN) / per_degree

    assert PARK_DEC_STEPS - STEP_ORIGIN == 90 * per_degree
    assert slew("0", 150.0) == pytest.approx(150.0)
    assert slew("1", 60.0) == pytest.approx(stops_at_deg)
