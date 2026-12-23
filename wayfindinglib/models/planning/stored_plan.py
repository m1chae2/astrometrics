"""Purpose: What the library stores of an observation and of a package.

Description: `StoredObservation` and `StoredPackage` are the rows of the
tables ``observations`` and ``night_packages`` in ``wayfinding.db``. They hold
only what cannot be worked out again: the plan, the user's choices, and when
the app ran each observation. Which frames belong to an observation, how many
there are and what its status is are worked out on every read
(`wayfindinglib.analytics.frame_sharing` and `observation_reading`), so frames
that arrive days later still count.

`SuggestionRecord` is what the suggestion refresh keeps about a suggestion: the
reason it shows, and the codes that stop it from asking twice.
"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.observation_package import ChecklistItem, Fault, WeatherSample

__all__ = ["ObservationRun", "StoredObservation", "StoredPackage", "SuggestionRecord"]


class ObservationRun(BaseModel):
    """One time the app itself took an observation.

    A continued observation has several. `ended_at` moves forward while the
    run goes on, so a run whose program crashed still has a usable end.
    """

    started_at: datetime
    ended_at: datetime
    is_open: bool = Field(default=True, description="Whether the run has not finished.")
    process_id: int = Field(description="The program that runs it. An open run of a dead one has ended.")
    frames_taken: list[int] = Field(
        default_factory=list, description="Frames the camera took for each row of the plan."
    )
    stop_reason: str = Field(
        default="", description="Why it ended early. Empty when every exposure was taken."
    )


class SuggestionRecord(BaseModel):
    """Why the library suggested an observation, and what it was based on.

    An observation the user accepted keeps this, so the refresh does not
    suggest it again.
    """

    source_kind: Literal["rule", "ranking"] = Field(
        description='"rule": a quality rule asked for more frames. "ranking": tonight\'s ranking picked it.'
    )
    rule_name: str = Field(default="", description="The rule that made the suggestion, if any.")
    source_key: str = Field(default="", description="Names what it came from, so it is not added twice.")
    reason: str = Field(default="", description="The reason, in plain words.")
    confidence: str = Field(default="", description="How sure the library is, such as measured.")
    evidence_fingerprint: str = Field(
        default="", description="A short code for the evidence. A dismissal lasts until it changes."
    )
    noise_reduction_per_hour: float | None = Field(
        default=None, description="For a ranking suggestion: how much an hour lowers the noise."
    )
    ranking_use: str = Field(default="", description="For a ranking suggestion: the use it ranks for.")
    observing_night_id: str | None = Field(
        default=None, description="For a ranking suggestion: the night it is for. It ends with that night."
    )
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class StoredObservation(BaseModel):
    """One row of the table ``observations``."""

    id: str
    target_id: str
    configuration_id: str | None = None
    package_id: str | None = None
    night: str | None = None
    state: Literal["suggested", "dismissed", "planned"] = "planned"
    plan: ObservationPlan = Field(default_factory=ObservationPlan)
    suggestion: SuggestionRecord | None = None
    runs: list[ObservationRun] = Field(default_factory=list, description="Oldest first.")
    notes: str = ""
    job_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(default=0, ge=0)


class StoredPackage(BaseModel):
    """One row of the table ``night_packages``."""

    id: str
    night: str
    configuration_id: str
    reason: str = Field(default="", description="Why the last run ended early. Empty when it did not.")
    observation_ids: list[str] = Field(default_factory=list, description="In the order to take them.")
    checklist: list[ChecklistItem] = Field(default_factory=list)
    weather: list[WeatherSample] = Field(default_factory=list)
    faults: list[Fault] = Field(default_factory=list)
    job_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(default=0, ge=0)
