"""Purpose: Warn of a mount that does not do its part and of a wrong clock.

Description: A mount can say it is parked while its motors stand away from
the park position; the library's tracking status then says so. It can also
stop following the sky in the middle of a session, for example when it was
connected again and its driver brought back an old park. The telescope
computer keeps no time of its own, so its clock can be wrong. It is asked for
once a minute while it can be reached, on a thread of its own, because the
question goes over the network. All become alerts for the desktop app and
the phone, which show them without a sound.

One stop of the mount is told once: "Stopped tracking" is left out when the
park position or a standing axis already tells it.

A session must have the mount follow the sky from the first step that needs
it (aligning, guiding or taking pictures) until it pauses, parks or ends.
Darks, a wait for a set time, a slew and a park ask nothing of it. A park is
one that the mount is seen doing, or an end of the session: the word
"parking" alone is not, since a night whose targets were all given up reads
so too.
"""

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from backend.services.infrastructure.system_status_service import SystemAlert

logger = logging.getLogger(__name__)

PARKED = "Parked"
"""The library's tracking status for a parked mount."""

PARKED_ELSEWHERE = "Parked elsewhere"
"""The library's tracking status for a mount that says parked and is not."""

PARKED_IMAGING_SECONDS = 30.0
"""How long a mount may say it is parked while sky pictures are taken before
it is told: the reading of the night lags its end by a few seconds."""

SKY_STEPS = frozenset({"aligning", "guiding", "imaging"})
"""The steps of a session at which the mount must follow the sky. Focusing is
none: its tool can also run while nothing tracks."""

STANDING = frozenset({PARKED, PARKED_ELSEWHERE, "Idle", "Not Tracking"})
"""The library's tracking statuses of a mount that does not follow the sky."""

STOPPED_SECONDS = 30.0
"""How long a mount may stand in a session before it is told: it stands still
for a moment between some steps, and the reading of the night lags it."""

CLOCK_WRONG_SECONDS = 5.0
"""A clock further off than this is wrong, as for the automatic connection."""

CLOCK_LOOK_SECONDS = 60.0
"""How often the telescope computer is asked for its time."""

_UNITS = (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1))


def _span(seconds: float) -> str:
    """Write a length of time with its two largest units.

    Returns
    -------
    text : `str`
        Such as ``"4 days 1 hour"``.
    """
    left = round(seconds)
    for place, (name, size) in enumerate(_UNITS):
        if left >= size:
            parts = [(left // size, name)]
            if place + 1 < len(_UNITS):
                below, below_size = _UNITS[place + 1]
                parts.append((left % size // below_size, below))
            return " ".join(f"{count} {unit}{'' if count == 1 else 's'}" for count, unit in parts if count)
    return "0 seconds"


class TelescopeWarnings:
    """Keep the alerts for the park position, tracking and the clock."""

    def __init__(
        self,
        read_clock_difference: Callable[[], float | None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        read_clock_difference : callable
            Gives the telescope computer's clock minus this computer's, in
            seconds, or `None` when it cannot be read.
        clock : callable, optional
            Unix time in seconds, of this computer.
        """
        self._read = read_clock_difference
        self._clock = clock
        self._looked_at = float("-inf")
        self._thread: threading.Thread | None = None
        self._difference: float | None = None
        # By the kind of trouble, when it began.
        self._since: dict[str, float] = {}
        # Since when a mount that says parked has been imaging the sky.
        self._parked_imaging_since: float | None = None
        # Whether the session has had a step that needs the sky followed.
        self._must_follow = False
        # What is known of the stop going on in such a session: since when the
        # mount has stood, whether it was told as stopped, and whether the
        # park position or another alert told it instead.
        self._standing_since: float | None = None
        self._is_stop_told = False
        self._is_park_told = False
        self._is_told_elsewhere = False

    def look(self) -> None:
        """Start one reading of the clock on a thread of its own, when due."""
        if self._thread is not None and self._thread.is_alive():
            return
        now = self._clock()
        if now - self._looked_at < CLOCK_LOOK_SECONDS:
            return
        self._looked_at = now
        self._thread = threading.Thread(target=self.read_clock, name="clock-check", daemon=True)
        self._thread.start()

    def read_clock(self) -> None:
        """Read the difference of the clocks once, and keep it."""
        try:
            difference = self._read()
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] the top of a thread
            logger.debug("The telescope computer's time could not be read: %s", error)
            difference = None
        self._difference = difference if isinstance(difference, float) else None

    def _forget_stop(self) -> None:
        """Forget the stop of the mount, which is over or was meant."""
        self._standing_since = None
        self._is_stop_told = self._is_park_told = self._is_told_elsewhere = False

    def _follow_session(self, tracking: Any, phase: str | None, step: str | None) -> None:
        """Note what the session asks of the mount at this reading.

        Parameters
        ----------
        tracking : `str` or `None`
            The library's tracking status.
        phase : `str` or `None`
            Where the session stands. While it cannot be read, nothing
            changes.
        step : `str` or `None`
            What the session does, or `None` when it asks nothing.
        """
        if phase == "offline":
            return
        # A park that is seen moving was meant, as is one at the end.
        if phase != "running" or step is None or tracking == "Parking":
            self._must_follow = False
            self._forget_stop()
            return
        self._must_follow = self._must_follow or step in SKY_STEPS
        if tracking == "Tracking":
            self._forget_stop()

    def _is_stopped(self, status: dict[str, Any], phase: str | None, step: str | None, now: float) -> bool:
        """Say whether "Stopped tracking" is raised now.

        Once raised it stays until the mount tracks again, or the session asks
        nothing of it any more.

        Parameters
        ----------
        status : `dict`
            The polled telescope status.
        phase, step : `str` or `None`
            As for `alerts`.
        now : `float`
            The time now.

        Returns
        -------
        is_stopped : `bool`
            `True` once the mount has stood for `STOPPED_SECONDS`.
        """
        if self._is_park_told or self._is_told_elsewhere or not self._must_follow:
            return False
        if self._is_stop_told:
            return True
        if self._parked_imaging_since is not None:
            # The park position tells it, if it lasts.
            return False
        is_judged = phase == "running" and status.get("connection_status") == "Connected" and step != "moving"
        if not is_judged or status.get("tracking_status") not in STANDING:
            self._standing_since = None
            return False
        self._standing_since = self._standing_since or now
        self._is_stop_told = now - self._standing_since >= STOPPED_SECONDS
        return self._is_stop_told

    def alerts(
        self,
        status: dict[str, Any],
        *,
        takes_the_sky: bool = False,
        phase: str | None = None,
        step: str | None = None,
        is_told: bool = False,
        is_lost: bool = False,
    ) -> list[dict[str, str]]:
        """Give the alerts that are raised now.

        Parameters
        ----------
        status : `dict`
            The polled telescope status.
        takes_the_sky : `bool`, optional
            Whether a session takes sky pictures now. A mount that says it is
            parked then, as after it was connected again, is not at its park
            position, whatever it says.
        phase : `str` or `None`, optional
            Where the session stands (`TargetImagingExecutor.night_phase`).
        step : `str` or `None`, optional
            What a running session does (`TargetImagingExecutor.current_step`),
            or `None` while it asks nothing of the mount: taking darks, or
            waiting for a set time.
        is_told : `bool`, optional
            Whether another alert tells that the mount does not track.
        is_lost : `bool`, optional
            Whether the mount is told as disconnected.

        Returns
        -------
        alerts : `list` of `dict`
            The fields of `SystemAlert`; empty when all is well.
        """
        messages = {}
        tracking = status.get("tracking_status")
        now = self._clock()
        if takes_the_sky and tracking == PARKED:
            self._parked_imaging_since = self._parked_imaging_since or now
        else:
            self._parked_imaging_since = None
        since = self._parked_imaging_since
        self._follow_session(tracking, phase, step)
        if is_told and self._must_follow:
            self._is_told_elsewhere, self._is_stop_told = True, False
        if is_lost:
            self._standing_since, self._is_stop_told = None, False
        if (
            tracking == PARKED_ELSEWHERE
            or (since is not None and now - since >= PARKED_IMAGING_SECONDS and not self._is_stop_told)
            # Told once in a session, it lasts as long as the stop.
            or (self._is_park_told and tracking == PARKED)
        ):
            messages["park"] = "Mount is not at its park position"
            self._is_park_told, self._is_stop_told = self._must_follow, False
        elif self._is_stopped(status, phase, step, now):
            messages["tracking"] = "Stopped tracking"
        difference = self._difference
        if difference is not None and abs(difference) > CLOCK_WRONG_SECONDS:
            way = "ahead" if difference > 0 else "behind"
            messages["clock"] = f"Telescope clock is {_span(abs(difference))} {way}"
        self._since = {kind: self._since.get(kind, now) for kind in messages}
        return [
            SystemAlert(
                id=f"telescope_warning:{kind}:{int(self._since[kind])}",
                kind="telescope_warning",
                message=message,
                since=datetime.fromtimestamp(self._since[kind], UTC).isoformat(),
            ).model_dump()
            for kind, message in messages.items()
        ]
