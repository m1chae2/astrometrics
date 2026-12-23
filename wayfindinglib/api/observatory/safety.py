"""Purpose: `observatory.safety`, who may command the equipment.

Description: `set_mode` changes the delegation policy, which says for each
capability whether this app may command it. The rules, the weather verdict,
the enclosure and the policy are the ``safety`` part of
`observatory.get_status`. The private methods judge weather readings
against the saved safety rules, open and close the enclosure and run the
safe-state sequence. Enclosure commands need `OBSERVATORY_SAFETY` to be
`AUTHORITATIVE`.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from wayfindinglib.api.observatory.context import ControlChild
from wayfindinglib.models.policy.safety import SafetyAssessment, SafetyRuleSet, SensorReadings
from wayfindinglib.models.session.safe_state import SafeStateOutcome
from wayfindinglib.tasks.control_tasks.capability_promotion import SafetyModeResult
from wayfindinglib.tasks.control_tasks.safe_state import SafeStateSteps

__all__ = ["SafetyControl"]


class SafetyControl(ControlChild):
    """Keep the observatory safe and decide who may command it."""

    def set_mode(
        self,
        mode: Literal["monitor", "shadow", "control"],
        *,
        capabilities: Sequence[str] | None = None,
        reason: str = "",
    ) -> SafetyModeResult:
        """Choose who may command the equipment, and save the choice.

        ``"monitor"`` moves the capabilities to `DELEGATED`: another
        program, such as Ekos, runs the equipment, and this app sends
        nothing. This always fully succeeds. ``"shadow"`` moves them to
        `SHADOWED`: the app works out what it would do, next to the program
        in charge, and commands nothing. ``"control"`` moves them toward
        `AUTHORITATIVE`: the app commands. A correction (alignment, guiding,
        focus) must be shadowed first, and capture needs all three. A
        capability that may not move yet is listed in ``rejected`` with the
        reason; it is never skipped silently or forced.

        Owner:
            wayfindinglib.tasks.control_tasks.delegation_changes.set_mode

        Parameters
        ----------
        mode : `str`
            ``"monitor"``, ``"shadow"`` or ``"control"``.
        capabilities : `~collections.abc.Sequence` [`str`], optional
            Change only these, such as ``["MOUNT_CONTROL"]``. The names are
            those in the ``safety`` part of `observatory.get_status`. Every
            capability when omitted.
        reason : `str`, optional
            Why, in the operator's words. It is kept with the choice.

        Returns
        -------
        result : `SafetyModeResult`
            ``applied`` (the capabilities that reached the mode's state) and
            ``rejected`` (why the others did not).

        Notes
        -----
        Raises `InvalidArgumentError` for an unknown mode or capability.
        """
        from wayfindinglib.tasks.control_tasks.delegation_changes import set_mode

        return set_mode(self._context, mode, capabilities=capabilities, reason=reason)

    def _assess(self, readings: SensorReadings, now: datetime | None = None) -> SafetyAssessment:
        """Judge weather readings against the saved safety rules.

        The verdict waits before it turns safe again after an unsafe
        reading. The time of the last unsafe reading is kept between calls
        made through the same `observatory`.

        Parameters
        ----------
        readings : `SensorReadings`
            The weather readings.
        now : `datetime`, optional
            The time of the readings. Now when omitted.

        Returns
        -------
        assessment : `SafetyAssessment`
            The verdict, the rule that produced it, and how fresh it is.
        """
        from wayfindinglib.tasks.control_tasks import hardware_operations

        return hardware_operations.assess_safety(self._context, readings, now)

    def _save_rule_set(self, rule_set: SafetyRuleSet) -> None:
        """Save `rule_set` as the active safety rules.

        Parameters
        ----------
        rule_set : `SafetyRuleSet`
            The rules.
        """
        from wayfindinglib.data_access.safety_policy_reader import save_safety_rule_set

        save_safety_rule_set(self._context.butler, rule_set)

    def _execute_safe_state(self, trigger: str, steps: SafeStateSteps) -> SafeStateOutcome:
        """Run the ordered safe-state sequence and record it.

        Parameters
        ----------
        trigger : `str`
            Why the sequence was started.
        steps : `SafeStateSteps`
            The device operations the sequence calls.

        Returns
        -------
        outcome : `SafeStateOutcome`
            What each step did.
        """
        from wayfindinglib.tasks.control_tasks.safe_state import execute

        return execute(trigger, steps)

    def _open_enclosure(self) -> bool:
        """Open the enclosure.

        Returns
        -------
        success : `bool`
            Whether the open command was issued and confirmed.
        """
        from wayfindinglib.tasks.control_tasks import hardware_operations

        return hardware_operations.open_enclosure(self._context)

    def _close_enclosure(self) -> bool:
        """Close the enclosure, refusing if the mount is not clear of it.

        Returns
        -------
        success : `bool`
            Whether the close command was issued and confirmed.
        """
        from wayfindinglib.tasks.control_tasks import hardware_operations

        return hardware_operations.close_enclosure(self._context)
