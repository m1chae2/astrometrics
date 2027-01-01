"""Purpose: Stop what the app itself is doing, and park if asked.

Description: `stop_run` ends a capture this app has going and, on request,
parks the mount. A night on Ekos is ended before this
is called (`observation.execution.ekos_session.stop_night`).
`RUN_CAPABILITIES` names what a night needs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["RUN_CAPABILITIES", "stop_run"]

RUN_CAPABILITIES = (ObservatoryCapability.MOUNT_CONTROL, ObservatoryCapability.CAPTURE_ORCHESTRATION)
"""What the app must be allowed to command to run a night."""


def stop_run(context: ControlContext, park: bool = False) -> None:
    """End the app's own exposure now, and park the mount if asked.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the drivers.
    park : `bool`, optional
        Also park the mount, which stops the guiding first.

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
    hardware_operations.park(context)
