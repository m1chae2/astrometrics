"""Purpose: The play in the gears of the real mount, as it was measured.

Description: The motors of `simulator.motor_controller` turn perfectly, and
the driver reports where they stand. The real telescope does not follow its
motors exactly, because both axes have play. `GearPlay` follows the motors'
step counts and gives how far the telescope is behind them.
`simulator.mount_pointing` draws that in both cameras' pictures. The mount's
own report stays as it is: it says "tracking" all the time, as at the
telescope.

**East and west.** While the mount tracks, its right ascension motor counts
up, toward the west (on 29 December 2026 the record gained 42 steps each
second, and every slew to the west added steps). A move east counts down.

**Right ascension**, 30 arcminutes of play:

* A move east turns the motor back through the gap first. So the telescope
  ends up to 30' behind, west of where the mount says it points. The next
  alignment sees this and moves east once more, as on Alhena.
* After that slew the telescope still goes with the motor, for 50 to 110
  seconds. Friction carries it.
* Then it stands still while the motor turns west through the gap: about 2
  minutes at tracking speed, less while the guider also pushes west. The sky
  goes on, so a star slides 15 arcseconds a second, times cos(declination).
* Then it follows again. A target that had been centered is now left 30' to
  the west: the telescope points east of it.
* A slew west closes as much of the gap as it turns. After a last move of 30'
  or more to the west, nothing happens.

**Declination**, 39 arcseconds of play:

* A motor turned the other way runs through the play before the telescope
  follows, for a slew and for a guide pulse alike.
* In the two minutes after a slew, the telescope drifts 2 to 11 arcseconds,
  in the direction of the last declination move that was larger than the play.

The numbers come from the motor steps, the guide log and the Ekos records of
29 December 2026 (GitHub issue 378). The times and drifts are drawn from a
seeded generator, so the same seed and the same moves give the same night.
"""

import numpy as np

from simulator.motor_controller import STEPS_PER_TURN

__all__ = ["CARRY_SECONDS", "DRIFT_ARCSEC", "DRIFT_SECONDS", "PLAY_SEED", "GearPlay"]

#: The seed of the draws.
PLAY_SEED = 378
#: How long the telescope still goes with the motor after a slew, in seconds:
#: the shortest and longest. Ekos records since August 2025 (most stops begin
#: 55 to 106 seconds after guiding starts) and Alhena on 29 December 2026
#: (76 seconds after guiding started).
CARRY_SECONDS = (50.0, 110.0)
#: How far the declination drifts after a slew, in arcseconds: the smallest
#: and largest of 29 December 2026.
DRIFT_ARCSEC = (2.0, 11.0)
#: The drift takes this long, in seconds.
DRIFT_SECONDS = 120.0
#: One turn of the sky, in seconds (a sidereal day).
SIDEREAL_DAY_SECONDS = 86164.09
#: The driver reports the steps in lumps, so one look can hold several seconds
#: of tracking or of a guide pulse, and the next none. A change of up to this
#: many steps (2 arcminutes, 9 seconds of tracking) is therefore no slew while
#: the mount says that it is not slewing.
SLEW_STEPS = 400.0
#: A change of this many steps to the east is still no slew.
EAST_SLACK = 20.0


class GearPlay:
    """How far the telescope is behind its motors.

    Parameters
    ----------
    ra_play_arcmin : `float`
        The play of the right ascension axis; 0 for none.
    dec_play_arcsec : `float`
        The play of the declination axis; 0 for none, which also ends the
        drift.
    seed : `int`, optional
        The seed of the draws.

    Attributes
    ----------
    ra_gap_steps : `float`
        The telescope is this many steps west of the right ascension motor,
        from 0 (it follows) to the whole play.
    dec_lag_steps : `float`
        The telescope's declination is the motor's count less this, from 0 to
        the whole play.
    """

    def __init__(self, ra_play_arcmin: float, dec_play_arcsec: float, seed: int = PLAY_SEED) -> None:
        self._ra_play = ra_play_arcmin / 60.0 / 360.0 * STEPS_PER_TURN["1"]
        self._dec_steps_per_arcsec = STEPS_PER_TURN["2"] / 360.0 / 3600.0
        self._dec_play = dec_play_arcsec * self._dec_steps_per_arcsec
        self._random = np.random.default_rng(seed)
        self.ra_gap_steps = 0.0
        self.dec_lag_steps = 0.0
        self._last: tuple[float, float, float] | None = None
        # Nothing opens until the mount was once seen not slewing: a session
        # starts with a telescope that has tracked for a while.
        self._is_settled = False
        self._was_slewing = False
        self._carried_until = 0.0
        self._slew_ra_steps = 0.0
        self._slew_dec_steps = 0.0
        self._dec_direction = 0
        self._drift_steps = 0.0
        self._drift_from = 0.0
        self._drifted = 0.0

    def follow(self, ra_steps: float, dec_steps: float, is_slewing: bool, now: float) -> tuple[float, float]:
        """Follow the motors up to now.

        Parameters
        ----------
        ra_steps, dec_steps : `float`
            The counts of the two motors.
        is_slewing : `bool`
            Whether the mount says that it is slewing. A move east, or a jump
            of more than `SLEW_STEPS`, counts as a slew too: a slew can fall
            between two looks.
        now : `float`
            The time in seconds, on a clock that only counts forward.

        Returns
        -------
        ra_gap_steps, dec_lag_steps : `float`
            See the attributes.
        """
        last, self._last = self._last, (ra_steps, dec_steps, now)
        if last is None or not self._is_settled:
            self._is_settled = not is_slewing
            return self.ra_gap_steps, self.dec_lag_steps
        ra_moved, dec_moved = ra_steps - last[0], dec_steps - last[1]
        tracked = STEPS_PER_TURN["1"] / SIDEREAL_DAY_SECONDS * (now - last[2])
        jump = max(SLEW_STEPS, 3.0 * tracked)
        slewing = (
            is_slewing or ra_moved < -max(EAST_SLACK, tracked) or ra_moved > jump or abs(dec_moved) > jump
        )
        if slewing:
            self._push(ra_moved, dec_moved)
            self._slew_ra_steps += ra_moved
            self._slew_dec_steps += dec_moved
        elif self._was_slewing:
            # The end of the slew's motion, with the tracking that the driver
            # has counted since, up to some seconds of it. The axis goes with
            # that tracking, so it closes no gap. After a slew to the east,
            # all of a westward count is tracking.
            if self._slew_ra_steps < 0.0:
                ra_moved = min(ra_moved, 0.0)
            self._push(ra_moved - min(max(ra_moved, 0.0), tracked), dec_moved)
            self._slew_dec_steps += dec_moved
            self._end_slew(now)
        else:
            is_carried = now < self._carried_until
            self._push(0.0 if is_carried else ra_moved, dec_moved)
            self._drift(now)
        self._was_slewing = slewing
        return self.ra_gap_steps, self.dec_lag_steps

    def _push(self, ra_moved: float, dec_moved: float) -> None:
        """Let each motor run through its play, and then take its axis."""
        self.ra_gap_steps = min(max(self.ra_gap_steps - ra_moved, 0.0), self._ra_play)
        self.dec_lag_steps = min(max(self.dec_lag_steps + dec_moved, 0.0), self._dec_play)

    def _end_slew(self, now: float) -> None:
        """Draw how long the axis goes with the motor, and the drift."""
        if abs(self._slew_dec_steps) > self._dec_play:
            self._dec_direction = 1 if self._slew_dec_steps > 0 else -1
        self._slew_ra_steps = self._slew_dec_steps = 0.0
        self._carried_until = now + float(self._random.uniform(*CARRY_SECONDS))
        drift = float(self._random.uniform(*DRIFT_ARCSEC)) * self._dec_steps_per_arcsec
        self._drift_steps = drift * self._dec_direction
        self._drift_from, self._drifted = now, 0.0

    def _drift(self, now: float) -> None:
        """Let the declination axis drift as far as it has by now."""
        so_far = self._drift_steps * min(1.0, (now - self._drift_from) / DRIFT_SECONDS)
        # The axis moves by itself, inside the play.
        self.dec_lag_steps = min(max(self.dec_lag_steps - (so_far - self._drifted), 0.0), self._dec_play)
        self._drifted = so_far
