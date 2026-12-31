"""Purpose: Notice pictures being taken without the guiding that ran before.

Description: The guide star can be lost during a picture, and guiding can
fail to come back after the telescope moved to another target. Either way the
pictures are unguided and the user must act. `GuidingLossWatch` is fed with
each polled telescope status and keeps the "Guiding lost" alert, which the
system state carries to the desktop app and to a phone. Guiding that stops
for a move, or while the camera is idle, raises nothing. A parked mount ends
the night's guiding, so darks taken afterward raise nothing either.

A dither or the start of guiding ends with the guider saying whether the star
settled. Two failures in a row count as lost too; the guider's state then
reads ``lost`` while its readings still come in. The time a guider spends
settling counts neither as taking pictures nor as a pause between them.

Guiding can also run and still ruin the pictures, for example with a
calibration made on the other side of the pier: the star then drifts away
although the guider reports no fault. So an error that stays far above what
the equipment can take counts as lost guiding too.

A camera that drops out takes guiding with it. `GuidingLossWatch.camera_lost`
then counts that as this loss, at once, so the camera's own words are told the
way "Guiding lost" is.

The alert's id is made from the time of the last guide reading before the
loss, so it stays the same for as long as that loss lasts. What was seen is
kept in memory only: after a restart of the backend, guiding must be seen
again before a loss can be told.
"""

import math
import re
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from backend.services.infrastructure.system_status_service import SystemAlert

READING_MAX_AGE_SECONDS = 60.0
"""Seconds after which a guide reading no longer shows that guiding runs.

The guider adds a reading every few seconds at most (one guide exposure), so
after 60 s it has stopped or lost its star. The screens use the same age for
the live guiding plot.
"""

UNGUIDED_LIMIT_SECONDS = 60.0
"""Seconds of pictures without a guide reading before that is a loss."""

PICTURE_GAP_SECONDS = 10.0
"""Longest pause between two pictures of the same run, in seconds."""

IDLE_CLEAR_SECONDS = 600.0
"""Seconds without a picture after which the alert is taken down."""

UNSETTLED_READING_MAX_AGE_SECONDS = 10.0
"""Seconds within which a reading must have come for a ``lost`` state to mean
that settling failed. A guider without its star, which is told by
`UNGUIDED_LIMIT_SECONDS`, has no reading that new."""

FAR_OFF_SECONDS = 60.0
"""Seconds of guide readings that are judged together. One jump, a dither or
the first readings of a run do not make their middle value large."""

FAR_OFF_MINIMUM_READINGS = 10
"""Fewest readings in that time to judge by."""

LIMIT_REFRESH_SECONDS = 600.0
"""Seconds the equipment's limit is kept before it is asked for again."""

_LOST_MESSAGE = "Guiding lost. Check the guide star and the guider."

_TAKING_A_PICTURE = re.compile(r"expos|download|reading", re.IGNORECASE)


def is_taking_picture(camera_status: Any) -> bool:
    """Say whether the camera is taking or reading out a picture.

    Parameters
    ----------
    camera_status : `str` or `None`
        What the camera does, such as ``"Exposing (30s)"``.

    Returns
    -------
    is_taking : `bool`
        `False` also when the status is not known.
    """
    return _TAKING_A_PICTURE.search(str(camera_status or "")) is not None


def newest_reading(history: Any) -> float | None:
    """Give the time of the newest guide reading.

    Parameters
    ----------
    history : `list` of `dict` or `None`
        The guide readings, oldest first; ``time`` is in Unix seconds.

    Returns
    -------
    seconds : `float` or `None`
        `None` when there is no reading with a time.
    """
    try:
        return float(history[-1]["time"])
    except IndexError, KeyError, TypeError, ValueError:
        return None


def _usual_error(history: Any, since: float) -> tuple[float, float] | None:
    """Give the middle guiding error of the newest readings.

    Parameters
    ----------
    history : `list` of `dict` or `None`
        The guide readings, oldest first; ``dra`` and ``ddec`` in arcseconds.
    since : `float`
        The earliest reading to use, in Unix seconds.

    Returns
    -------
    error, first : `tuple` [`float`, `float`] or `None`
        The median total error in arcseconds and the time of the first
        reading used. `None` with too few readings, or with readings that do
        not cover most of the time.
    """
    try:
        used = [
            (float(item["time"]), math.hypot(float(item["dra"]), float(item["ddec"])))
            for item in history or []
            if float(item["time"]) >= since
        ]
    except KeyError, TypeError, ValueError:
        return None
    if len(used) < FAR_OFF_MINIMUM_READINGS or used[-1][0] - used[0][0] < FAR_OFF_SECONDS * 0.75:
        return None
    return statistics.median(error for _time, error in used), used[0][0]


class GuidingLossWatch:
    """Follow the polled status and keep the "Guiding lost" alert.

    Only the background loop feeds it (through `TelescopeService.poll`), so
    what the app and a phone ask for does not change its answer.
    """

    def __init__(
        self, clock: Callable[[], float] = time.time, limit: Callable[[], float | None] | None = None
    ) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        clock : callable, optional
            Unix time in seconds, the clock of the guide readings.
        limit : callable, optional
            Gives the guiding error, in arcseconds, that this equipment never
            has by itself, or `None` when it is not known. Without it only a
            guider that stops counts as lost.
        """
        self._clock = clock
        self._limit = limit
        self._limit_arcsec: float | None = None
        self._limit_read_at: float | None = None
        # The time of the last status, to leave settling out of a run.
        self._seen: float | None = None
        # Set while the alert comes from failed settles.
        self._unsettled = False
        # Set once those failures are over, until the guider says so too.
        self._settles_passed = False
        # True once guiding was seen running, until its loss is reported.
        self._was_guiding = False
        # The newest guide reading that showed guiding running.
        self._last_guided = 0.0
        # The newest guide reading when guiding was last ended, by a park or by
        # its camera dropping out. It and older ones no longer count.
        self._ended_reading = 0.0
        # When the alert was raised.
        self._raised_at = 0.0
        # When the run of pictures began, and when the camera was last seen
        # taking one.
        self._run_start: float | None = None
        self._last_picture: float | None = None
        self._alert: SystemAlert | None = None
        # True while the alert is for a guider that runs but is far off.
        self._ran_away = False

    def observe(self, status: dict[str, Any], step: str | None = None) -> None:
        """Take in one polled telescope status.

        Parameters
        ----------
        status : `dict`
            ``camera_status``, ``tracking_status`` and ``guiding_history``, as
            `TelescopeService.get_status` gives them.
        step : `str`, optional
            What a running session does, such as ``"aligning"``. Its short
            exposures for aligning, focusing and calibrating are taken
            without guiding on purpose, so only ``"imaging"`` counts. `None`
            without a session.
        """
        now = self._clock()
        since_seen = 0.0 if self._seen is None else now - self._seen
        self._seen = now
        reading = newest_reading(status.get("guiding_history"))
        guider = status.get("guiding_state")
        if status.get("tracking_status") in ("Parked", "Parked elsewhere"):
            self._ended_reading = max(self._ended_reading, reading or 0.0)
            self._was_guiding = False
            self._ran_away = False
            self._alert = None
            self._unsettled = False
            self._settles_passed = guider == "lost"
        elif (
            reading is not None and reading > self._ended_reading and now - reading <= READING_MAX_AGE_SECONDS
        ):
            self._was_guiding = True
            self._last_guided = reading
            # A guider that stopped is back with its first reading. One that
            # ran away is back only once its readings are good again.
            if not self._unsettled and (not self._ran_away or self._is_good_again(status, now)):
                self._alert = None
                self._ran_away = False

        self._judge_settling(status, now, reading)

        is_other_step = step is not None and step != "imaging"
        if is_other_step:
            self._run_start = None
        if not is_other_step and guider == "settling":
            # Neither a picture nor a pause between two: the run stands still.
            if self._run_start is not None:
                self._run_start += since_seen
                self._last_picture = now
        elif not is_other_step and is_taking_picture(status.get("camera_status")):
            if self._run_start is None:
                self._run_start = now
            self._last_picture = now
        else:
            idle = None if self._last_picture is None else now - self._last_picture
            if idle is None or idle > PICTURE_GAP_SECONDS:
                self._run_start = None
            if idle is not None and idle >= IDLE_CLEAR_SECONDS:
                self._alert = None
                self._ran_away = False

        if not self._was_guiding or self._run_start is None:
            return
        far_off_since = None if self._alert is not None else self._far_off_since(status, now)
        if far_off_since is not None and now - self._run_start > UNGUIDED_LIMIT_SECONDS:
            self._ran_away = True
            self._raised_at = now
            self._alert = SystemAlert(
                id=f"guiding_far_off:{int(far_off_since)}",
                kind="guiding_lost",
                message="Guiding is far off, and the pictures are trailing. Calibrate the guider again.",
                since=datetime.fromtimestamp(max(far_off_since, self._run_start), UTC).isoformat(),
            )
            return
        if self._alert is not None:
            # Told already: running away and then stopping is one loss.
            return
        unguided_since = max(self._run_start, reading or 0.0)
        if now - unguided_since <= UNGUIDED_LIMIT_SECONDS:
            return
        self._was_guiding = False
        self._raised_at = now
        self._alert = SystemAlert(
            id=f"guiding_lost:{int(self._last_guided)}",
            kind="guiding_lost",
            message=_LOST_MESSAGE,
            since=datetime.fromtimestamp(unguided_since, UTC).isoformat(),
        )

    def _judge_settling(self, status: dict[str, Any], now: float, reading: float | None) -> None:
        """Raise or take down the alert for settles that failed in a row.

        Parameters
        ----------
        status : `dict`
            The polled telescope status.
        now : `float`
            The time now.
        reading : `float` or `None`
            The time of the newest guide reading.
        """
        if status.get("tracking_status") in ("Parked", "Parked elsewhere"):
            return
        guider = status.get("guiding_state")
        if guider in ("guiding", "settling"):
            # The guider settled again.
            self._settles_passed = False
            if self._unsettled:
                self._unsettled, self._alert = False, None
            return
        if self._unsettled:
            if self._is_good_again(status, now):
                self._unsettled, self._alert = False, None
                self._settles_passed = True
            return
        if (
            guider != "lost"
            or self._settles_passed
            or self._alert is not None
            or reading is None
            or now - reading > UNSETTLED_READING_MAX_AGE_SECONDS
        ):
            return
        self._refresh_limit(now)
        if self._is_good_again(status, now):
            self._settles_passed = True
            return
        self._unsettled = True
        self._raised_at = now
        self._alert = SystemAlert(
            id=f"guiding_lost:{int(reading)}",
            kind="guiding_lost",
            message=_LOST_MESSAGE,
            since=datetime.fromtimestamp(reading, UTC).isoformat(),
        )

    def _refresh_limit(self, now: float) -> None:
        """Read the equipment's limit when it is old."""
        if self._limit is not None and (
            self._limit_read_at is None or now - self._limit_read_at > LIMIT_REFRESH_SECONDS
        ):
            self._limit_read_at = now
            self._limit_arcsec = self._limit()

    def _is_good_again(self, status: dict[str, Any], now: float) -> bool:
        """Say whether guiding runs well after it ran away.

        Returns
        -------
        good : `bool`
            `False` also while there are too few readings to tell.
        """
        usual = _usual_error(status.get("guiding_history"), now - FAR_OFF_SECONDS)
        return usual is not None and self._limit_arcsec is not None and usual[0] <= self._limit_arcsec

    def _far_off_since(self, status: dict[str, Any], now: float) -> float | None:
        """Say since when the guiding error is far too large, if it is.

        Returns
        -------
        since : `float` or `None`
            The first reading of the time judged, or `None` when guiding is
            good enough or cannot be judged.
        """
        usual = _usual_error(status.get("guiding_history"), now - FAR_OFF_SECONDS)
        if usual is None or self._limit is None:
            return None
        self._refresh_limit(now)
        error, first = usual
        return first if self._limit_arcsec is not None and error > self._limit_arcsec else None

    def camera_lost(self, last_seen_at: float, gone_at: float) -> str | None:
        """Take the drop of the guiding camera as lost guiding, if it is that.

        It is one when guiding ran as the camera dropped out, or when the loss
        was raised after the camera was last seen. The camera's alert then
        stands for this one, under the same id, so it is told once.

        Parameters
        ----------
        last_seen_at : `float`
            When the camera was last seen connected, in Unix seconds.
        gone_at : `float`
            When it was first seen gone.

        Returns
        -------
        alert_id : `str` or `None`
            The id of the "Guiding lost" alert, or `None` when no guiding was
            lost with the camera.
        """
        if self._alert is None:
            if not self._was_guiding or gone_at - self._last_guided > READING_MAX_AGE_SECONDS:
                return None
            self._raised_at = self._clock()
            self._alert = SystemAlert(
                id=f"guiding_lost:{int(self._last_guided)}",
                kind="guiding_lost",
                message=_LOST_MESSAGE,
                since=datetime.fromtimestamp(self._last_guided, UTC).isoformat(),
            )
        elif self._raised_at < last_seen_at:
            # Raised while the camera was still there: it has another cause.
            return None
        # Told now: only guiding that runs again takes it down.
        self._was_guiding = self._unsettled = self._ran_away = False
        self._ended_reading = max(self._ended_reading, self._last_guided)
        return self._alert.id

    def alerts(self) -> list[dict[str, str]]:
        """Give the alerts that are raised now.

        Returns
        -------
        alerts : `list` of `dict`
            The fields of `SystemAlert`; empty when all is well.
        """
        return [] if self._alert is None else [self._alert.model_dump()]
