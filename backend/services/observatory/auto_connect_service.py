"""Purpose: Have the telescope's devices connected after it is switched on.

Description: The library connects them once for each start of the program on
the telescope computer. This service asks it often enough that it happens
soon, on a thread of its own so that nothing waits for it, and turns the
answer into the few words that the status header shows. An offline telescope
and a device that does not connect are statuses: nothing is logged as an error
and nothing pops up.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from astrometricslib.exceptions import AstrometricsError, ExternalServiceError, HardwareError

logger = logging.getLogger(__name__)

LOOK_SECONDS = 15.0
"""Seconds between two looks. A look that finds nothing to do asks the
telescope computer two short questions, so this costs little, and the devices
start to connect within this time."""

_CONNECTING = "Connecting"
_NOT_CONNECTED = "Not connected"
_GUIDER_NOT_CONNECTED = "PHD2 not connected"
_CHECK_CLOCK = "Not connected: check the telescope computer's clock"


class AutoConnectService:
    """Ask for the connection from time to time, and keep what to show."""

    def __init__(
        self,
        connect: Callable[..., None],
        is_busy: Callable[[], bool],
        on_change: Callable[[dict[str, Any]], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Keep what a look needs.

        Parameters
        ----------
        connect : callable
            The library's call that connects once, which takes
            ``on_connecting`` and raises when it did not work.
        is_busy : callable
            Says whether a session runs, is paused or is being started. It
            must not wait for the telescope.
        on_change : callable
            Given `notes` when the words changed, so that every app shows
            them at once.
        clock : callable, optional
            Seconds that only count forward.
        """
        self._connect = connect
        self._is_busy = is_busy
        self._on_change = on_change
        self._clock = clock
        self._looked_at = float("-inf")
        self._thread: threading.Thread | None = None
        self._notes: dict[str, Any] = {"connection_note": None, "guiding_note": None}

    def notes(self) -> dict[str, Any]:
        """Give the words to show now.

        Returns
        -------
        notes : `dict`
            ``connection_note``, shown in place of "Not connected", and
            ``guiding_note``, shown where there is no guiding error. `None`
            when there is nothing to say.
        """
        return dict(self._notes)

    def look(self) -> None:
        """Start one look on a thread of its own, when one is due."""
        if self._thread is not None and self._thread.is_alive():
            return
        now = self._clock()
        if now - self._looked_at < LOOK_SECONDS or self._is_busy():
            return
        self._looked_at = now
        self._thread = threading.Thread(target=self.run_once, name="auto-connect", daemon=True)
        self._thread.start()

    def run_once(self) -> None:
        """Ask the library once, and keep what to show."""
        try:
            self._connect(on_connecting=self._say_connecting)
        except ExternalServiceError as error:
            # The telescope is out of reach, which its status already says.
            logger.debug("No connection to try: %s", error)
            self._say(None, None)
        except HardwareError as error:
            self._say(*_words(error.details))
        except (AstrometricsError, OSError) as error:
            logger.info("The telescope's devices were not connected: %s", error)
            self._say(None, None)
        else:
            self._say(None, None)

    def _say_connecting(self) -> None:
        """Show that a try is under way."""
        self._say(_CONNECTING, None)

    def _say(self, connection_note: str | None, guiding_note: str | None) -> None:
        """Keep the words, and tell the apps when they changed.

        Parameters
        ----------
        connection_note, guiding_note : `str` or `None`
            As in `notes`.
        """
        notes = {"connection_note": connection_note, "guiding_note": guiding_note}
        if notes != self._notes:
            self._notes = notes
            self._on_change(dict(notes))


def _words(details: dict[str, Any]) -> tuple[str | None, str | None]:
    """Turn a failed try into the words to show.

    Parameters
    ----------
    details : `dict`
        ``part``, ``missing`` and ``gave_up`` of the library's error.

    Returns
    -------
    connection_note, guiding_note : `str` or `None`
        While tries are left the telescope is still connecting. After the
        last one, the clock or the names of what is missing are added when
        they are known.
    """
    gave_up = bool(details.get("gave_up"))
    if details.get("part") == "guider":
        return None, _GUIDER_NOT_CONNECTED if gave_up else None
    if not gave_up:
        return _CONNECTING, None
    if details.get("part") == "clock":
        return _CHECK_CLOCK, None
    missing = ", ".join(details.get("missing") or [])
    return f"{_NOT_CONNECTED}: check {missing}" if missing else _NOT_CONNECTED, None
