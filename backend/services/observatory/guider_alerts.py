"""Purpose: Tell what PHD2, the guiding program, warns about, in plain words.

Description: The library keeps PHD2's warnings, one for each kind of trouble,
with the time each began (``warnings`` of the live guiding). `guider_alerts`
makes one alert of each, which the system state carries to the desktop app and
to a phone. Its kind is not one that makes a sound or buzzes a phone.

A warning that another alert already tells is left out: a lost camera or mount
shows as "Guiding lost" or as a disconnected device.

A warning is told only while a session runs or is paused, or while PHD2 guides.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from backend.services.infrastructure.system_status_service import SystemAlert

_WORDS = {
    "camera_lost": "PHD2 lost the guide camera",
    "mount_lost": "PHD2 lost the mount",
    "ra_correction": "PHD2 cannot correct RA",
    "dec_correction": "PHD2 cannot correct DEC",
    "calibration_failed": "PHD2 calibration failed",
    "pulses_refused": "Mount refuses guide corrections",
    "guide_speed_changed": "Guide speed changed since calibration",
    "pier_side_unknown": "Calibration cannot follow a meridian flip",
    "calibrated_too_far_from_equator": "Calibrated too far from the equator",
    "rotator_moved": "Camera turned since calibration",
    "pixel_size_changed": "Guide camera pixel size changed",
}
"""The words of each code of the library's warnings. A code with no words here
is an error that the library does not know; PHD2's own text is shown then."""

_TOLD_ELSEWHERE = frozenset({"camera_lost", "mount_lost"})
"""Warnings that "Guiding lost" or a disconnected device already tell."""

_EQUIPMENT_KINDS = frozenset({"guiding_lost", "device_lost"})


def guider_alerts(
    warnings: Sequence[dict[str, Any]],
    *,
    others: Sequence[dict[str, str]],
    phase: str | None,
    guiding_state: str | None,
) -> list[dict[str, str]]:
    """Make the alerts of what PHD2 warns about.

    Parameters
    ----------
    warnings : `~collections.abc.Sequence` [`dict`]
        ``code``, ``text`` and ``since`` (Unix seconds) of each, as the live
        guiding gives them.
    others : `~collections.abc.Sequence` [`dict`]
        The other alerts raised now (the fields of `SystemAlert`).
    phase : `str` or `None`
        Where the session stands (`TargetImagingExecutor.night_phase`).
    guiding_state : `str` or `None`
        What the guider does, `None` when it does not guide.

    Returns
    -------
    alerts : `list` of `dict`
        The fields of `SystemAlert`; empty when there is nothing to tell.
    """
    if phase == "closing" or (phase is None and guiding_state is None):
        return []
    is_told = any(alert["kind"] in _EQUIPMENT_KINDS for alert in others)
    return [
        SystemAlert(
            id=f"guider_warning:{warning['code']}:{int(warning['since'])}",
            kind="guider_warning",
            message=_WORDS.get(warning["code"]) or warning["text"],
            since=datetime.fromtimestamp(warning["since"], UTC).isoformat(),
        ).model_dump()
        for warning in warnings
        if not (is_told and warning["code"] in _TOLD_ELSEWHERE)
    ]
