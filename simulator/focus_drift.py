"""Purpose: Let the simulated telescope lose focus as the air cools.

Description: The INDI simulators already do most of this. The camera
simulator draws wider stars the further the focuser is from its best focus
(``SIM_FOCUSING``), and the focuser simulator has a temperature that the
camera writes into each frame (``FOCUSTEM``). Neither one changes on its
own. This module changes them: it lowers the temperature as a night goes on
and moves the best focus with it, so that a new autofocus is needed.

The camera simulator computes a new star width only when it hears from the
focuser (``ccd_simulator.cpp``, ``ISSnoopDevice``). Reading the focuser's
position makes the focuser send its properties again, which the camera also
hears. So nothing here moves the focuser after the start, and an autofocus
that is running is not disturbed.

What is not real:

- The star width grows with the square of the distance from best focus. A
  real telescope's grows in a straight line far from focus, so very distant
  positions give stars that are too wide.
- A defocused star stays a round blur. A real one looks like a ring.
- Only the Spectroscopy filter focuses elsewhere (``filter-focus`` of
  `simulator.trouble`). No spectra are drawn, so its stars are sharpest where
  the real spectra are.
- The temperature falls at one steady rate.
"""

import math
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

CAMERA = "CCD Simulator"
FOCUSER = "Focuser Simulator"
WHEEL = "Filter Simulator"
SPECTROSCOPY = "Spectroscopy"
POSITION = f"{FOCUSER}.ABS_FOCUS_POSITION.FOCUS_ABSOLUTE_POSITION"
TEMPERATURE = f"{FOCUSER}.FOCUS_TEMPERATURE.TEMPERATURE"
SEEING = f"{CAMERA}.SIM_FOCUSING.SIM_SEEING"

#: Focuser steps the best focus moves per degree C when the recorded nights
#: give no value. Measured on 44 recorded autofocus curves
#: (``spectral_focus_sweep``). Positive: colder air needs a lower position.
FALLBACK_STEPS_PER_C = 7.2
#: How much a star's half-flux radius grows, in main camera pixels per focuser
#: step, far from focus. Median of 54 recorded Ekos autofocus curves
#: (2026-12-24; middle two thirds 0.035 to 0.039).
HALF_FLUX_PIXELS_PER_STEP = 0.036
#: The simulator's curve matches the real one at this distance from best
#: focus. Ekos's recorded runs sample about 100 steps to each side.
MATCH_STEPS = 100
#: The focuser position that is in focus at the start, and the temperature
#: then. From the same curves: the L filter's best focus at 15 C.
START_POSITION = 29860
START_TEMPERATURE_C = 15.0
#: How fast the focuser temperature falls, in degrees C per hour: the median
#: of 10 recorded nights (frame headers).
COOLING_C_PER_HOUR = 1.5
#: The temperature stops falling this far below the start. The widest fall in
#: a recorded night was 10 C.
LARGEST_FALL_C = 10.0
#: An environment variable that makes the night pass faster, for a short
#: test: 20 makes the temperature fall 20 times as fast.
SPEED_UP_VARIABLE = "ASTROMETRICS_SIMULATOR_FOCUS_SPEED_UP"
#: Seconds between two updates of the temperature and the best focus.
UPDATE_SECONDS = 5.0


def speed_up_from(environ: Mapping[str, str] | None = None) -> float:
    """Read how much faster than real time the temperature falls.

    Parameters
    ----------
    environ : `~collections.abc.Mapping`, optional
        The environment. Default: this process's.

    Returns
    -------
    speed_up : `float`
        `SPEED_UP_VARIABLE` as a number of 0 or more (0 holds the temperature
        still). 1 when it is missing or not such a number.
    """
    text = (os.environ if environ is None else environ).get(SPEED_UP_VARIABLE, "")
    try:
        value = float(text)
    except ValueError:
        return 1.0
    return value if value >= 0 and math.isfinite(value) else 1.0


def focus_scale(seeing_arcsec: float, pixel_scale_arcsec: float) -> int:
    """Give the camera simulator's ``SIM_FOCUS_MAX`` for realistic star sizes.

    The simulator draws a width of
    ``seeing + 0.5625 * (20 * distance / SIM_FOCUS_MAX) ** 2`` arcseconds. A
    real star's width is close to ``hypot(seeing, growth * distance)``, with a
    growth of twice the half-flux radius's. This makes the two agree at
    `MATCH_STEPS`.

    Parameters
    ----------
    seeing_arcsec : `float`
        The star width in focus, in arcseconds.
    pixel_scale_arcsec : `float`
        The main camera's arcseconds per pixel.

    Returns
    -------
    maximum : `int`
        The value for ``SIM_FOCUS_MAX``.
    """
    growth = 2.0 * HALF_FLUX_PIXELS_PER_STEP * pixel_scale_arcsec
    extra = math.hypot(seeing_arcsec, growth * MATCH_STEPS) - seeing_arcsec
    return round(20 * MATCH_STEPS * math.sqrt(0.5625 / extra))


@dataclass(frozen=True)
class FocusDriftSettings:
    """What the drift needs to know.

    Parameters
    ----------
    steps_per_c : `float`
        Focuser steps the best focus moves per degree C.
    pixel_scale_arcsec : `float`
        The main camera's arcseconds per pixel.
    speed_up : `float`, optional
        How many times faster than real time the temperature falls.
    spectroscopy_steps : `float`, optional
        How much higher the Spectroscopy filter focuses than the others;
        negative is lower.
    """

    steps_per_c: float
    pixel_scale_arcsec: float
    speed_up: float = 1.0
    spectroscopy_steps: float = 0.0

    def temperature_c(self, elapsed_s: float) -> float:
        """Give the focuser temperature some time after the start.

        Parameters
        ----------
        elapsed_s : `float`
            Seconds since the start.

        Returns
        -------
        temperature : `float`
            Degrees C.
        """
        fall = COOLING_C_PER_HOUR * self.speed_up * elapsed_s / 3600.0
        return START_TEMPERATURE_C - min(fall, LARGEST_FALL_C)

    def best_position(self, temperature_c: float) -> int:
        """Give the focuser position that is in focus at a temperature.

        Parameters
        ----------
        temperature_c : `float`
            Degrees C.

        Returns
        -------
        position : `int`
            Focuser steps.
        """
        return round(START_POSITION + self.steps_per_c * (temperature_c - START_TEMPERATURE_C))


class FocusDrift:
    """Change the simulators' temperature and best focus as time passes.

    Parameters
    ----------
    settings : `FocusDriftSettings`
        The drift's numbers.
    get : `~collections.abc.Callable`
        Reads one INDI element as text, empty when it cannot be read.
    set_values : `~collections.abc.Callable`
        Sets INDI elements, each given as ``name=value``.
    clock : `~collections.abc.Callable`, optional
        Gives the time in seconds.
    """

    def __init__(
        self,
        settings: FocusDriftSettings,
        get: Callable[[str], str],
        set_values: Callable[..., object],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Keep the settings; nothing runs yet."""
        self.settings = settings
        self._get = get
        self._set = set_values
        self._clock = clock
        self._started: float | None = None

    def start(self) -> bool:
        """Put the focuser in focus and begin the night.

        Returns
        -------
        started : `bool`
            `False` (a status) when the camera simulator's seeing could not
            be read. The focus then stays as the simulators have it.
        """
        try:
            seeing = float(self._get(SEEING))
        except ValueError:
            return False
        maximum = focus_scale(seeing, self.settings.pixel_scale_arcsec)
        self._set(f"{CAMERA}.SIM_FOCUSING.SIM_FOCUS_MAX={maximum}")
        self._set(f"{POSITION}={START_POSITION}")
        self._started = self._clock()
        self.update()
        return True

    def update(self) -> None:
        """Set the temperature and best focus for the time now."""
        if self._started is None:
            return
        temperature = self.settings.temperature_c(self._clock() - self._started)
        self._set(f"{TEMPERATURE}={temperature:.2f}")
        best = self.settings.best_position(temperature)
        if self.settings.spectroscopy_steps and self._filter() == SPECTROSCOPY:
            best = round(best + self.settings.spectroscopy_steps)
        self._set(f"{CAMERA}.SIM_FOCUSING.SIM_FOCUS_POSITION={best}")
        # Reading the position makes the focuser send it again, and the camera
        # then computes its star width anew.
        self._get(POSITION)

    def _filter(self) -> str:
        """Read the name of the filter in place.

        Returns
        -------
        name : `str`
            Empty when the wheel does not answer.
        """
        try:
            slot = round(float(self._get(f"{WHEEL}.FILTER_SLOT.FILTER_SLOT_VALUE")))
        except ValueError:
            return ""
        return self._get(f"{WHEEL}.FILTER_NAME.FILTER_SLOT_NAME_{slot}")

    def watch(self, stop_event: threading.Event) -> None:
        """Update every `UPDATE_SECONDS` until stopped.

        Parameters
        ----------
        stop_event : `threading.Event`
            Set to end the loop.
        """
        while not stop_event.wait(UPDATE_SECONDS):
            self.update()
