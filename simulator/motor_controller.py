"""Purpose: Play the motors of a Star Adventurer GTi on a serial port.

Description: The real mount has a small computer that turns its two motors.
INDI's driver for the mount talks to it over USB with short text commands (the
Sky-Watcher motor controller protocol). This program answers those commands on
a pseudo-terminal, a serial port that exists only in software. The driver on
the other end is the real one and cannot tell the difference, so parking, the
sides of the pier, tracking and slews behave as at the telescope.

The driver has a simulation mode of its own. It is not used, because guide
pulses do not move its motors, and its slews take another time.

The steps for one turn, the clock, the version and the mount's code were read
from the real mount on 25 December 2026. The slew speed is 800 times the
sky's, as the real driver says; the recorded slews of 2 and 3 October 2026
took that long, with two to three seconds more to start, stop and correct.

With the fault ``park-short`` (`simulator.trouble`), a move to the park
position stops short in declination, and the driver still says that the mount
is parked, as on 29 December 2026.

The driver can turn a motor and then put the count back, so that its position
does not show the turn. It does this to take up play in the gears (its
backlash option). The motor has turned all the same, so the telescope behind
it may have moved. Such turns are added up, and written to the file of
``--hidden-steps``, where `simulator.mount_pointing` reads them.

Run it with ``python -m simulator.motor_controller --link <path>``. The link
points at the serial port. It needs only the standard library.
"""

import argparse
import functools
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from simulator.trouble import Trouble

__all__ = ["Axis", "MotorController", "main", "read_hidden_steps"]

#: Steps for one turn of the right ascension and the declination axis.
STEPS_PER_TURN = {"1": 3_628_800, "2": 2_903_040}
#: Ticks of the controller's clock in one second. A step takes a whole number
#: of ticks.
CLOCK_HZ = 16_000_000
#: The controller's version (3.45) and the code of this mount.
VERSION = "032D0C"
#: Where the count of steps begins: the middle of its 24 bits.
STEP_ORIGIN = 0x800000
#: The declination count of the park position: the pole, a quarter turn from
#: where the count begins.
PARK_DEC_STEPS = STEP_ORIGIN + STEPS_PER_TURN["2"] // 4
#: The fastest turn, in degrees per second: 800 times 15.041 arcseconds.
FASTEST_DEG_PER_SECOND = 800 * 15.041 / 3600.0
#: How fast the speed changes, in degrees per second for each second.
ACCELERATION_DEG_PER_SECOND2 = 3.0
#: Seconds between two looks at a motor that changes its speed.
TICK_SECONDS = 0.02
#: A count set this close to where the last slew began puts the count back,
#: so the motor's turn is hidden. The driver reads the count in whole steps.
RESTORE_SLACK_STEPS = 2.0

#: The answers to a command that cannot be done.
UNKNOWN_COMMAND, WRONG_LENGTH, MOTOR_NOT_STOPPED, WRONG_CHARACTER, NOT_INITIALIZED = range(5)


def _to_text(value: int) -> str:
    """Write a 24-bit number as the controller does, lowest byte first.

    Returns
    -------
    text : `str`
        Six hexadecimal digits.
    """
    return (value & 0xFFFFFF).to_bytes(3, "little").hex().upper()


def _to_number(text: str) -> int:
    """Read a 24-bit number, lowest byte first.

    Returns
    -------
    value : `int`
        The number.
    """
    return int.from_bytes(bytes.fromhex(text), "little")


@dataclass
class Axis:
    """One motor: where it is, how fast it turns, and what it was told."""

    steps_per_turn: int
    clock: Callable[[], float] = time.monotonic
    position: float = STEP_ORIGIN
    speed: float = 0.0
    """Steps per second now, signed."""
    is_goto: bool = False
    is_fast: bool = False
    direction: int = 1
    period: int = CLOCK_HZ // 34
    distance: int = 0
    target: float | None = None
    is_running: bool = False
    is_stopping: bool = False
    is_ready: bool = False
    updated: float = field(default=-1.0)
    park_short_steps: float = 0.0
    """A move to `PARK_DEC_STEPS` ends this many steps early (a fault)."""
    slewed_from: float | None = None
    """Where the last slew began, until the count was set again."""
    hidden_steps: float = 0.0
    """Steps the motor turned that the count does not show."""

    def _limit(self) -> tuple[float, float]:
        """Give the fastest speed and the change of speed, in steps.

        Returns
        -------
        speed, acceleration : `float`
            Steps per second, and per second squared.
        """
        per_degree = self.steps_per_turn / 360.0
        return FASTEST_DEG_PER_SECOND * per_degree, ACCELERATION_DEG_PER_SECOND2 * per_degree

    def _wanted_speed(self) -> float:
        """Give the speed the motor aims for now.

        Returns
        -------
        speed : `float`
            Steps per second, signed.
        """
        fastest, acceleration = self._limit()
        if not self.is_running or self.is_stopping:
            return 0.0
        if self.is_goto and self.target is not None:
            left = self.target - self.position
            # The speed from which it can still stop at the target.
            speed = min(fastest, (2.0 * acceleration * abs(left)) ** 0.5)
            return speed if left > 0 else -speed
        return self.direction * min(fastest, CLOCK_HZ / max(self.period, 1))

    def advance(self) -> None:
        """Turn the motor up to now."""
        now = self.clock()
        if self.updated < 0.0:
            self.updated = now
        _, acceleration = self._limit()
        while self.updated < now:
            wanted = self._wanted_speed()
            is_steady = self.speed == wanted and not (self.is_goto and self.is_running)
            step = now - self.updated if is_steady else min(TICK_SECONDS, now - self.updated)
            change = acceleration * step
            # A tracking motor is slow enough to change its speed at once.
            if abs(wanted) < change and abs(self.speed) < change:
                self.speed = wanted
            else:
                self.speed += max(-change, min(change, wanted - self.speed))
            before = self.position
            self.position += self.speed * step
            self.updated += step
            if self.is_goto and self.is_running and self.target is not None:
                passed = (before - self.target) * (self.position - self.target) <= 0.0
                if passed or abs(self.position - self.target) < 1.0:
                    self.position, self.speed = float(self.target), 0.0
                    self.is_running, self.is_stopping, self.target = False, False, None
            if self.is_stopping and not self.speed:
                self.is_running, self.is_stopping, self.target = False, False, None

    def status(self) -> str:
        """Give the three digits that tell how the motor turns.

        Returns
        -------
        digits : `str`
            The mode, whether it turns, and whether it was initialized.
        """
        mode = (0 if self.is_goto else 1) | (0 if self.direction > 0 else 2) | (4 if self.is_fast else 0)
        return f"{mode:X}{int(self.is_running)}{int(self.is_ready)}"


class MotorController:
    """Answers the commands of the driver.

    Parameters
    ----------
    clock : `~collections.abc.Callable`, optional
        Gives the time in seconds. A test uses a clock of its own.
    park_short_deg : `float`, optional
        How far short of the park position parking stops in declination.
    on_hidden : `~collections.abc.Callable`, optional
        Told the hidden steps of both axes each time they change.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        park_short_deg: float = 0.0,
        on_hidden: Callable[[float, float], object] = lambda ra, dec: None,
    ) -> None:
        self.axes = {name: Axis(steps, clock) for name, steps in STEPS_PER_TURN.items()}
        self.axes["2"].park_short_steps = park_short_deg / 360.0 * STEPS_PER_TURN["2"]
        self._on_hidden = on_hidden

    def answer(self, command: str) -> str:
        """Do one command.

        Parameters
        ----------
        command : `str`
            The text between ``:`` and the end of the line: a letter, the
            axis (``1``, ``2`` or ``3`` for both) and its value.

        Returns
        -------
        answer : `str`
            ``=`` and a value, or ``!`` and the number of the error.
        """
        if len(command) < 2 or command[1] not in "123":
            return f"!{UNKNOWN_COMMAND}"
        letter, name, value = command[0], command[1], command[2:]
        axes = list(self.axes.values()) if name == "3" else [self.axes[name]]
        for axis in axes:
            axis.advance()
        try:
            answers = [self._do(letter, axis, value) for axis in axes]
        except ValueError:
            return f"!{WRONG_CHARACTER}"
        return next((text for text in answers if text.startswith("!")), answers[-1])

    def _do(self, letter: str, axis: Axis, value: str) -> str:
        """Do one command for one motor.

        Returns
        -------
        answer : `str`
            See `answer`.
        """
        reads = {
            "e": lambda: VERSION,
            "a": lambda: _to_text(axis.steps_per_turn),
            "b": lambda: _to_text(CLOCK_HZ),
            "s": lambda: _to_text(CLOCK_HZ),
            "g": lambda: "01",
            "f": axis.status,
            "j": lambda: _to_text(round(axis.position)),
            "h": lambda: _to_text(round(axis.position if axis.target is None else axis.target)),
            "i": lambda: _to_text(axis.period),
        }
        if letter in reads:
            return f"={reads[letter]()}"
        if letter == "F":
            axis.is_ready = True
            return "="
        # Only the lamp and the speed of the guide port, which move nothing.
        if letter in "VPO":
            return "="
        if letter not in "EGHSMIJKL":
            return f"!{UNKNOWN_COMMAND}"
        if letter in "KL":
            axis.is_stopping = axis.is_running
            if letter == "L":
                axis.speed, axis.is_running, axis.is_stopping, axis.target = 0.0, False, False, None
            return "="
        if not axis.is_ready and letter != "E":
            return f"!{NOT_INITIALIZED}"
        if letter == "J":
            if axis.is_goto:
                axis.slewed_from = axis.position
                axis.target = (
                    axis.position + axis.direction * axis.distance if axis.target is None else axis.target
                )
                _stop_short_of_park(axis)
            axis.is_running, axis.is_stopping = True, False
            return "="
        if len(value) != (2 if letter == "G" else 6):
            return f"!{WRONG_LENGTH}"
        if axis.is_running and letter in "EGHS":
            return f"!{MOTOR_NOT_STOPPED}"
        if letter == "G":
            mode, turn = int(value[0], 16), int(value[1], 16)
            axis.is_goto, axis.is_fast = mode in (0, 2), mode in (0, 3)
            axis.direction, axis.target = (-1 if turn & 1 else 1), None
        elif letter == "H":
            axis.distance = _to_number(value)
        elif letter == "S":
            axis.target = float(_to_number(value))
        elif letter == "E":
            self._set_count(axis, float(_to_number(value)))
        elif letter == "I":
            axis.period = _to_number(value)
        return "="  # M, where the brake begins, is this program's own choice

    def _set_count(self, axis: Axis, count: float) -> None:
        """Set an axis's count, and keep a turn that this takes out of it."""
        start, axis.slewed_from = axis.slewed_from, None
        if start is not None and abs(count - start) <= RESTORE_SLACK_STEPS:
            axis.hidden_steps += axis.position - count
            self._on_hidden(self.axes["1"].hidden_steps, self.axes["2"].hidden_steps)
        axis.position = count


def read_hidden_steps(path: Path) -> tuple[float, float]:
    """Read the steps that the motors turned and their counts do not show.

    Parameters
    ----------
    path : `pathlib.Path`
        The file of ``--hidden-steps``.

    Returns
    -------
    ra_steps, dec_steps : `float`
        Each motor's own place is its count and this. 0 without the file.
    """
    try:
        ra, dec = (float(part) for part in path.read_text(encoding="ascii").split())
    except OSError, ValueError:
        return 0.0, 0.0
    return ra, dec


def _write_hidden_steps(path: Path, ra_steps: float, dec_steps: float) -> None:
    """Write the file of `read_hidden_steps`, whole or not at all."""
    part = path.with_name(f"{path.name}.part")
    part.write_text(f"{ra_steps} {dec_steps}\n", encoding="ascii")
    part.replace(path)


def _stop_short_of_park(axis: Axis) -> None:
    """End a move to the park position early, when the fault asks for it."""
    if not axis.park_short_steps or abs(axis.target - PARK_DEC_STEPS) > 2.0:
        return
    way = axis.target - axis.position
    short = min(axis.park_short_steps, abs(way))
    axis.target -= short if way > 0 else -short


def _serve(port: int, driver_side: int, controller: MotorController) -> None:
    """Answer on the port until it closes.

    The driver opens its side for itself alone. That would last after it lets
    go, because this program keeps the side open, and the driver could never
    connect again. So it is lifted once the driver talks.
    """
    waiting = b""
    while True:
        try:
            waiting += os.read(port, 256)
        except OSError:
            time.sleep(0.1)  # no driver has the port open
            continue
        import fcntl  # only on Linux, like the serial port
        import termios

        fcntl.ioctl(driver_side, termios.TIOCNXCL)
        while b"\r" in waiting:
            line, waiting = waiting.split(b"\r", 1)
            command = line.decode("ascii", "replace").strip()
            if command.startswith(":"):
                os.write(port, f"{controller.answer(command[1:])}\r".encode("ascii"))


def main(arguments: list[str] | None = None) -> int:
    """Run the program.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 when it was asked to stop.
    """
    parser = argparse.ArgumentParser(description="Play the motors of a Star Adventurer GTi.")
    parser.add_argument("--link", type=Path, required=True, help="the name for the serial port")
    parser.add_argument("--hidden-steps", type=Path, help="the file for turns that the counts do not show")
    options = parser.parse_args(arguments)
    # Before the thread starts, so that no thread takes the signal instead.
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})
    port, driver_side = os.openpty()
    import tty  # only on Linux, like the serial port

    tty.setraw(driver_side)
    options.link.unlink(missing_ok=True)
    options.link.symlink_to(os.ttyname(driver_side))
    # The driver side stays open here, so a driver that restarts finds it.
    write = functools.partial(_write_hidden_steps, options.hidden_steps)
    if options.hidden_steps is not None:
        write(0.0, 0.0)
    controller = MotorController(
        park_short_deg=Trouble.from_environment().park_short_deg,
        on_hidden=write if options.hidden_steps is not None else lambda ra, dec: None,
    )
    threading.Thread(target=_serve, args=(port, driver_side, controller), daemon=True).start()
    try:
        signal.sigwait({signal.SIGTERM, signal.SIGINT})
    finally:
        options.link.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
