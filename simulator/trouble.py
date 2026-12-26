"""Purpose: Faults of the real telescope that a test can turn on.

Description: Each one was seen in the real logs. All are off unless
``ASTROMETRICS_SIMULATOR_TROUBLE`` names them before the simulator starts, for
example ``dec-home=5.3,ra-play=29,filter-focus=53``.

- ``dec-home`` (degrees): the telescope was turned away from its home mark in
  declination when the mount was switched on. The mount then points off by
  this much, and by as much to the other side after it changes sides. On
  3 October 2026 it was about 5.3: the first solve was 319 arcmin off, and
  639 arcmin after each change of side.
- ``ra-play`` (arcminutes): the right ascension axis has play. After the motor
  turns the other way it runs this far before the telescope follows. On 2 and
  4 October 2026 it was about 29, which tracking takes 116 s to close.
- ``filter-focus`` (focuser steps): the Spectroscopy filter focuses this much
  higher than Luminance. Nine pairs of real autofocus runs gave 53.

The first two need the real mount's driver (`simulator.mount_driver`). With
either, the random pointing errors are off, so that a test sees this fault
alone.
"""

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

__all__ = ["TROUBLE_VARIABLE", "Trouble"]

TROUBLE_VARIABLE = "ASTROMETRICS_SIMULATOR_TROUBLE"
_NAMES = {"dec-home": "dec_home_deg", "ra-play": "ra_play_arcmin", "filter-focus": "filter_focus_steps"}


@dataclass(frozen=True)
class Trouble:
    """The faults that are on, with their sizes; 0 is off."""

    dec_home_deg: float = 0.0
    ra_play_arcmin: float = 0.0
    filter_focus_steps: float = 0.0

    @property
    def moves_the_aim(self) -> bool:
        """Whether a fault makes the mount point wrong."""
        return bool(self.dec_home_deg or self.ra_play_arcmin)

    @classmethod
    def from_text(cls, text: str) -> Trouble:
        """Read the faults.

        Parameters
        ----------
        text : `str`
            ``name=number`` pairs with commas between.

        Returns
        -------
        trouble : `Trouble`
            The faults named.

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
            if not math.isfinite(value) or (value < 0 and name.strip() == "ra-play"):
                raise ValueError(f"{name.strip()} cannot be {number.strip()}.")
            values[_NAMES[name.strip()]] = value
        return cls(**values)

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> Trouble:
        """Read the faults from the environment.

        Returns
        -------
        trouble : `Trouble`
            None on without `TROUBLE_VARIABLE`.
        """
        return cls.from_text((os.environ if environ is None else environ).get(TROUBLE_VARIABLE, ""))
