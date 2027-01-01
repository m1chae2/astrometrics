"""Purpose: The record of one night's schedule of observations.

Description: An `ObservationSchedule` is a night's group of observations, in
the order they are to be taken. A target may be in it more than once. A night
may also hold dark frames of its own, with no target. It also keeps the
checklist of fixes the user means to try, the weather of the night
and any faults of the equipment.

`status`, `reason`, `observations` and the times of the night are worked out
when a schedule is read. What is stored is `StoredSchedule`
(`stored_plan.py`).
"""

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import CaptureSetting
from wayfindinglib.models.planning.observation import ExposureRequest, Observation

__all__ = [
    "ChecklistItem",
    "Fault",
    "ObservationSchedule",
    "ScheduleEvent",
    "ScheduleMoon",
    "WeatherSample",
]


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
    """One fix the user means to try, kept with the night's schedule.

    The rule name and capture setting say what the fix is about. Ticking
    the item records when the user did it.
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


class ScheduleMoon(BaseModel):
    """The Moon during the night."""

    illumination_percent: float = Field(description="The lit part of the Moon, from 0 to 100.")
    is_up_at_sunset: bool = Field(
        default=False,
        description="Whether it is up at sunset. With no rise or set, it says if it is up all night.",
    )
    rise_at: datetime | None = Field(
        default=None, description="When it rises between sunset and sunrise. `None` if it does not."
    )
    set_at: datetime | None = Field(
        default=None, description="When it sets between sunset and sunrise. `None` if it does not."
    )


class ScheduleEvent(BaseModel):
    """One thing the night holds, in running order."""

    kind: Literal["setup", "target", "gap", "dark", "darks"] = Field(
        description="``dark`` is full darkness with nothing planned, ``darks`` the calibration frames."
    )
    state: Literal["done", "running", "next"] = Field(description="Whether it is over, on or to come.")
    start_at: datetime | None = None
    end_at: datetime | None = None
    duration_s: float = Field(default=0.0, description="How long it takes, in seconds.")
    observation_id: str | None = Field(default=None, description="Of a setup or a target.")
    step: str | None = Field(default=None, description="What a setup under way does.")


class ObservationSchedule(BaseModel):
    """A night's observations, in the order they are to be taken."""

    id: str
    night: str = Field(description="The observing night, ``YYYY-MM-DD``: the local date it begins.")
    configuration_id: str = Field(description="The equipment the night is planned for.")
    status: str = Field(
        description="``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``."
    )
    reason: str = Field(default="", description="Why it has this status, in one sentence.")
    observations: list[Observation] = Field(default_factory=list)
    calibration: list[ExposureRequest] = Field(
        default_factory=list,
        description="The night's own calibration frames, which belong to no target: dark, flat and bias "
        "rows. They are taken after the targets, together with those of the observations, equal ones once: "
        "flats first, then darks and biases.",
    )
    calibration_taken: list[int] | None = Field(
        default=None,
        description="Of each row of `calibration`, in order, the frames taken: the library's frames of "
        "the night at its settings, at most its count. Worked out when "
        "the schedule is read and not stored, so `update` does not take it. `None` in a list of "
        "schedules.",
    )
    checklist: list[ChecklistItem] = Field(default_factory=list)
    weather: list[WeatherSample] = Field(default_factory=list)
    faults: list[Fault] = Field(default_factory=list)
    job_id: str | None = Field(default=None, description="The job that ran or suggested it.")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(
        default=0, ge=0, description="Counts the changes. A change made from an older copy is refused."
    )
    sunset_at: datetime | None = Field(
        default=None,
        description="When the Sun sets before this night. This and the fields below are worked out when "
        "the schedule is read, and are `None` in a list of schedules. Also `None` with no site set.",
    )
    dark_start_at: datetime | None = Field(
        default=None, description="When it is fully dark (Sun 18 degrees down). `None` if it never is."
    )
    dark_end_at: datetime | None = Field(default=None, description="When full darkness ends.")
    sunrise_at: datetime | None = Field(default=None, description="When the Sun rises after this night.")
    moon: ScheduleMoon | None = Field(default=None, description="The Moon this night.")
    events: list[ScheduleEvent] | None = Field(
        default=None, description="What the night holds, in running order."
    )
    light_frames: int | None = Field(default=None, description="Pictures of the sky planned.")
    light_frames_taken: int | None = Field(default=None, description="Those taken.")
    light_left_s: float | None = Field(
        default=None, description="Time the ones still to be taken need, in seconds, without setup."
    )
