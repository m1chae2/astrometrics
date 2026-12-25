"""Purpose: Unit tests for the safe-state outcome model.

Description: Verifies SafeStateOutcome's failed_step tracking.
"""

from wayfindinglib.models.session.safe_state import SafeStateOutcome


def test_safe_state_outcome_tracks_failed_step() -> None:
    """Verify SafeStateOutcome records the first failed step distinctly."""
    outcome = SafeStateOutcome(
        trigger="unsafe_verdict",
        exposure_abandoned=True,
        guiding_stopped=True,
        mount_parked=False,
        failed_step="mount_parked",
    )
    assert outcome.mount_parked is False
    assert outcome.enclosure_closed is False
    assert outcome.failed_step == "mount_parked"
