"""Purpose: Set the options of KStars that this app always wants.

Description: Each time the app connects to Ekos, it looks at these options
and sets those that differ. They stay as set, and nothing is put back. Ekos
keeps every other setting as you have it.

``StopEkosAfterShutdown`` is turned off. With it on, as KStars has it at
first, Ekos disconnects the devices and stops itself after the closing tasks
of a night. The end of a session must never do that.

``PreemptiveShutdown`` is turned off. With it on, as KStars has it at
first, a wait of more than two hours for a later target runs the closing
tasks and stops the schedule until then, so the night reads as ended. With it
off the schedule keeps running, and Ekos parks the mount while it waits
longer than its lead time (5 minutes as KStars has it).

``AstrometryUseRotator`` is turned off. It is "Automatic and Manual Rotator
Control" in Ekos's Align options. With it on, Ekos takes the camera angle of
the plan as one to be reached, so it stops after each alignment until someone
has turned the camera. The app plans no camera angle and drives no rotator.

``SaveFailedAlignImages`` makes Ekos keep each picture that it could not
solve, in the folder ``align/failed`` of KStars's data. The picture's header
tells the exposure and the filter, so a failed alignment can be looked at the
next day. KStars reads the option at each failure and never deletes the
pictures (3.8.3 and 3.8.6, ``align_solver.cpp``). Neither does this app.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["turn_on"]

logger = logging.getLogger(__name__)

_KSTARS = ("org.kde.kstars", "/KStars", "org.kde.kstars")
_STANDING = {
    "AstrometryUseRotator": False,
    "PreemptiveShutdown": False,
    "SaveFailedAlignImages": True,
    "StopEkosAfterShutdown": False,
}
"""The switches and how they shall stand. A new one is one line here."""


def turn_on(context: ControlContext, transport: DBusTransport) -> None:
    """Set the standing options that differ. A failure is only logged.

    Call it only where the app may command the telescope.

    Parameters
    ----------
    context : `ControlContext`
        Remembers the options that this KStars does not have. Asking for one
        takes 10 seconds, because KStars then sends no answer.
    transport : `DBusTransport`
        Reaches the telescope computer.
    """
    unknown = context.night_session.unknown_options
    for name, wanted in _STANDING.items():
        if name in unknown:
            continue
        try:
            reply = transport.run([Call(*_KSTARS, "getOption", "s", (name,))])[0]
            if not reply.ok or not isinstance(reply.value, bool):
                unknown.add(name)
                logger.info("This KStars has no option %s, so it is left out.", name)
            elif reply.value is not wanted:
                text = "true" if wanted else "false"
                transport.run([Call(*_KSTARS, "setOption", "sv", (name, "b", text), no_reply=True)])
                logger.info("Set the option %s of KStars to %s", name, text)
        except (AstrometricsError, OSError) as error:
            logger.info("The option %s of KStars could not be set: %s", name, error)
