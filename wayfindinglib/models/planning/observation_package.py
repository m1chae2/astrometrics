"""Purpose: The record of one night's package of observations.

Description: An `ObservationPackage` is a night's group of observations, in
the order they are to be taken. A target may be in it more than once. It also
keeps the checklist of fixes the user means to try, the weather of the night
and any faults of the equipment.

`status`, `reason` and `observations` are worked out when a package is read.
What is stored is `StoredPackage` (`stored_plan.py`).
"""

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import CaptureSetting
from wayfindinglib.models.planning.observation import Observation

__all__ = ["ChecklistItem", "Fault", "ObservationPackage", "WeatherSample"]


class WeatherSample(BaseModel):
    """The weather at one moment, as the equipment reported it."""

    time: datetime
    ambient_temperature_c: float | None = None
    humidity_percent: float | None = None
    dew_point_c: float | None = None


class Fault(BaseModel):
    """One failure of a device during the night."""

    time: datetime
    device: str
    reason: str
    recovered: bool = False


class ChecklistItem(BaseModel):
    """One fix the user means to try, kept with the night's package.

    The rule name and capture setting say what the fix is about. Ticking
    the item records when the user did it. Whether a ticked item comes back
    is never stored: the library works that out from the measurements taken
    since the tick.
    """

    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(default_factory=lambda: str(uuid4()), alias="itemId")
    rule: str = Field(alias="rule", description="The name of the quality rule that raised the item.")
    capture_setting: CaptureSetting | None = Field(
        default=None, alias="captureSetting", description="The capture setting the item is about."
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="createdAt")
    ticked_at: datetime | None = Field(
        default=None, alias="tickedAt", description="When the user last ticked the item. None: not ticked."
    )
    tick_history: list[datetime] = Field(
        default_factory=list,
        alias="tickHistory",
        description="Every time the item was ticked, oldest first. The last one equals `ticked_at`.",
    )
    note: str = Field(default="", alias="note")
    label: str = Field(
        default="",
        alias="label",
        description="The item in plain words, for display. Filled from the rule's plain wording, and "
        "from its purpose for an item stored without one.",
    )


class ObservationPackage(BaseModel):
    """A night's observations, in the order they are to be taken."""

    id: str
    night: str = Field(description="The observing night, ``YYYY-MM-DD``: the local date it begins.")
    configuration_id: str = Field(description="The equipment the night is planned for.")
    status: str = Field(
        description="``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``."
    )
    reason: str = Field(default="", description="Why it has this status, in one sentence.")
    observations: list[Observation] = Field(default_factory=list)
    checklist: list[ChecklistItem] = Field(default_factory=list)
    weather: list[WeatherSample] = Field(default_factory=list)
    faults: list[Fault] = Field(default_factory=list)
    job_id: str | None = Field(default=None, description="The job that ran or suggested it.")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(
        default=0, ge=0, description="Counts the changes. A change made from an older copy is refused."
    )
