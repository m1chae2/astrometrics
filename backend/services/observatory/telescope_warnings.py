"""Purpose: Warn of a mount parked at the wrong place and of a wrong clock.

Description: A mount can say it is parked while its motors stand away from
the park position; the library's tracking status then says so. The telescope
computer keeps no time of its own, so its clock can be wrong. It is asked for
once a minute while it can be reached, on a thread of its own, because the
question goes over the network. Both become alerts for the desktop app and
the phone, which show them without a sound.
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
    """Keep the alerts for the park position and the clock."""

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
        except Exception as error:  # ruff: ignore[blind-except] the top of a thread
            logger.debug("The telescope computer's time could not be read: %s", error)
            difference = None
        self._difference = difference if isinstance(difference, float) else None

    def alerts(self, status: dict[str, Any], *, takes_the_sky: bool = False) -> list[dict[str, str]]:
        """Give the alerts that are raised now.

        Parameters
        ----------
        status : `dict`
            The polled telescope status.
        takes_the_sky : `bool`, optional
            Whether a session takes sky pictures now. A mount that says it is
            parked then, as after it was connected again, is not at its park
            position, whatever it says.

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
        if tracking == PARKED_ELSEWHERE or (since is not None and now - since >= PARKED_IMAGING_SECONDS):
            messages["park"] = "Mount is not at its park position"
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
