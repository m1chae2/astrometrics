"""Purpose: How the telescope misbehaves, and the faults a test can turn on.

Description: Each one was seen at the real telescope.
``ASTROMETRICS_SIMULATOR_TROUBLE`` changes them before the simulator starts,
as ``name=number`` pairs, for example ``dec-home=5.3,clock=-349200``.

On without being named, because the real telescope always does this:

- ``ra-play`` (arcminutes, 30): the right ascension axis has play
  (`simulator.mount_play`). 0 turns it off.
- ``dec-play`` (arcseconds, 39): the declination axis has play, and drifts
  after a slew (`simulator.mount_play`). 0 turns it off.
- ``filter-focus`` (focuser steps, -40): the Spectroscopy filter is sharpest
  this many steps from the other filters; negative is below. A focus sweep on
  29 December 2026 found the sharpest spectra about 40 steps below the star
  focus. 0 turns it off.

Off without being named:

- ``dec-home`` (degrees): the telescope was turned away from its home mark in
  declination when the mount was switched on. The mount then points off by
  this much, and by as much to the other side after it changes sides. On
  3 October 2026 it was about 5.3: the first solve was 319 arcmin off, and
  639 arcmin after each change of side. It also turns the random pointing
  errors off, so that a test sees this fault alone.
- ``park-short`` (degrees): parking stops this far short of the home position
  in declination, and the mount still says that it is parked. On 29 December
  2026 it was 29.
- ``polar-nan`` (1 is on): the mount reports its polar alignment error as "not
  a number", as on 29 December 2026.
- ``clock`` (seconds): the telescope computer's clock is wrong by this much;
  negative is behind. On 29 December 2026 it was -349200. Only what the app
  reads is changed (`simulator.clock_fault`); no clock of this computer is
  touched.
- ``guide-drop`` (seconds): the guide camera drops out this long after the
  night's first picture of the sky (`simulator.device_dropout`), as on
  30 December 2026. It stays away until somebody connects it.
- ``mount-drop`` (seconds): the same for the mount, which comes back saying
  that it is parked.
- ``computer-faults`` (1 is on): the telescope computer's log tells of a
  restart, a USB device that dropped out and low voltage
  (`simulator.computer_log`).

The play, ``dec-home``, ``park-short``, ``polar-nan`` and ``mount-drop`` need
the real mount's driver (`simulator.mount_driver`). `PERFECT_MOUNT` is the text
that turns the play off, for a test that needs a mount that follows its motors.

This module uses only the standard library, because
`simulator.motor_controller` reads it too.
"""

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

__all__ = [
    "DEC_PLAY_ARCSEC",
    "FILTER_FOCUS_STEPS",
    "PERFECT_MOUNT",
    "RA_PLAY_ARCMIN",
    "TROUBLE_VARIABLE",
    "Trouble",
]

TROUBLE_VARIABLE = "ASTROMETRICS_SIMULATOR_TROUBLE"
#: The play of the right ascension axis, in arcminutes. On 29 December 2026
#: the motor turned 5006 steps (0.50 degrees) while the telescope stood still,
#: and a correction of 0.52 degrees west closed the gap.
RA_PLAY_ARCMIN = 30.0
#: The play of the declination axis, in arcseconds: the middle value of the
#: motor's turn before the axis came back, over the runs of 29 December 2026
#: (19 to 54).
DEC_PLAY_ARCSEC = 39.0
#: The focuser steps from the other filters' best focus to the Spectroscopy
#: filter's. Negative is below. Focus sweep on gam Cas, 29 December 2026.
FILTER_FOCUS_STEPS = -40.0
#: The setting of `TROUBLE_VARIABLE` for a mount that follows its motors.
PERFECT_MOUNT = "ra-play=0,dec-play=0"
_NAMES = {
    "dec-home": "dec_home_deg",
    "ra-play": "ra_play_arcmin",
    "filter-focus": "filter_focus_steps",
    "dec-play": "dec_play_arcsec",
    "park-short": "park_short_deg",
    "polar-nan": "polar_nan",
    "clock": "clock_s",
    "guide-drop": "guide_drop_s",
    "mount-drop": "mount_drop_s",
    "computer-faults": "computer_faults",
}
#: The names whose value is a size, which cannot be negative.
_SIZES = ("ra-play", "dec-play", "park-short", "polar-nan", "guide-drop", "mount-drop", "computer-faults")


@dataclass(frozen=True)
class Trouble:
    """How the telescope misbehaves, with the sizes; 0 is off."""

    dec_home_deg: float = 0.0
    ra_play_arcmin: float = RA_PLAY_ARCMIN
    filter_focus_steps: float = FILTER_FOCUS_STEPS
    dec_play_arcsec: float = DEC_PLAY_ARCSEC
    park_short_deg: float = 0.0
    polar_nan: float = 0.0
    clock_s: float = 0.0
    guide_drop_s: float = 0.0
    mount_drop_s: float = 0.0
    computer_faults: float = 0.0

    @property
    def moves_the_aim(self) -> bool:
        """Whether a fault makes the mount point wrong for good."""
        return bool(self.dec_home_deg)

    @property
    def has_play(self) -> bool:
        """Whether an axis of the mount has play."""
        return bool(self.ra_play_arcmin or self.dec_play_arcsec)

    @property
    def needs_the_real_driver(self) -> bool:
        """Whether a fault that was turned on needs the real mount's driver."""
        return bool(self.dec_home_deg or self.park_short_deg or self.polar_nan or self.mount_drop_s)

    @classmethod
    def from_text(cls, text: str) -> Trouble:
        """Read what is named.

        Parameters
        ----------
        text : `str`
            ``name=number`` pairs with commas between.

        Returns
        -------
        trouble : `Trouble`
            The defaults, with the named values in place.

        Raises
        ------
        ValueError
            If a name is not known or its value is no number.
        """
        values = {}
        for part in filter(None, (item.strip() for item in text.split(","))):
            name, _, number = part.partition("=")
            if name.strip() not in _NAMES:
                raise ValueError(f"Unknown fault {name.strip()!r}. Known: {', '.join(_NAMES)}.")
            value = float(number)
            if not math.isfinite(value) or (value < 0 and name.strip() in _SIZES):
                raise ValueError(f"{name.strip()} cannot be {number.strip()}.")
            values[_NAMES[name.strip()]] = value
        return cls(**values)

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> Trouble:
        """Read the environment.

        Returns
        -------
        trouble : `Trouble`
            The defaults without `TROUBLE_VARIABLE`.
        """
        return cls.from_text((os.environ if environ is None else environ).get(TROUBLE_VARIABLE, ""))
