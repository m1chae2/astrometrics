"""Purpose: Environmental Safety Domain Models.

Description: The environmental thresholds a running safety monitor
evaluates against, and the resulting continuously-refreshed verdict.
Three properties are architectural rather than incidental
(`Wayfinding_Library_Architecture.md` Section 6.5):

- No information is told apart from safe weather -- a stale, absent, or
  unparseable reading yields `UNKNOWN`. It does not hold a run back,
  because most observatories have no weather station. A reading that is
  unsafe always does, also when another reading is missing.
- Reopening is not the inverse of closing -- enforced by the safety
  monitor's asymmetric-hysteresis logic, not by this schema.
- Safety authority is not observing authority -- `SafetyAssessment` is
  published continuously, whether or not a run is going on.

`SensorReadings` is the shape of the readings the safety monitor
evaluates. It lives here, in the Foundation, so the weather drivers that
produce readings and the safety monitor that judges them both import it
from below, rather than a driver importing the Control-layer monitor.
"""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

SensorReadings = dict[str, tuple[float, datetime]]
"""Measurement name -> ``(value, observed_at)``.

A measurement absent from the mapping is treated the same as an
unparseable one: both have no entry, and both yield `UNKNOWN` for any
rule that names them.
"""


class SafetyVerdict(StrEnum):
    """The current environmental judgment.

    `UNKNOWN` says that no reading tells whether the weather is safe. It is
    not a level between `SAFE` and `UNSAFE` (see
    `SafetyAssessment.permits_observing`).
    """

    SAFE = "SAFE"
    MARGINAL = "MARGINAL"
    UNSAFE = "UNSAFE"
    UNKNOWN = "UNKNOWN"


class SafetyRule(BaseModel):
    """One environmental threshold the safety monitor evaluates.

    `comparison` names how `unsafe_threshold` is applied to the named
    measurement -- e.g. ``"greater_than"``, ``"less_than"`` -- rather
    than being hardcoded per measurement, so a new sensor is
    configuration, not a new evaluation path
    (`Wayfinding_Library_Architecture.md` Section 6.5).
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str
    measurement: str
    comparison: str
    unsafe_threshold: float
    marginal_threshold: float | None = Field(default=None)
    staleness_bound_s: int = Field(default=120, gt=0)


class SafetyRuleSet(BaseModel):
    """The full configured set of environmental safety rules."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    rules: list[SafetyRule] = Field(default_factory=list)
    settling_period_s: int = Field(
        default=900,
        gt=0,
        description="Duration conditions must remain continuously safe before the enclosure may reopen.",
    )


class SafetyAssessment(BaseModel):
    """The current verdict, which rule produced it, and its freshness."""

    model_config = ConfigDict(populate_by_name=True)

    verdict: SafetyVerdict
    triggering_rule_id: str | None = Field(default=None)
    assessed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    oldest_reading_at: datetime | None = Field(default=None)

    def permits_observing(self) -> bool:
        """Return whether this assessment permits observing to continue.

        `SAFE` permits it, and so does `UNKNOWN`: with no weather
        information the observer watches the sky. `MARGINAL` and `UNSAFE`
        do not.

        Returns
        -------
        permits_observing : `bool`
            Whether this assessment permits observing to continue.
        """
        return self.verdict in {SafetyVerdict.SAFE, SafetyVerdict.UNKNOWN}
