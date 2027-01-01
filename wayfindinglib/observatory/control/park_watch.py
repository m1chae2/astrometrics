"""Purpose: Follow a park until the mount stands at its park position.

Description: A mount says at once that it takes a park, and then moves for up
to a minute. It can still fail on the way: a motor stalls, a cable catches,
or the driver gives up. `ParkWatch` looks once a second on a thread of its
own. A park that ends elsewhere, or takes too long, is sent again, up to
`_TRIES` parks in all. Then the mount is stopped, and `failure` tells the
person, until this app gives the mount another command.

A stop or any other command from this app ends the watch, because the person
wants something else by then. When another program moves the mount away, the
app does not fight it, and only tells.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.models.policy.delegation import ObservatoryCapability

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["ParkWatch"]

logger = logging.getLogger(__name__)

_POLL_SECONDS = 1.0

_LONGEST_PARK_SECONDS = 120.0
"""How long a park may take. The longest turn the axes can make, 180 degrees
each, takes the Star Adventurer GTi 54 seconds at the speed its driver gives;
its longest recorded slew took 57 seconds. This is about twice that."""

_TRIES = 3

NOT_PARKED = "The mount did not park after several tries, so it was told to stop. Look at it, then park it."
MOVED_AWAY = "The mount left its way to the park position, and this app did not ask for it. Look at it."
UNSEEN = "The mount did not say whether it has parked. Look at it."


class ParkWatch:
    """The watch over the last park this app sent."""

    def __init__(self) -> None:
        """Start with nothing to watch."""
        self._failure: tuple[int, str] | None = None
        self._thread: threading.Thread | None = None

    def failure(self, context: ControlContext) -> str | None:
        """Say why the last park did not end where it should.

        Parameters
        ----------
        context : `ControlContext`
            Counts the commands to the mount.

        Returns
        -------
        failure : `str` or `None`
            A sentence, until this app gives the mount another command.
        """
        kept = self._failure
        return kept[1] if kept is not None and kept[0] == context.mount_commands else None

    def forget(self) -> None:
        """Say no more of the last failed park: a new night has the mount."""
        self._failure = None

    def begin(self, context: ControlContext) -> None:
        """Watch the park that the mount has just taken.

        Parameters
        ----------
        context : `ControlContext`
            Supplies the mount and the policy.
        """
        self._failure = None
        commands = context.mount_commands
        self._thread = threading.Thread(
            target=self._run, args=(context, commands), name="park-watch", daemon=True
        )
        self._thread.start()

    def _run(self, context: ControlContext, commands: int) -> None:
        """Follow the park, and send it again when it fails."""
        failure: str | None = NOT_PARKED
        try:
            for attempt in range(_TRIES):
                if attempt:
                    logger.warning("The mount did not reach its park position; parking it again.")
                    if not asyncio.run(context.mount_driver.park()):
                        break
                ending = self._follow(context, commands)
                if ending is None:
                    return
                if ending != NOT_PARKED:
                    failure = ending
                    break
                if not context.delegation_policy().is_authoritative(ObservatoryCapability.MOUNT_CONTROL):
                    break
            if failure == NOT_PARKED and context.mount_commands == commands:
                asyncio.run(context.mount_driver.abort_motion())
        except (AstrometricsError, OSError) as error:
            # The driver has stopped the mount after a refused park.
            logger.warning("The park could not be tried again: %s", error)
        if context.mount_commands == commands:
            logger.warning("The last park failed: %s", failure)
            self._failure = (commands, failure)

    @staticmethod
    def _follow(context: ControlContext, commands: int) -> str | None:
        """Wait for the end of one park.

        Returns
        -------
        failure : `str` or `None`
            One of the sentences above. `None` when the mount is parked, when
            the person wants something else, or for a mount that cannot say.
        """
        deadline = time.monotonic() + _LONGEST_PARK_SECONDS
        was_seen = False
        while time.monotonic() < deadline:
            time.sleep(_POLL_SECONDS)
            if context.mount_commands != commands:
                return None
            try:
                state = asyncio.run(context.mount_driver.park_state())
            except (AstrometricsError, OSError) as error:
                logger.debug("The park could not be followed: %s", error)
                continue
            if state in (None, "parked"):
                return None
            was_seen = True
            if state == "elsewhere":
                return NOT_PARKED
            if state == "moved_away":
                return MOVED_AWAY
        return NOT_PARKED if was_seen else UNSEEN
