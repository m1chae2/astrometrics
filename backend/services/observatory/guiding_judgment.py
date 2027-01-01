"""Purpose: Say whether the guiding error is good or high, once for every app.

Description: The limit is one pixel of the main imaging camera on the sky, in
arcseconds, from the equipment in use, so it follows an equipment change.
Guiding is high only when its total error (right ascension and declination
combined) is above the limit. The desktop app and the phone app show this
judgment and make none of their own.

A guide reading carries the time of the telescope computer. `GuideArrival`
moves the readings onto this computer's clock when that clock is wrong, so
that guiding going on now is not taken for old.
"""

import logging
import math
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib.exceptions import AstrometricsError

logger = logging.getLogger(__name__)

SAMPLE_MAX_AGE_SECONDS = 60.0
"""A guide sample older than this is not the guiding going on now."""


CLOCK_TOLERANCE_SECONDS = 30.0
"""A reading this far from the moment it came shows a wrong clock. Less is the
time it took to get here."""


class GuideArrival:
    """Age the guide readings by when they came, not by their own clock."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        """Start with no difference between the clocks.

        Parameters
        ----------
        clock : callable, optional
            Unix time in seconds, of this computer.
        """
        self._clock = clock
        self._has_read = False
        self._newest: float | None = None
        self._offset = 0.0

    def on_this_clock(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Give the readings with times of this computer's clock.

        The difference is measured only from a reading that came since the
        last call: an old one says nothing about the clock.

        Parameters
        ----------
        history : `list` [`dict`]
            The guide readings, oldest first; ``time`` in Unix seconds.

        Returns
        -------
        history : `list` [`dict`]
            The same readings, moved when the clocks differ.
        """
        try:
            newest = float(history[-1]["time"]) if history else None
        except KeyError, TypeError, ValueError:
            return history
        if self._has_read and newest is not None and newest != self._newest:
            difference = self._clock() - newest
            if abs(difference - self._offset) > CLOCK_TOLERANCE_SECONDS:
                self._offset = difference if abs(difference) > CLOCK_TOLERANCE_SECONDS else 0.0
        self._has_read, self._newest = True, newest
        if not self._offset:
            return history
        return [{**item, "time": item["time"] + self._offset} for item in history]


class GuidingVerdict(BaseModel):
    """The total guiding error, its limit and the judgment."""

    model_config = ConfigDict(extra="forbid")

    guiding_rms_total: float | None = Field(default=None)
    guiding_limit_arcsec: float | None = Field(default=None)
    guiding_level: str | None = Field(default=None)


def main_pixel_limit_arcsec(astrometrics: Any) -> float | None:
    """Read the size of one main camera pixel on the sky.

    Parameters
    ----------
    astrometrics : `~typing.Any`
        The library object, whose default equipment is the one in use.

    Returns
    -------
    limit : `float` or `None`
        Arcseconds, or `None` when the equipment is not known.
    """
    try:
        configuration = astrometrics.equipment.get_default()
        if configuration is None:
            return None
        scale = float(configuration.plate_scale_arcsec_per_px)
    except (AstrometricsError, sqlite3.Error, AttributeError, TypeError, ValueError, ZeroDivisionError) as e:
        logger.debug("The main camera's pixel scale is not known: %s", e)
        return None
    return scale if math.isfinite(scale) and scale > 0 else None


def judge(total_arcsec: float | None, limit_arcsec: float | None) -> GuidingVerdict:
    """Judge a total guiding error against the limit.

    Parameters
    ----------
    total_arcsec : `float` or `None`
        The error of both axes together, or `None` when not guiding.
    limit_arcsec : `float` or `None`
        The limit, or `None` when not known.

    Returns
    -------
    verdict : `GuidingVerdict`
        The level is `None` when either number is missing.
    """
    level: str | None = None
    if total_arcsec is not None and limit_arcsec is not None:
        level = "high" if total_arcsec > limit_arcsec else "good"
    return GuidingVerdict(
        guiding_rms_total=total_arcsec, guiding_limit_arcsec=limit_arcsec, guiding_level=level
    )


def judge_live(
    history: list[dict[str, Any]],
    limit_arcsec: float | None,
    now: float | None = None,
    state: str | None = None,
) -> GuidingVerdict:
    """Judge the guiding going on now from its newest sample.

    Parameters
    ----------
    history : `list` [`dict`]
        Guide samples, oldest first, each with ``time``, ``rms_ra`` and
        ``rms_dec`` as `GuidingService.get_status` gives them.
    limit_arcsec : `float` or `None`
        The limit, or `None` when not known.
    now : `float`, optional
        The current Unix time. The clock when omitted.
    state : `str`, optional
        What the guider says it does. Only while it is ``"guiding"`` is there
        an error to judge.

    Returns
    -------
    verdict : `GuidingVerdict`
        With no total when there is no sample, the newest one is too old or
        it has no error yet.
    """
    newest = history[-1] if history else {}
    ra, dec, taken = newest.get("rms_ra"), newest.get("rms_dec"), newest.get("time")
    now = time.time() if now is None else now
    total = None
    if state != "guiding":
        return judge(None, limit_arcsec)
    if ra is not None and dec is not None and taken is not None and now - taken <= SAMPLE_MAX_AGE_SECONDS:
        total = math.hypot(ra, dec) or None
    return judge(total, limit_arcsec)
