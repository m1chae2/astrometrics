"""Purpose: Unit tests for capability_promotion.

Description: Verifies that a promotion decision re-validates policy
rules before recording -- an invalid decision must not reach the butler
at all.
"""

from pathlib import Path

import pytest

from wayfindinglib.data_access.delegation_policy_reader import (
    DelegationPolicyValidationError,
    get_delegation_policy,
)
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.delegation import DelegationPolicy, DelegationState, ObservatoryCapability
from wayfindinglib.observatory.control.capability_promotion import (
    apply_promotion_decision,
    set_all_capabilities,
)


@pytest.fixture
def isolated_butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        A fresh, isolated butler instance.
    """
    from astrometricslib import AppConfiguration

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def _turn_commands_off(butler: DiskButler) -> None:
    """Record that Allow Telescope Commands is off; a new library has it on."""
    butler.put(DelegationPolicy(id="default"), "delegation_policy", {"id": "default"})


def test_commands_turned_off_stay_off(isolated_butler: DiskButler) -> None:
    """The choice is recorded, so the default of a new library is not used."""
    set_all_capabilities(isolated_butler, DelegationState.DELEGATED)

    policy = get_delegation_policy(isolated_butler)

    assert not any(policy.is_authoritative(capability) for capability in ObservatoryCapability)


def test_apply_promotion_decision_persists_valid_transition(isolated_butler: DiskButler) -> None:
    """Verify a valid promotion is written to the butler and returned."""
    _turn_commands_off(isolated_butler)
    policy = apply_promotion_decision(
        isolated_butler,
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        DelegationState.SHADOWED,
        evidence_note="starting shadow validation",
    )
    assert policy.state_for(ObservatoryCapability.PLATE_SOLVE_ALIGNMENT) == DelegationState.SHADOWED

    reloaded = isolated_butler.get("delegation_policy", {"id": policy.id})
    assert reloaded.state_for(ObservatoryCapability.PLATE_SOLVE_ALIGNMENT) == DelegationState.SHADOWED


def test_apply_promotion_decision_rejects_invalid_transition_without_persisting(
    isolated_butler: DiskButler,
) -> None:
    """Verify skipping SHADOWED raises and writes nothing to the butler."""
    with pytest.raises(DelegationPolicyValidationError):
        apply_promotion_decision(
            isolated_butler,
            ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
            DelegationState.AUTHORITATIVE,
        )

    reloaded = isolated_butler.get("delegation_policy", {"id": "default"})
    assert reloaded is None


def test_apply_promotion_decision_rejects_safety_shadowed_without_persisting(
    isolated_butler: DiskButler,
) -> None:
    """Verify OBSERVATORY_SAFETY may never be SHADOWED, nothing written."""
    with pytest.raises(DelegationPolicyValidationError):
        apply_promotion_decision(
            isolated_butler,
            ObservatoryCapability.OBSERVATORY_SAFETY,
            DelegationState.SHADOWED,
        )

    reloaded = isolated_butler.get("delegation_policy", {"id": "default"})
    assert reloaded is None


def test_set_all_capabilities_to_delegated_always_succeeds_from_default(isolated_butler: DiskButler) -> None:
    """Verify monitoring mode succeeds for every capability, no evidence."""
    outcome = set_all_capabilities(isolated_butler, DelegationState.DELEGATED)

    assert outcome.rejected == {}
    assert len(outcome.applied) == len(ObservatoryCapability)
    assert all(state == DelegationState.DELEGATED for state in outcome.applied.values())


def test_set_all_capabilities_to_authoritative_rejects_corrections_not_shadowed(
    isolated_butler: DiskButler,
) -> None:
    """Verify controller mode from a fresh policy only promotes safety/mount.

    The three correction capabilities cannot skip SHADOWED, and capture
    depends on all three of them already being AUTHORITATIVE -- neither
    condition holds from an all-DELEGATED starting policy, so only
    OBSERVATORY_SAFETY and MOUNT_CONTROL succeed.
    """
    _turn_commands_off(isolated_butler)
    outcome = set_all_capabilities(isolated_butler, DelegationState.AUTHORITATIVE)

    assert outcome.applied == {
        ObservatoryCapability.OBSERVATORY_SAFETY: DelegationState.AUTHORITATIVE,
        ObservatoryCapability.MOUNT_CONTROL: DelegationState.AUTHORITATIVE,
    }
    assert set(outcome.rejected) == {
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        ObservatoryCapability.AUTOGUIDING,
        ObservatoryCapability.AUTOFOCUS,
        ObservatoryCapability.CAPTURE_ORCHESTRATION,
    }


def test_set_all_capabilities_to_authoritative_succeeds_once_corrections_are_shadowed(
    isolated_butler: DiskButler,
) -> None:
    """Verify controller mode fully succeeds once every precondition is met."""
    _turn_commands_off(isolated_butler)
    for capability in (
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        ObservatoryCapability.AUTOGUIDING,
        ObservatoryCapability.AUTOFOCUS,
    ):
        apply_promotion_decision(
            isolated_butler,
            capability,
            DelegationState.SHADOWED,
        )

    outcome = set_all_capabilities(isolated_butler, DelegationState.AUTHORITATIVE)

    assert outcome.rejected == {}
    assert all(state == DelegationState.AUTHORITATIVE for state in outcome.applied.values())
    assert len(outcome.applied) == len(ObservatoryCapability)


def test_set_all_capabilities_never_writes_a_rejected_capability(isolated_butler: DiskButler) -> None:
    """Verify a rejected capability's prior recorded state is unchanged."""
    _turn_commands_off(isolated_butler)
    set_all_capabilities(isolated_butler, DelegationState.AUTHORITATIVE)

    reloaded = isolated_butler.get("delegation_policy", {"id": "default"})
    assert reloaded.state_for(ObservatoryCapability.AUTOGUIDING) == DelegationState.DELEGATED
