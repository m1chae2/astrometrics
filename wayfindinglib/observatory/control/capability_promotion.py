"""Purpose: Capability Promotion Decisions.

Description: Applies an operator's delegation decision. Building on
`data_access/delegation_policy_reader.py`'s `promote_capability` (which
already re-validates shadow precedence and every snapshot-checkable
policy rule before returning a candidate policy), this module records
the validated decision, for one capability or for all of them.
"""

from collections.abc import Collection
from dataclasses import dataclass, field

from wayfindinglib.data_access.delegation_policy_reader import (
    DelegationPolicyValidationError,
    get_delegation_policy,
    promote_capability,
)
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.delegation import DelegationPolicy, DelegationState, ObservatoryCapability

_AUTHORITATIVE_ORDER = (
    ObservatoryCapability.OBSERVATORY_SAFETY,
    ObservatoryCapability.MOUNT_CONTROL,
    ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
    ObservatoryCapability.AUTOGUIDING,
    ObservatoryCapability.AUTOFOCUS,
    ObservatoryCapability.CAPTURE_ORCHESTRATION,
)
"""Order to promote toward AUTHORITATIVE ("control" mode) in: safety
and mount first (no dependency), then the three correction capabilities
(each only succeeds if already SHADOWED -- `promote_capability`'s own
shadow-precedence check), then capture last (only succeeds once the
three corrections above it just became AUTHORITATIVE -- the dependency
rule `validate_delegation_policy` enforces)."""

_DELEGATED_ORDER = tuple(reversed(_AUTHORITATIVE_ORDER))
"""Order to demote toward DELEGATED ("monitor" mode) in -- the exact
reverse, since DELEGATED has no dependency ordering of its own and
always succeeds, but demoting capture before the capabilities it
depends on keeps the policy in a valid state at every intermediate
step rather than only at the end."""


@dataclass(frozen=True)
class SafetyModeResult:
    """The result of a `set_all_capabilities` bulk delegation-state change.

    A capability that could not legally reach `target_state` is
    recorded in `rejected` with the validation error explaining why,
    never silently skipped or forced -- see
    `Wayfinding_Library_Architecture.md` Section 6.7 (bulk delegation modes).
    """

    applied: dict[ObservatoryCapability, DelegationState] = field(default_factory=dict)
    rejected: dict[ObservatoryCapability, str] = field(default_factory=dict)


def apply_promotion_decision(
    butler: DiskButler,
    capability: ObservatoryCapability,
    new_state: DelegationState,
    *,
    evidence_note: str = "",
    has_guider_calibration: bool = False,
    has_focus_model: bool = False,
) -> DelegationPolicy:
    """Apply an operator's promotion decision and record the result.

    Re-validates the full set of delegation policy rules (via
    `promote_capability`, which raises `DelegationPolicyValidationError`
    on any violation) before writing anything, so an invalid decision
    -- one that would violate shadow precedence, the safety exemption,
    capture's dependency ordering, or calibration presence -- is
    rejected rather than recorded.

    Parameters
    ----------
    butler : `wayfindinglib.drivers.butler.DiskButler`
        The storage layer to read the current policy from and
        write the new one to.
    capability : `ObservatoryCapability`
        The capability being promoted or demoted.
    new_state : `DelegationState`
        The requested new delegation state.
    evidence_note : `str`, optional
        A human-readable note on what evidence motivated this decision.
    has_guider_calibration, has_focus_model : `bool`, optional
        Passed through to `promote_capability`'s validation.

    Returns
    -------
    policy : `DelegationPolicy`
        The new policy, already recorded.
    """
    current_policy = get_delegation_policy(butler)
    new_policy = promote_capability(
        current_policy,
        capability,
        new_state,
        evidence_note=evidence_note,
        has_guider_calibration=has_guider_calibration,
        has_focus_model=has_focus_model,
    )
    butler.put(new_policy, "delegation_policy", {"id": new_policy.id})
    return new_policy


def set_all_capabilities(
    butler: DiskButler,
    target_state: DelegationState,
    *,
    capabilities: Collection[ObservatoryCapability] = tuple(ObservatoryCapability),
    evidence_note: str = "",
    has_guider_calibration: bool = False,
    has_focus_model: bool = False,
) -> SafetyModeResult:
    """Move capabilities toward `target_state`, one at a time.

    A convenience layered on top of the existing per-capability
    `apply_promotion_decision`, mirroring how N.I.N.A. bundles
    per-device driver choices into one profile switch -- this does
    **not** bypass shadow precedence, the safety shadow exemption,
    capture's dependency ordering, or calibration presence. Each
    capability is promoted individually, in the order `target_state`
    requires (see `_AUTHORITATIVE_ORDER`/`_DELEGATED_ORDER`), and a
    capability that cannot legally reach `target_state` yet -- e.g. a
    correction capability not already `SHADOWED`, when moving toward
    `AUTHORITATIVE` -- is recorded in `rejected` rather than silently
    skipped or forced.

    Parameters
    ----------
    butler : `wayfindinglib.drivers.butler.DiskButler`
        The storage layer to read the current policy from and write
        each successful transition to.
    target_state : `DelegationState`
        The state to move every capability toward. `AUTHORITATIVE`
        is "control" mode, `SHADOWED` "shadow" and `DELEGATED` "monitor".
        The last two go in the same reverse order. In "shadow" mode a
        capability that cannot be shadowed is `DELEGATED` instead, so the
        app commands nothing.
    capabilities : `~collections.abc.Collection`, optional
        The capabilities to move. All of them when omitted.
    evidence_note : `str`, optional
        A human-readable note recorded on every successful transition.
    has_guider_calibration, has_focus_model : `bool`, optional
        Passed through to each capability's validation.

    Returns
    -------
    outcome : `SafetyModeResult`
        Which capabilities reached `target_state`, and why any that
        didn't were rejected.
    """
    order = _AUTHORITATIVE_ORDER if target_state == DelegationState.AUTHORITATIVE else _DELEGATED_ORDER
    chosen = [capability for capability in order if capability in capabilities]

    def move(capability: ObservatoryCapability, state: DelegationState) -> DelegationState:
        """Move one capability and save the policy.

        Returns
        -------
        state : `DelegationState`
            Its state now.
        """
        policy = apply_promotion_decision(
            butler,
            capability,
            state,
            evidence_note=evidence_note,
            has_guider_calibration=has_guider_calibration,
            has_focus_model=has_focus_model,
        )
        return policy.state_for(capability)

    applied: dict[ObservatoryCapability, DelegationState] = {}
    rejected: dict[ObservatoryCapability, str] = {}
    if target_state == DelegationState.SHADOWED:
        # Give up every command first. Some capabilities cannot be shadowed,
        # and those must not keep their authority in a mode that only computes.
        for capability in chosen:
            if get_delegation_policy(butler).is_authoritative(capability):
                try:
                    move(capability, DelegationState.DELEGATED)
                except DelegationPolicyValidationError as validation_error:
                    rejected[capability] = str(validation_error)
    for capability in chosen:
        if capability in rejected:
            continue
        try:
            applied[capability] = move(capability, target_state)
        except DelegationPolicyValidationError as validation_error:
            rejected[capability] = str(validation_error)

    return SafetyModeResult(applied=applied, rejected=rejected)
