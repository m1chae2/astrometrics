"""Purpose: Change who may command the observatory, for `observatory.safety`.

Description: The delegation policy says, per capability, whether this app
only watches (`DELEGATED`), computes beside the program in charge
(`SHADOWED`) or commands the hardware (`AUTHORITATIVE`). `set_mode` moves
every capability, or chosen ones, toward the state of one of three modes. It
keeps every rule of the policy (`capability_promotion`) and saves the result.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.models.policy.delegation import DelegationState, ObservatoryCapability
from wayfindinglib.observatory.control.capability_promotion import SafetyModeResult, set_all_capabilities

if TYPE_CHECKING:
    from collections.abc import Sequence

    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["MODES", "set_mode"]

MODES = {
    "monitor": DelegationState.DELEGATED,
    "shadow": DelegationState.SHADOWED,
    "control": DelegationState.AUTHORITATIVE,
}
"""Each mode and the state it moves the capabilities toward."""


def set_mode(
    context: ControlContext, mode: str, *, capabilities: Sequence[str] | None = None, reason: str = ""
) -> SafetyModeResult:
    """Move capabilities toward one mode and save the policy.

    ``"monitor"`` always fully succeeds. A capability that may not move yet
    (a correction not yet `SHADOWED`, or capture before the corrections it
    depends on) is listed in ``rejected``, never skipped silently or forced.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage and the saved guider and focus models.
    mode : `str`
        One of `MODES`.
    capabilities : `~collections.abc.Sequence` [`str`], optional
        Names of the capabilities to move. All of them when omitted.
    reason : `str`, optional
        Why, in the operator's words.

    Returns
    -------
    result : `SafetyModeResult`
        Each capability's new state, and why any were refused.

    Raises
    ------
    InvalidArgumentError
        If `mode` or a capability is unknown. Nothing is changed then.
    """
    if mode not in MODES:
        raise InvalidArgumentError(f"mode must be one of: {', '.join(MODES)}.")
    try:
        chosen = [ObservatoryCapability(name) for name in (capabilities or [])]
    except ValueError:
        raise InvalidArgumentError(f"capabilities may name: {', '.join(ObservatoryCapability)}.") from None
    try:
        return set_all_capabilities(
            context.butler,
            MODES[mode],
            capabilities=list(ObservatoryCapability) if capabilities is None else chosen,
            evidence_note=reason,
            has_guider_calibration=context.active_guider_calibration() is not None,
            has_focus_model=context.active_focus_model() is not None,
        )
    finally:
        # A failure half way leaves the changes before it in place.
        context.hand_down_mount_authority()
