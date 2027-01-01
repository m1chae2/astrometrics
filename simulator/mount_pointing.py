"""Purpose: Make the real mount's driver point as wrongly as the real mount.

Description: `simulator.motor_controller` turns its motors perfectly, so the
driver always knows where the telescope points. A real telescope does not
point where the motors say. This module works out where it would point, and
shifts the picture of the simulated main camera to there
(``SIM_POINTING_OFFSET``). The mount's own report stays as the driver gives
it, as at the telescope: only a solved picture shows the error.

The true direction comes from the motors' steps, not from the reported
position, so a sync (the driver learns the solved position) moves the report
and not the picture. It also follows a turn that the driver hid from the step
count (`simulator.motor_controller`): the report stays, and the motor, with
the play behind it, has moved.

Three kinds of error are possible:

- Random: a new offset for each new destination, from the recorded first
  attempts (`simulator.goto_scatter`). A destination is what a program asked
  for. The place that the driver reports does not count, because it jumps
  when the driver uses another of its syncs.
- The fault ``dec-home`` of `simulator.trouble`: a wrong home position in
  declination. It replaces the random errors.
- The play in the gears (`simulator.mount_play`), on unless it is turned off.

The first two are a property of the main camera simulator. The guide camera
has no such property, and it must see the play too, or PHD2 would never lose
the star. So the play is written as the true position (``EQUATORIAL_PE``,
offered by `simulator.mount_extras`), which both cameras draw. The main
camera adds its shift on top. With the play off, the guide camera shows the
stars of the reported position, which only matters for which star is guided
on.
"""

import math
import threading
import time
from collections.abc import Callable, Mapping

import numpy as np

from simulator.goto_scatter import NEW_DESTINATION_DEGREES, GotoScatterSettings, separation_degrees
from simulator.mount_driver import REAL_MOUNT
from simulator.mount_extras import TRUE_PLACE_PROPERTY
from simulator.mount_play import PLAY_SEED, GearPlay
from simulator.trouble import Trouble

__all__ = ["DRIVER_STEPS", "SMALLEST_STEP_COUNT", "MountPointing", "position_from_steps"]

#: Steps for one turn of each axis, and the count at home for the first.
DRIVER_STEPS = (3_628_800, 2_903_040)
STEP_ORIGIN = 0x800000
#: The real mount counts its steps from the middle of 24 bits. A smaller count
#: than this is not a real one: the driver shows made-up counts just after it
#: connects.
SMALLEST_STEP_COUNT = 1_000_000.0
#: Seconds between two looks at the mount.
POLL_SECONDS = 1.0
#: Seconds between two looks while the gears have play. The guide camera draws
#: the true position when an exposure begins, so it must be newer than the
#: guide pulse before it (the gap between guide pictures is 0.6 s).
PLAY_POLL_SECONDS = 0.25
#: The true position is written again after this many seconds, for a camera
#: that was connected after it was last written.
REPEAT_SECONDS = 5.0
#: A shift smaller than this (degrees) is not written again.
SMALLEST_CHANGE_DEGREES = 1.0 / 3600.0
_ELEMENTS = {
    "ra": "EQUATORIAL_EOD_COORD.RA",
    "dec": "EQUATORIAL_EOD_COORD.DEC",
    "target_ra": "TARGET_EOD_COORD.RA",
    "target_dec": "TARGET_EOD_COORD.DEC",
    "state": "EQUATORIAL_EOD_COORD._STATE",
    "raw_ra": "ALIGNTELESCOPECOORDS.ALIGNTELESCOPE_RA",
    "raw_dec": "ALIGNTELESCOPECOORDS.ALIGNTELESCOPE_DE",
    "ra_steps": "CURRENTSTEPPERS.RAStepsCurrent",
    "dec_steps": "CURRENTSTEPPERS.DEStepsCurrent",
}
_OFFSET = "CCD Simulator.SIM_POINTING_OFFSET.SIM_OFFSET_RA;SIM_OFFSET_DE"
_TRUE_PLACE = f"{REAL_MOUNT}.{TRUE_PLACE_PROPERTY}.RA_PE;DEC_PE"


def position_from_steps(ra_steps: float, dec_steps: float) -> tuple[float, float]:
    """Turn step counts into a direction, as the driver does in the north.

    Parameters
    ----------
    ra_steps, dec_steps : `float`
        The counts of the two motors.

    Returns
    -------
    hour_angle_hours, dec_deg : `float`
        Where the telescope points.
    """
    from_meridian = (-(ra_steps - STEP_ORIGIN) / DRIVER_STEPS[0] * 24.0 + 6.0) % 24.0
    dec = (dec_steps - STEP_ORIGIN) / DRIVER_STEPS[1] * 360.0 % 360.0
    if 90.0 < dec <= 270.0:
        return (12.0 - from_meridian + 12.0) % 24.0 - 12.0, 180.0 - dec
    return (-from_meridian + 12.0) % 24.0 - 12.0, dec - 360.0 if dec > 270.0 else dec


def _wrap_degrees(angle: float) -> float:
    """Bring an angle between -180 and 180 degrees.

    Returns
    -------
    angle : `float`
        The same direction.
    """
    return (angle + 180.0) % 360.0 - 180.0


class MountPointing:
    """Draws the cameras' sky where the telescope would point.

    Parameters
    ----------
    read_all : `~collections.abc.Callable`
        Reads several INDI elements at one moment: takes their names and
        gives the values it found, by name.
    write : `~collections.abc.Callable`
        Sets INDI elements from ``device.property.element=value`` texts, and
        gives `False` when the device has no such property.
    scatter : `~simulator.goto_scatter.GotoScatterSettings`, optional
        The size of the random errors. Default: none.
    trouble : `~simulator.trouble.Trouble`, optional
        How the mount misbehaves. Default: the play of the real one. A fault
        that moves the aim replaces the random errors.
    clock : `~collections.abc.Callable`, optional
        Gives the time in seconds. A test uses a clock of its own.
    seed : `int`, optional
        The seed of the play's draws.
    hidden : `~collections.abc.Callable`, optional
        Gives the steps of both axes that the motors turned and the counts do
        not show (`simulator.motor_controller.read_hidden_steps`). Default:
        none.

    Attributes
    ----------
    play : `~simulator.mount_play.GearPlay` or `None`
        The play of the gears; `None` for a mount without.
    draws : `list` [`tuple` [`float`, `float`]]
        The random errors so far, in arcseconds (right ascension as an angle
        on the sky, declination), the newest last.
    """

    def __init__(
        self,
        read_all: Callable[[list[str]], Mapping[str, str]],
        write: Callable[..., object],
        scatter: GotoScatterSettings | None = None,
        trouble: Trouble | None = None,
        clock: Callable[[], float] = time.monotonic,
        seed: int = PLAY_SEED,
        hidden: Callable[[], tuple[float, float]] = lambda: (0.0, 0.0),
    ) -> None:
        self._read_all = read_all
        self._write = write
        self._trouble = trouble or Trouble()
        self._scatter = None if self._trouble.moves_the_aim else scatter
        self._random = np.random.default_rng(scatter.seed if scatter else None)
        self._clock = clock
        self._hidden = hidden
        self.play = (
            GearPlay(self._trouble.ra_play_arcmin, self._trouble.dec_play_arcsec, seed)
            if self._trouble.has_play
            else None
        )
        self._bias = (0.0, 0.0)
        self._destination: tuple[float, float] | None = None
        self._was_busy = False
        self._written: tuple[float, float] | None = None
        self._place: tuple[float, float] | None = None
        self._placed_at = 0.0
        self.draws: list[tuple[float, float]] = []

    def check(self) -> tuple[float, float] | None:
        """Look at the mount once and move the pictures if they must move.

        Returns
        -------
        offset : `tuple` [`float`, `float`] or `None`
            The shift in degrees of right ascension and declination, or
            `None` when the mount did not answer.
        """
        names = {key: f"{REAL_MOUNT}.{element}" for key, element in _ELEMENTS.items()}
        found = self._read_all(list(names.values()))
        try:
            now = {key: float(found[name]) for key, name in names.items() if key != "state"}
        except KeyError, ValueError:
            return None
        if not all(math.isfinite(value) for value in now.values()):
            return None
        if min(now["ra_steps"], now["dec_steps"]) < SMALLEST_STEP_COUNT:
            return None  # the mount has just connected: no jump of its motors
        hour_angle, dec = position_from_steps(now["ra_steps"], now["dec_steps"])
        true_hour_angle, true_dec = position_from_steps(
            now["ra_steps"],
            now["dec_steps"] + self._trouble.dec_home_deg / 360.0 * DRIVER_STEPS[1],
        )
        # What the syncs added to the driver's own position.
        learned = (_wrap_degrees((now["ra"] - now["raw_ra"]) * 15.0), now["dec"] - now["raw_dec"])
        is_busy = found.get(names["state"]) == "Busy"
        landed, self._was_busy = self._was_busy and not is_busy, is_busy
        if landed and self._scatter is not None:
            self._draw((now["target_ra"], now["target_dec"]), learned)
        offset = (
            _wrap_degrees((hour_angle - true_hour_angle) * 15.0 + self._bias[0] - learned[0]),
            true_dec - dec + self._bias[1] - learned[1],
        )
        if self._written is None or any(
            abs(new - old) >= SMALLEST_CHANGE_DEGREES for new, old in zip(offset, self._written, strict=True)
        ):
            self._write(f"{_OFFSET}={offset[0]:.6f};{offset[1]:.6f}")
            self._written = offset
        hidden = self._hidden()
        # A perfect mount needs the true position only once its motors hid a
        # turn, and then it is kept up to date.
        if self.play is not None or any(hidden) or self._place is not None:
            self._show_true_place(now, is_busy, hour_angle, dec, hidden)
        return offset

    def _show_true_place(
        self,
        now: Mapping[str, float],
        is_busy: bool,
        hour_angle: float,
        dec: float,
        hidden: tuple[float, float],
    ) -> None:
        """Write where the telescope points, with its motors and their play."""
        moment = self._clock()
        ra_motor, dec_motor = now["ra_steps"] + hidden[0], now["dec_steps"] + hidden[1]
        ra_gap, dec_lag = 0.0, 0.0
        if self.play is not None:
            ra_gap, dec_lag = self.play.follow(ra_motor, dec_motor, is_busy, moment)
        played_hour_angle, played_dec = position_from_steps(ra_motor + ra_gap, dec_motor - dec_lag)
        place = (
            (now["ra"] + _wrap_degrees((hour_angle - played_hour_angle) * 15.0) / 15.0) % 24.0,
            max(-90.0, min(90.0, now["dec"] + played_dec - dec)),
        )
        if (
            self._place is not None
            and moment - self._placed_at < REPEAT_SECONDS
            and abs(_wrap_degrees((place[0] - self._place[0]) * 15.0)) < SMALLEST_CHANGE_DEGREES
            and abs(place[1] - self._place[1]) < SMALLEST_CHANGE_DEGREES
        ):
            return
        if self._write(f"{_TRUE_PLACE}={place[0]:.8f};{place[1]:.8f}") is not False:
            self._place, self._placed_at = place, moment

    def _draw(self, place: tuple[float, float], learned: tuple[float, float]) -> None:
        """Draw a new error when the mount came to a new destination."""
        if self._destination is not None and (
            separation_degrees(self._destination, place) < NEW_DESTINATION_DEGREES
        ):
            return
        self._destination = place
        settings = self._scatter
        error = (
            float(self._random.normal(settings.mean_ra_arcsec, settings.sigma_ra_arcsec)),
            float(self._random.normal(settings.mean_dec_arcsec, settings.sigma_dec_arcsec)),
        )
        self.draws.append(error)
        cosine = max(math.cos(math.radians(place[1])), 0.05)
        self._bias = (error[0] / 3600.0 / cosine + learned[0], error[1] / 3600.0 + learned[1])

    def watch(self, stop_event: threading.Event) -> None:
        """Look again and again until stopped.

        Parameters
        ----------
        stop_event : `threading.Event`
            Set to end the watch.
        """
        pause = POLL_SECONDS if self.play is None else PLAY_POLL_SECONDS
        while not stop_event.is_set():
            self.check()
            stop_event.wait(pause)
