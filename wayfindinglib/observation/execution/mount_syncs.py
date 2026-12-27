"""Purpose: Make the mount's driver keep only its newest sync.

Description: A *sync* tells the mount where it really points. The driver of
the EQMod family (such as the Star Adventurer GTi) adds each one to a list,
and corrects a slew with the point nearest to the target. An old point counts
as much as a new one, on either side of the pier. When the mount has slipped
since, the old point wins every time, the mount stays where it is, and the
alignment never ends. That happened on the real mount.

The driver can also keep one sync, the newest ("standard sync"). It does not
save this choice, so the app makes it each time it connects to Ekos.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["keep_the_newest"]

logger = logging.getLogger(__name__)

_MODE = "ALIGNSYNCMODE"
_LOOKS = 5
_LOOK_SECONDS = 1.0
"""Time between two looks for the mount, which Ekos may just have connected."""


def _mount(context: ControlContext) -> tuple[str, dict[str, Any]] | None:
    """Find the mount among the devices.

    Returns
    -------
    name, properties : `tuple` or `None`
        `None` when no mount is connected.
    """
    diagnostics = context.indi_diagnostics
    if diagnostics is None:
        return None
    for name in diagnostics.get_devices():
        properties = diagnostics.get_properties(name)
        if "EQUATORIAL_EOD_COORD" in properties:
            return name, properties
    return None


# TODO(#357): remove when old sync points can no longer keep the mount from its
# target.
def keep_the_newest(context: ControlContext) -> None:
    """Choose standard sync, and clear the list. A failure is only logged.

    It does so once for each start of the driver: a driver that has standard
    sync already is left alone. Call it only while no night runs, because the
    mount forgets its last sync.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the INDI session and the policy.
    """
    may_command = context.delegation_policy().is_authoritative(ObservatoryCapability.MOUNT_CONTROL)
    if context.indi_diagnostics is None or not may_command:
        return
    try:
        found = _mount(context)
        for _ in range(_LOOKS):
            if found is not None and _MODE in found[1]:
                break
            time.sleep(_LOOK_SECONDS)
            # A driver names all its properties within a second.
            is_last = found is not None
            found = _mount(context)
            if is_last:
                break
        if found is None or _MODE not in found[1]:
            logger.info("The mount's driver keeps no list of syncs, so nothing is set.")
            return
        name, properties = found
        if properties[_MODE]["elements"].get("ALIGNSTANDARDSYNC") == "On":
            return
        hardware_operations.set_device_property(context, name, _MODE, element="ALIGNSTANDARDSYNC")
        hardware_operations.set_device_property(context, name, "ALIGNLIST", element="ALIGNLISTCLEAR")
        logger.info("%s keeps only its newest sync from now on.", name)
    except (AstrometricsError, OSError) as error:
        logger.warning("The mount's driver could not be told to keep only its newest sync: %s", error)
