"""Purpose: Notice a mount axis that stopped moving while the mount tracks.

Description: A mount can report that it tracks while an axis stands still, for
example with free play in its gears. The guide star shows it, and
`AxisStopWatch` reads it from the guide readings of the polled status.

*Right ascension (RA).* A standing RA axis lets the sky turn past: the star
slides away at 15 arcseconds per second times the cosine of the declination.
Several readings in a row at about that speed, moving away, tell it. Close to
the celestial pole the slide is too slow to tell from ordinary errors.

*Declination (DEC).* DEC stands still while the mount tracks, so a stopped
axis shows only when the guider's corrections have no effect: it pushes one
way for longer than it takes to cross the play in the gears, and the error
does not come back.

The alert has the kind of "Guiding lost", so it is shown and sounded the same
way. It takes the place of "Guiding lost" and of the guider's warning that it
cannot correct that axis, so that one trouble is told once. It ends when the
star follows again, when the mount is parked, and when no reading has come for
a long time.
"""

import itertools
import math
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from astrometricslib.exceptions import InvalidArgumentError
from backend.services.coordinate_text import parse_coordinate_text
from backend.services.infrastructure.system_status_service import SystemAlert

SIDEREAL_ARCSEC_PER_SECOND = 15.041
"""How fast the sky turns, in arcseconds per second."""

SLOWEST_SLIDE_ARCSEC_PER_SECOND = 5.0
"""Below this speed of a standing RA axis, above 70 degrees declination, a
slide is not told apart from ordinary errors."""

SLIDE_SHARE_RANGE = (0.5, 1.5)
"""How far from the speed of the sky a slide may be, as a share of it. The
guider's own corrections take off up to about 0.4."""

SLIDE_INTERVALS = 2
"""Readings in a row, after the first, that must slide the same way. Far from
the pole the guider loses a sliding star after about two, so more would be
missed; 13 hours of recorded guiding gave no other such run of two."""

LONGEST_GAP_SECONDS = 15.0
"""Two readings further apart than this do not show a speed."""

DEC_PULSE_SECONDS = 15.0
"""Corrections one way, added up, that would move DEC by more than the play in
its gears (about 40 arcseconds) even at a slow guide speed."""

DEC_READINGS = 8
"""Fewest readings in a row to judge the DEC corrections by."""

DEC_ERROR_ARCSEC = 5.0
"""A DEC error below this is not a standing axis."""

DEC_KEPT_SHARE = 0.8
"""The later half of the readings must keep at least this share of the error
of the earlier half. Corrections that work shrink it far more."""

FOLLOW_INTERVALS = 5
"""Readings in a row, after the first, that show the star follows again."""

FOLLOW_SHARE = 0.25
"""An RA error that changes slower than this share of the sky's speed follows
again."""

FRESH_SECONDS = 60.0
"""A reading that came longer ago than this shows nothing new."""

SILENCE_SECONDS = 600.0
"""Without a new reading for this long the alert is taken down."""

SAME_TROUBLE_SECONDS = 90.0
"""How long after the star follows again an alert about the same trouble, made
from readings of that time, is still left out."""

_WARNING_CODES = {"RA": "ra_correction", "DEC": "dec_correction"}
"""The guider's warning that tells the same as each axis's alert."""


@dataclass(frozen=True)
class _Reading:
    """One guide reading."""

    time: float
    """Seconds on the guider's clock; only differences count."""
    ra: float
    dec: float
    """Errors in arcseconds."""
    dec_pulse_ms: float
    """The DEC correction, its sign the direction."""


def _readings(history: Any) -> list[_Reading]:
    """Read the measured guide readings of a polled status.

    A reading with no signal to noise is not measured on a star: it is worked
    out from the pulses the mount took, and shows nothing about an axis.

    Returns
    -------
    readings : `list` [`_Reading`]
        Oldest first; none when the history cannot be read.
    """
    try:
        return [
            _Reading(
                float(item["time"]),
                float(item["dra"]),
                float(item["ddec"]),
                float(item.get("pulse_dec") or 0.0),
            )
            for item in history or []
            if item.get("snr") is not None
        ]
    except AttributeError, KeyError, TypeError, ValueError:
        return []


def _speed(earlier: _Reading, later: _Reading) -> float | None:
    """Give how fast the RA error changes between two readings.

    Returns
    -------
    speed : `float` or `None`
        Arcseconds per second, or `None` when they are too far apart.
    """
    gap = later.time - earlier.time
    return (later.ra - earlier.ra) / gap if 0.0 < gap <= LONGEST_GAP_SECONDS else None


def _slide_start(readings: Sequence[_Reading], sky_speed: float) -> float | None:
    """Say since when the newest readings slide at the speed of the sky.

    Returns
    -------
    time : `float` or `None`
        The first reading of the slide, or `None` when there is none.
    """
    low, high = (share * sky_speed for share in SLIDE_SHARE_RANGE)
    count, direction, start = 0, 0.0, None
    for earlier, later in reversed(list(itertools.pairwise(readings))):
        speed = _speed(earlier, later)
        if speed is None or not low <= abs(speed) <= high or speed * later.ra <= 0:
            break
        if direction and speed * direction < 0:
            break
        count, direction, start = count + 1, speed, earlier.time
    return start if count >= SLIDE_INTERVALS else None


def _dec_stuck_start(readings: Sequence[_Reading]) -> float | None:
    """Say since when the DEC corrections have had no effect.

    Returns
    -------
    time : `float` or `None`
        The first reading of that time, or `None` when they work or none came.
    """
    run: list[_Reading] = []
    push = 0.0
    for reading in reversed(readings):
        if abs(reading.dec) < DEC_ERROR_ARCSEC or (
            run and (reading.dec * run[0].dec < 0 or run[-1].time - reading.time > LONGEST_GAP_SECONDS)
        ):
            break
        if reading.dec_pulse_ms * push < 0:
            break
        push = push or reading.dec_pulse_ms
        run.append(reading)
    run.reverse()
    if len(run) < DEC_READINGS or sum(abs(item.dec_pulse_ms) for item in run) < DEC_PULSE_SECONDS * 1000:
        return None
    half = len(run) // 2
    earlier = statistics.median(abs(item.dec) for item in run[:half])
    later = statistics.median(abs(item.dec) for item in run[half:])
    return run[0].time if later >= DEC_KEPT_SHARE * earlier else None


def _follows(axis: str, readings: Sequence[_Reading], sky_speed: float) -> bool:
    """Say whether the newest readings show the star following again.

    Returns
    -------
    follows : `bool`
        `False` also with too few readings to tell.
    """
    newest = readings[-FOLLOW_INTERVALS - 1 :]
    if len(newest) <= FOLLOW_INTERVALS:
        return False
    if axis == "DEC":
        return all(abs(reading.dec) < DEC_ERROR_ARCSEC for reading in newest)
    speeds = [_speed(earlier, later) for earlier, later in itertools.pairwise(newest)]
    return all(speed is not None and abs(speed) < FOLLOW_SHARE * sky_speed for speed in speeds)


class AxisStopWatch:
    """Follow the polled status and keep the alert for a standing axis.

    Only the background loop feeds it (through `TelescopeService.poll`).
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        clock : callable, optional
            Unix time in seconds, of this computer.
        """
        self._clock = clock
        # The newest reading seen, and when it came here.
        self._newest: float | None = None
        self._came_at = 0.0
        # Readings up to this one belong to a time that is over.
        self._over = 0.0
        # Readings up to this one are upset by an RA axis that stood.
        self._upset = 0.0
        # By axis: the alert, and the newest reading when it was raised.
        self._stops: dict[str, tuple[SystemAlert, float]] = {}
        # By axis: when the star followed again.
        self._followed_at: dict[str, float] = {}
        # Ids of other alerts that told this trouble.
        self._replaced: set[str] = set()

    def observe(self, status: dict[str, Any]) -> None:
        """Take in one polled telescope status.

        Parameters
        ----------
        status : `dict`
            ``tracking_status``, ``dec`` and ``guiding_history``, as
            `TelescopeService.get_status` gives them.
        """
        now = self._clock()
        readings = _readings(status.get("guiding_history"))
        if readings and readings[-1].time != self._newest:
            self._newest, self._came_at = readings[-1].time, now
        tracking = status.get("tracking_status")
        is_parked = tracking in ("Parked", "Parked elsewhere")
        if is_parked or (self._stops and now - self._came_at >= SILENCE_SECONDS):
            self._stops.clear()
            self._followed_at.clear()
            self._replaced.clear()
            self._over = self._newest or self._over
            return
        if tracking != "Tracking":
            # The mount says why the star slides. Readings of such a time
            # tell nothing of an axis, also once it tracks again.
            self._over = self._newest or self._over
            return
        if self._newest is None or now - self._came_at > FRESH_SECONDS:
            return
        readings = [reading for reading in readings if reading.time > self._over]
        try:
            declination = parse_coordinate_text(str(status.get("dec")), is_right_ascension=False)
        except InvalidArgumentError:
            return
        sky_speed = SIDEREAL_ARCSEC_PER_SECOND * math.cos(math.radians(declination))
        is_told_by_ra = sky_speed >= SLOWEST_SLIDE_ARCSEC_PER_SECOND
        for axis in ("RA", "DEC"):
            if axis in self._stops:
                raised_at = self._stops[axis][1]
                since_then = [reading for reading in readings if reading.time > raised_at]
                if _follows(axis, since_then, sky_speed):
                    del self._stops[axis]
                    self._followed_at[axis] = now
                    if axis == "RA":
                        self._upset = self._newest
                continue
            if axis == "RA":
                start = _slide_start(readings, sky_speed) if is_told_by_ra else None
            elif "RA" in self._stops:
                # A star that slides away spoils every correction: DEC is
                # judged again from the readings after RA follows.
                start = None
            else:
                start = _dec_stuck_start([item for item in readings if item.time > self._upset])
            if start is None:
                continue
            began = now - (self._newest - start)
            alert = SystemAlert(
                id=f"axis_stopped_{axis.lower()}:{int(start)}",
                kind="guiding_lost",
                message=f"{axis} has stopped tracking",
                since=datetime.fromtimestamp(began, UTC).isoformat(),
            )
            self._stops[axis] = (alert, self._newest)

    def is_stopped(self) -> bool:
        """Say whether an axis is told as standing.

        Returns
        -------
        is_stopped : `bool`
            Until the star follows again.
        """
        return bool(self._stops)

    def instead_of(self, guiding: Sequence[dict[str, str]]) -> list[dict[str, str]]:
        """Give this watch's alerts and the guiding alerts of other troubles.

        Parameters
        ----------
        guiding : `~collections.abc.Sequence` [`dict`]
            The "Guiding lost" alerts (the fields of `SystemAlert`).

        Returns
        -------
        alerts : `list` of `dict`
            The alerts to raise.
        """
        now = self._clock()
        present = {alert["id"] for alert in guiding}
        if self._stops or any(now - at < SAME_TROUBLE_SECONDS for at in self._followed_at.values()):
            self._replaced |= present
        self._replaced &= present
        kept = [alert for alert in guiding if alert["id"] not in self._replaced]
        return [alert.model_dump() for alert, _raised in self._stops.values()] + kept

    def is_told(self, warning: dict[str, Any]) -> bool:
        """Say whether this watch tells what a warning of the guider says.

        Parameters
        ----------
        warning : `dict`
            ``code`` and ``since`` (Unix seconds).

        Returns
        -------
        is_told : `bool`
            `True` for "cannot correct" of an axis that stands, or that stood
            when the warning began.
        """
        ended = self._followed_at
        return any(
            warning["code"] == code and (axis in self._stops or warning["since"] <= ended.get(axis, 0.0))
            for axis, code in _WARNING_CODES.items()
        )
