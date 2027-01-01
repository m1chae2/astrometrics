"""Purpose: Unit tests for delegation policy resolution and validation.

Description: Verifies get_delegation_policy() allows every capability
when nothing is recorded yet, validate_delegation_policy() rejects each of its
three snapshot-checkable rules, and promote_capability() enforces
shadow precedence at the point of transition plus re-validates the
resulting policy.
"""

from pathlib import Path

import pytest

from wayfindinglib.data_access.delegation_policy_reader import (
    DelegationPolicyValidationError,
    get_delegation_policy,
    promote_capability,
    validate_delegation_policy,
)
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)


@pytest.fixture
def isolated_butler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Overrides `_find_config_file` directly via `monkeypatch.setattr`
    rather than the `ASTROMETRICS_CONFIG_PATH` env var, which
    `astrometricslib/conftest.py`'s session-scoped class-level override
    makes silently ineffective when this session also collects
    `astrometricslib/`.

    Returns
    -------
    butler : `DiskButler`
        The constructed, isolated butler.
    """
    from astrometricslib import AppConfiguration

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def _policy(*entries: CapabilityDelegation) -> DelegationPolicy:
    return DelegationPolicy(id="default", capability_delegations=list(entries))


def test_a_new_installation_allows_every_command(isolated_butler: DiskButler) -> None:
    """With nothing recorded, the app may command; reading records nothing."""
    policy = get_delegation_policy(isolated_butler)

    assert all(policy.is_authoritative(capability) for capability in ObservatoryCapability)
    validate_delegation_policy(policy)
    assert isolated_butler.get("delegation_policy", {"id": "default"}) is None


def test_a_recorded_policy_without_an_entry_leaves_it_delegated(isolated_butler: DiskButler) -> None:
    """A choice made earlier is not widened by the new default."""
    isolated_butler.put(_policy(), "delegation_policy", {"id": "default"})

    policy = get_delegation_policy(isolated_butler)

    assert not any(policy.is_authoritative(capability) for capability in ObservatoryCapability)


def test_get_delegation_policy_reads_persisted_value(isolated_butler: DiskButler) -> None:
    """Verify a recorded policy is returned as-is."""
    recorded = _policy(
        CapabilityDelegation(
            capability=ObservatoryCapability.MOUNT_CONTROL, state=DelegationState.AUTHORITATIVE
        )
    )
    isolated_butler.put(recorded, "delegation_policy", {"id": "default"})
    policy = get_delegation_policy(isolated_butler)
    assert policy.is_authoritative(ObservatoryCapability.MOUNT_CONTROL) is True


def test_validate_rejects_shadowed_safety() -> None:
    """Verify OBSERVATORY_SAFETY may never be SHADOWED."""
    policy = _policy(
        CapabilityDelegation(
            capability=ObservatoryCapability.OBSERVATORY_SAFETY, state=DelegationState.SHADOWED
        )
    )
    with pytest.raises(DelegationPolicyValidationError, match="OBSERVATORY_SAFETY"):
        validate_delegation_policy(policy)


def test_validate_rejects_capture_orchestration_without_dependencies_authoritative() -> None:
    """Verify CAPTURE_ORCHESTRATION needs alignment/guiding/focus ready."""
    policy = _policy(
        CapabilityDelegation(
            capability=ObservatoryCapability.CAPTURE_ORCHESTRATION, state=DelegationState.AUTHORITATIVE
        )
    )
    with pytest.raises(DelegationPolicyValidationError, match="CAPTURE_ORCHESTRATION"):
        validate_delegation_policy(policy)


def test_validate_accepts_capture_orchestration_when_dependencies_authoritative() -> None:
    """Verify CAPTURE_ORCHESTRATION passes once dependencies are ready."""
    policy = _policy(
        CapabilityDelegation(
            capability=ObservatoryCapability.PLATE_SOLVE_ALIGNMENT, state=DelegationState.AUTHORITATIVE
        ),
        CapabilityDelegation(
            capability=ObservatoryCapability.AUTOGUIDING, state=DelegationState.AUTHORITATIVE
        ),
        CapabilityDelegation(capability=ObservatoryCapability.AUTOFOCUS, state=DelegationState.AUTHORITATIVE),
        CapabilityDelegation(
            capability=ObservatoryCapability.CAPTURE_ORCHESTRATION, state=DelegationState.AUTHORITATIVE
        ),
    )
    validate_delegation_policy(policy)  # does not raise


@pytest.mark.parametrize("capability", [ObservatoryCapability.AUTOGUIDING, ObservatoryCapability.AUTOFOCUS])
def test_validate_asks_for_no_saved_calibration(capability: ObservatoryCapability) -> None:
    """Ekos and PHD2 keep the calibrations, so the app needs none saved."""
    validate_delegation_policy(
        _policy(CapabilityDelegation(capability=capability, state=DelegationState.SHADOWED))
    )


def test_promote_rejects_authoritative_without_prior_shadow() -> None:
    """Verify a capability cannot jump DELEGATED to AUTHORITATIVE directly."""
    policy = _policy()  # AUTOGUIDING defaults to DELEGATED
    with pytest.raises(DelegationPolicyValidationError, match="SHADOWED"):
        promote_capability(
            policy,
            ObservatoryCapability.AUTOGUIDING,
            DelegationState.AUTHORITATIVE,
        )


def test_promote_allows_delegated_to_shadowed() -> None:
    """Verify DELEGATED -> SHADOWED is always allowed for a correction."""
    policy = _policy()
    promoted = promote_capability(policy, ObservatoryCapability.AUTOGUIDING, DelegationState.SHADOWED)
    assert promoted.is_shadowed(ObservatoryCapability.AUTOGUIDING) is True


def test_promote_allows_shadowed_to_authoritative() -> None:
    """Verify SHADOWED -> AUTHORITATIVE satisfies shadow precedence."""
    policy = _policy(
        CapabilityDelegation(capability=ObservatoryCapability.AUTOGUIDING, state=DelegationState.SHADOWED)
    )
    promoted = promote_capability(policy, ObservatoryCapability.AUTOGUIDING, DelegationState.AUTHORITATIVE)
    assert promoted.is_authoritative(ObservatoryCapability.AUTOGUIDING) is True


def test_promote_mount_control_exempt_from_shadow_precedence() -> None:
    """Verify MOUNT_CONTROL goes DELEGATED -> AUTHORITATIVE directly."""
    policy = _policy()
    promoted = promote_capability(policy, ObservatoryCapability.MOUNT_CONTROL, DelegationState.AUTHORITATIVE)
    assert promoted.is_authoritative(ObservatoryCapability.MOUNT_CONTROL) is True


def test_promote_preserves_other_capabilities_unchanged() -> None:
    """Verify promoting one capability does not disturb another's state."""
    policy = _policy(
        CapabilityDelegation(
            capability=ObservatoryCapability.MOUNT_CONTROL, state=DelegationState.AUTHORITATIVE
        )
    )
    promoted = promote_capability(policy, ObservatoryCapability.AUTOGUIDING, DelegationState.SHADOWED)
    assert promoted.is_authoritative(ObservatoryCapability.MOUNT_CONTROL) is True
    assert promoted.is_shadowed(ObservatoryCapability.AUTOGUIDING) is True


def test_promote_rejects_when_resulting_policy_violates_snapshot_rule() -> None:
    """Verify promote_capability re-validates the resulting policy.

    Capture needs no shadowing of its own, but it cannot be promoted while
    the corrections it depends on are not commanded by the app.
    """
    with pytest.raises(DelegationPolicyValidationError, match="CAPTURE_ORCHESTRATION"):
        promote_capability(
            _policy(), ObservatoryCapability.CAPTURE_ORCHESTRATION, DelegationState.AUTHORITATIVE
        )
