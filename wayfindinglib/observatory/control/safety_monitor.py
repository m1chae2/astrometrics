"""Purpose: Environmental Safety Assessment.

Description: Evaluates a configured `SafetyRuleSet` against sensor
readings and publishes a `SafetyAssessment`, per
`Wayfinding_Library_Architecture.md` Section 6.5. Readings are passed in
as a plain mapping rather than read from a live driver directly, so
rule evaluation is exercisable with no hardware or Execution package
present (Section 7.1, "Safety runs without execution") -- gathering the
mapping from `drivers/indi/weather_controller.py` is a thin, separate
step layered on top.

Three properties are architectural rather than incidental
(`Wayfinding_Library_Architecture.md` Section 6.5):

* **A danger is never hidden by a missing reading.** A reading that is
  missing or stale, or a rule set that is not configured, yields
  `UNKNOWN`, which does not hold a run back. An unsafe reading wins over
  it, and stays in force for `settling_period_s` if the sensor then goes
  silent. Otherwise the most severe verdict determines the outcome.
* **Reopening is not the inverse of closing.** An unsafe verdict takes
  effect immediately; returning to safe requires every rule to have read
  safe continuously for `settling_period_s`.
* **Safety authority is not observing authority.** The assessment is
  computed here, in Control, whether or not a session exists.
"""

from datetime import datetime

from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.models.policy.safety import (
    SafetyAssessment,
    SafetyRule,
    SafetyRuleSet,
    SafetyVerdict,
    SensorReadings,
)

_NON_UNKNOWN_SEVERITY = {
    SafetyVerdict.SAFE: 0,
    SafetyVerdict.MARGINAL: 1,
    SafetyVerdict.UNSAFE: 2,
}


def _evaluate_rule(rule: SafetyRule, readings: SensorReadings, now: datetime) -> SafetyVerdict:
    """Evaluate one rule against the current readings.

    Parameters
    ----------
    rule : `SafetyRule`
        The rule to evaluate.
    readings : `SensorReadings`
        The current sensor readings.
    now : `datetime`
        The current time, used to evaluate staleness.

    Returns
    -------
    verdict : `SafetyVerdict`
        `UNKNOWN` if the named measurement is absent or its reading is
        older than `rule.staleness_bound_s`; otherwise `SAFE`,
        `MARGINAL`, or `UNSAFE` per the configured thresholds.

    Raises
    ------
    ConfigurationError
        If `rule.comparison` names an unrecognized comparison -- a
        configuration error, not a runtime reading problem.
    """
    reading = readings.get(rule.measurement)
    if reading is None:
        return SafetyVerdict.UNKNOWN
    value, observed_at = reading
    if (now - observed_at).total_seconds() > rule.staleness_bound_s:
        return SafetyVerdict.UNKNOWN

    if rule.comparison == "greater_than":
        is_unsafe = value > rule.unsafe_threshold
        is_marginal = rule.marginal_threshold is not None and value > rule.marginal_threshold
    elif rule.comparison == "less_than":
        is_unsafe = value < rule.unsafe_threshold
        is_marginal = rule.marginal_threshold is not None and value < rule.marginal_threshold
    else:
        raise ConfigurationError(f"SafetyRule {rule.id!r} has unrecognized comparison {rule.comparison!r}")

    if is_unsafe:
        return SafetyVerdict.UNSAFE
    if is_marginal:
        return SafetyVerdict.MARGINAL
    return SafetyVerdict.SAFE


def _evaluate_rules(
    rule_set: SafetyRuleSet | None, readings: SensorReadings, now: datetime
) -> tuple[SafetyVerdict, str | None, datetime | None]:
    """Evaluate every rule and combine into one instantaneous verdict.

    Parameters
    ----------
    rule_set : `SafetyRuleSet` or `None`
        The safety rule set to evaluate, if any.
    readings : `SensorReadings`
        The current sensor readings.
    now : `datetime`
        The current time.

    Returns
    -------
    verdict, triggering_rule_id, oldest_reading_at : `tuple`
        The combined verdict, the id of the rule that produced it (or
        `None` for an unconfigured rule set or a `SAFE` verdict), and
        the oldest `observed_at` among readings actually consulted.
    """
    if rule_set is None or not rule_set.rules:
        return SafetyVerdict.UNKNOWN, None, None

    oldest_reading_at: datetime | None = None
    for rule in rule_set.rules:
        reading = readings.get(rule.measurement)
        if reading is not None and (oldest_reading_at is None or reading[1] < oldest_reading_at):
            oldest_reading_at = reading[1]

    verdicts = [(rule.id, _evaluate_rule(rule, readings, now)) for rule in rule_set.rules]
    # An unsafe reading counts whatever the other sensors say.
    for wanted in (SafetyVerdict.UNSAFE, SafetyVerdict.UNKNOWN):
        for rule_id, verdict in verdicts:
            if verdict == wanted:
                return wanted, rule_id, oldest_reading_at

    worst_verdict = SafetyVerdict.SAFE
    triggering_rule_id: str | None = None
    for rule_id, verdict in verdicts:
        if _NON_UNKNOWN_SEVERITY[verdict] > _NON_UNKNOWN_SEVERITY[worst_verdict]:
            worst_verdict = verdict
            triggering_rule_id = rule_id

    return worst_verdict, triggering_rule_id, oldest_reading_at


class SafetyMonitor:
    """Evaluates safety rules over time, applying asymmetric hysteresis.

    Holds the timestamp and verdict of the last non-safe evaluation so
    a return to `SAFE` can be withheld until `settling_period_s` has
    elapsed since then -- state a pure per-call function cannot carry.
    """

    def __init__(self) -> None:
        """Initialize with no prior non-safe reading recorded."""
        self._last_non_safe_at: datetime | None = None
        self._last_non_safe_verdict: SafetyVerdict | None = None
        self._last_non_safe_rule_id: str | None = None

    def evaluate(
        self, rule_set: SafetyRuleSet | None, readings: SensorReadings, now: datetime
    ) -> SafetyAssessment:
        """Evaluate the current readings and apply hysteresis to the verdict.

        Parameters
        ----------
        rule_set : `SafetyRuleSet` or `None`
            The safety rule set to evaluate.
        readings : `SensorReadings`
            The current sensor readings.
        now : `datetime`
            The current evaluation time.

        Returns
        -------
        assessment : `SafetyAssessment`
            The current verdict. An unsafe or unknown result takes
            effect immediately; a safe instantaneous reading is only
            published once `settling_period_s` has elapsed since the
            last non-safe reading.
        """
        raw_verdict, triggering_rule_id, oldest_reading_at = _evaluate_rules(rule_set, readings, now)
        settling_period_s = rule_set.settling_period_s if rule_set is not None else 0
        is_settling = (
            self._last_non_safe_at is not None
            and (now - self._last_non_safe_at).total_seconds() < settling_period_s
        )

        # A sensor that goes silent right after a danger does not end it.
        hides_danger = (
            raw_verdict == SafetyVerdict.UNKNOWN
            and is_settling
            and self._last_non_safe_verdict == SafetyVerdict.UNSAFE
        )
        if raw_verdict != SafetyVerdict.SAFE and not hides_danger:
            self._last_non_safe_at = now
            self._last_non_safe_verdict = raw_verdict
            self._last_non_safe_rule_id = triggering_rule_id
            return SafetyAssessment(
                verdict=raw_verdict,
                triggering_rule_id=triggering_rule_id,
                assessed_at=now,
                oldest_reading_at=oldest_reading_at,
            )

        if not is_settling:
            return SafetyAssessment(
                verdict=SafetyVerdict.SAFE,
                triggering_rule_id=None,
                assessed_at=now,
                oldest_reading_at=oldest_reading_at,
            )

        return SafetyAssessment(
            verdict=self._last_non_safe_verdict,
            triggering_rule_id=self._last_non_safe_rule_id,
            assessed_at=now,
            oldest_reading_at=oldest_reading_at,
        )
