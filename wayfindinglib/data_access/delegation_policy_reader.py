"""Purpose: Delegation Policy Resolution.

Description: Reads the recorded `DelegationPolicy` -- which system
performs each hardware-facing capability. A new installation, with nothing
recorded, allows this app to command every capability: the user turns that
off, and the choice is recorded and kept. In a recorded policy a capability
with no entry is `DELEGATED`. The safety checks on every motion (altitude,
the Sun, keep-out zones, the park position) do not depend on the policy.

Validity rules (shadow precedence, the `OBSERVATORY_SAFETY` shadow
exemption and capture orchestration's dependency ordering) are enforced
here, not by the schema itself -- `DelegationPolicy` the model only defines
the shape. Ekos and PHD2 calibrate the guider and focus, and keep the
results, so no saved calibration is asked for.

Shadow precedence is enforceable only at the moment of *transition*,
not by inspecting a policy snapshot in isolation: "was this capability
ever shadowed" is a question about history, and a `DelegationPolicy`
carries only each capability's current entry. `validate_delegation_policy`
therefore checks the rules a flat snapshot *can* prove (the safety
exemption, capture's dependency ordering);
`promote_capability` checks shadow precedence by comparing the prior
state it is passed against the requested new state, which is the one
place both are actually available together.
"""

from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)

_DEFAULT_POLICY_ID = "default"

_CORRECTION_CAPABILITIES = (
    ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
    ObservatoryCapability.AUTOGUIDING,
    ObservatoryCapability.AUTOFOCUS,
)
"""Capabilities that compute a correction and must therefore pass through
SHADOWED before reaching AUTHORITATIVE
(`Wayfinding_Library_Architecture.md` Section 2.3, "Computed corrections
pass through shadow")."""


class DelegationPolicyValidationError(ConfigurationError):
    """Raised when a delegation policy violates one of its validity rules."""


def get_delegation_policy(butler: DiskButler) -> DelegationPolicy:
    """Return the recorded `DelegationPolicy`, or that of a new installation.

    Parameters
    ----------
    butler : `wayfindinglib.drivers.butler.DiskButler`
        The storage layer to read from.

    Returns
    -------
    policy : `DelegationPolicy`
        The recorded policy. With none recorded yet, one that makes every
        capability `AUTHORITATIVE`. Nothing is recorded by reading.
    """
    policy = butler.get("delegation_policy", {"id": _DEFAULT_POLICY_ID})
    if policy is not None:
        return policy
    return DelegationPolicy(
        id=_DEFAULT_POLICY_ID,
        capability_delegations=[
            CapabilityDelegation(capability=capability, state=DelegationState.AUTHORITATIVE)
            for capability in ObservatoryCapability
        ],
    )


def validate_delegation_policy(policy: DelegationPolicy) -> None:
    """Enforce the delegation policy's snapshot-checkable validity rules.

    Parameters
    ----------
    policy : `DelegationPolicy`
        The candidate policy to validate.

    Raises
    ------
    DelegationPolicyValidationError
        Raised if either of the two rules below is violated
        (`Wayfinding_Library_Architecture.md` Section 2.3). Shadow
        precedence (a fourth rule) is not checkable from a snapshot and
        is instead enforced by `promote_capability`.

        1. `OBSERVATORY_SAFETY` may never be `SHADOWED`.
        2. `CAPTURE_ORCHESTRATION` may not leave `DELEGATED` while any
           of alignment, guiding, or focus is not `AUTHORITATIVE`.
    """
    state_for = {entry.capability: entry.state for entry in policy.capability_delegations}

    if state_for.get(ObservatoryCapability.OBSERVATORY_SAFETY) == DelegationState.SHADOWED:
        raise DelegationPolicyValidationError("OBSERVATORY_SAFETY may never be SHADOWED")

    capture_state = state_for.get(ObservatoryCapability.CAPTURE_ORCHESTRATION, DelegationState.DELEGATED)
    if capture_state != DelegationState.DELEGATED:
        for capability in _CORRECTION_CAPABILITIES:
            if state_for.get(capability) != DelegationState.AUTHORITATIVE:
                raise DelegationPolicyValidationError(
                    f"CAPTURE_ORCHESTRATION may not leave DELEGATED while {capability} is not AUTHORITATIVE"
                )


def promote_capability(
    policy: DelegationPolicy,
    capability: ObservatoryCapability,
    new_state: DelegationState,
    *,
    evidence_note: str = "",
) -> DelegationPolicy:
    """Return a new `DelegationPolicy` with `capability` moved to `new_state`.

    Checks shadow precedence against `policy`'s *prior* state for
    `capability` -- the one place the old and new states are both
    available together -- then re-validates the full resulting policy
    against every snapshot-checkable rule. A promotion that would
    violate any rule is rejected rather than applied.

    Returns
    -------
    policy : `DelegationPolicy`
        The resulting policy with `capability` moved to `new_state`.

    Raises
    ------
    DelegationPolicyValidationError
        Raised if the transition or the resulting policy would violate
        a validity rule.
    """
    prior_state = policy.state_for(capability)
    if (
        capability in _CORRECTION_CAPABILITIES
        and new_state == DelegationState.AUTHORITATIVE
        and prior_state != DelegationState.SHADOWED
    ):
        raise DelegationPolicyValidationError(
            f"{capability} may not become AUTHORITATIVE except from SHADOWED (current state is {prior_state})"
        )

    remaining = [e for e in policy.capability_delegations if e.capability != capability]
    new_entry = CapabilityDelegation(
        capability=capability, state=new_state, promotion_evidence_note=evidence_note
    )
    candidate = DelegationPolicy(id=policy.id, capability_delegations=[*remaining, new_entry])
    validate_delegation_policy(candidate)
    return candidate
