"""Purpose: Stop what the app itself is doing, and park if asked.

Description: `stop_run` ends a capture this app has going and, on request,
stops the guiding and parks the mount. A night on Ekos is ended before this
is called (`observation.execution.ekos_session.stop_night`).
`RUN_CAPABILITIES` names what a night needs.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observatory.control import hardware_operations, live_guiding

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["RUN_CAPABILITIES", "stop_run"]

logger = logging.getLogger(__name__)

RUN_CAPABILITIES = (ObservatoryCapability.MOUNT_CONTROL, ObservatoryCapability.CAPTURE_ORCHESTRATION)
"""What the app must be allowed to command to run a night."""


def stop_run(context: ControlContext, park: bool = False) -> None:
    """End the app's own exposure now, and park the mount if asked.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the drivers.
    park : `bool`, optional
        Also stop the guiding, PHD2's too, and park the mount.

    Notes
    -----
    Raises `PermissionDeniedError` before anything is sent, unless
    `CAPTURE_ORCHESTRATION` (to park: `MOUNT_CONTROL`) is `AUTHORITATIVE`.
    A park that is refused raises `UnsafeMotionError`; the mount was then
    stopped where it is.
    """
    hardware_operations.require_authoritative(
        context, ObservatoryCapability.MOUNT_CONTROL if park else ObservatoryCapability.CAPTURE_ORCHESTRATION
    )
    hardware_operations.stop_own_capture(context)
    if not park:
        return
    # When another program guides, its guide loop is not the app's to stop.
    if context.delegation_policy().is_authoritative(ObservatoryCapability.AUTOGUIDING):
        live_guiding.stop_loop(context)
        guiding_driver = context.guiding_driver if context.has_guiding_driver else None
        try:
            if isinstance(guiding_driver, Phd2GuidingDriver):
                guiding_driver.stop_guiding()
        except (AstrometricsError, OSError) as error:
            # The mount is parked all the same.
            logger.warning("PHD2 did not stop guiding before the park: %s", error)
    hardware_operations.park(context)
