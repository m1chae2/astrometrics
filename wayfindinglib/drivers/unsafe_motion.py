"""Purpose: The error raised when a command to the mount is refused as unsafe.

Description: The gate in `wayfindinglib.drivers.indi.motion_gate` raises
`UnsafeMotionError` instead of sending a command that could point the
telescope below the horizon, past a limit, or somewhere that cannot be
checked. It is a `ConflictError`: the request was understood, but the state
of the mount forbids it. It is not one of the errors in ``INDI_ERRORS``, so
code that catches those never hides it.

The text of the other refusal, for monitor mode, is here too. That one is a
`PermissionDeniedError`: the app may not command anything then.
"""

from enum import StrEnum
from typing import Any

from astrometricslib.exceptions import ConflictError

__all__ = ["MONITOR_MODE_REFUSAL", "UnsafeMotionError", "UnsafeMotionReason", "refusal_details"]

MONITOR_MODE_REFUSAL = (
    "In monitor mode this app sends nothing to the equipment. "
    "Use the program that runs the telescope, such as Ekos."
)
"""What the user reads when monitor mode refuses a write to a device."""


class UnsafeMotionReason(StrEnum):
    """Why a command was refused."""

    POSITION_UNKNOWN = "position_unknown"
    SITE_UNKNOWN = "site_unknown"
    SITE_MISMATCH = "site_mismatch"
    TIME_UNKNOWN = "time_unknown"
    PIER_SIDE_UNKNOWN = "pier_side_unknown"
    BELOW_ALTITUDE_LIMIT = "below_altitude_limit"
    ABOVE_ALTITUDE_LIMIT = "above_altitude_limit"
    PATH_BELOW_HORIZON = "path_below_horizon"
    PARK_BELOW_HORIZON = "park_below_horizon"
    PAST_MERIDIAN_LIMIT = "past_meridian_limit"
    SYNC_TOO_FAR = "sync_too_far"
    HOUR_ANGLE_LIMIT = "hour_angle_limit"
    ENCLOSURE_CLOSED = "enclosure_closed"
    MOUNT_NOT_PARKED = "mount_not_parked"
    CANNOT_BE_CHECKED = "cannot_be_checked"


class UnsafeMotionError(ConflictError):
    """A command to the mount was refused because it is not known to be safe.

    The message is a sentence for the user. ``details`` holds the facts:
    ``reason`` (an `UnsafeMotionReason` value) and, where they apply,
    ``limit`` and ``value``.
    """


def refusal_details(
    reason: UnsafeMotionReason,
    *,
    limit: float | None = None,
    value: float | None = None,
    **facts: Any,
) -> dict[str, Any]:
    """Build the ``details`` of an `UnsafeMotionError`.

    Parameters
    ----------
    reason : `UnsafeMotionReason`
        Why the command was refused.
    limit : `float`, optional
        The limit that would be crossed.
    value : `float`, optional
        The value that crosses it.
    **facts
        More facts. Every value must be JSON-safe.

    Returns
    -------
    details : `dict` [`str`, `Any`]
        The facts, with the numbers rounded.
    """
    details: dict[str, Any] = {"reason": reason.value, **facts}
    if limit is not None:
        details["limit"] = round(float(limit), 3)
    if value is not None:
        details["value"] = round(float(value), 3)
    return details
