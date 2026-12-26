"""Purpose: Read when Ekos flips the mount at the meridian.

Description: Two options of KStars say whether the mount changes sides, and
how many degrees past the meridian. The plan, the cards and the phone show
the flip, so they must use the telescope's own numbers. The filter wheel's
names are read at the same time, for planning with the telescope off. This
module only reads; it never changes anything at the telescope.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from wayfindinglib.data_access.telescope_options import FlipOption, read_flip_option, write_flip_option
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["note_flip_option"]

logger = logging.getLogger(__name__)

_OPTIONS = ("ExecuteMeridianFlip", "MeridianFlipOffsetDegrees")

_READ_AGAIN_SECONDS = 60.0
"""Time between two reads. You seldom change these options, and never during
a target."""


def note_flip_option(context: ControlContext, transport: DBusTransport) -> None:
    """Read the options now and then, and keep them when they changed.

    An answer that is no number changes nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the wayfinding library.
    transport : `DBusTransport`
        Reaches the telescope computer, on which KStars is open.

    Notes
    -----
    Raises `ExternalServiceError` when the computer does not answer.
    """
    memory = context.night_session
    now = time.monotonic()
    if memory.flip_read_at is not None and now - memory.flip_read_at < _READ_AGAIN_SECONDS:
        return
    is_on, offset = transport.run([
        Call("org.kde.kstars", "/KStars", "org.kde.kstars", "getOption", "s", (name,)) for name in _OPTIONS
    ])
    memory.flip_read_at = now
    hardware_operations.read_filter_names(context)
    number = offset.value
    if not isinstance(is_on.value, bool) or isinstance(number, bool) or not isinstance(number, int | float):
        logger.debug("KStars did not say when it flips the mount: %s %s", is_on.error, offset.error)
        return
    option = FlipOption(is_on=is_on.value, offset_deg=max(0.0, float(number)))
    library = context.butler.library_path
    if option != read_flip_option(library):
        logger.info(
            "The telescope flips %s",
            f"{option.offset_deg:g} degrees past the meridian" if option.is_on else "at no time",
        )
        write_flip_option(library, option)
