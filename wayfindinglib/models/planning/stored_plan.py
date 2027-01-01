"""Purpose: What the library stores of an observation and of a schedule.

Description: `StoredObservation` and `StoredSchedule` are the rows of the
tables ``observations`` and ``night_schedules`` in ``wayfinding.db``. They hold
only what cannot be worked out again: the plan, the user's choices, and when
the app ran each observation. Which frames belong to an observation, how many
there are and what its status is are worked out on every read
(`wayfindinglib.shared.frame_sharing` and `observation_reading`), so frames
that arrive days later still count.

`SuggestionRecord` is what the library keeps about a suggestion: the reason it
shows, the gain, and a code for the evidence.
"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field

from wayfindinglib.models.planning.observation import ExposureRequest, ObservationPlan
from wayfindinglib.models.planning.observation_schedule import ChecklistItem, Fault, WeatherSample

__all__ = ["CarriedCalibration", "ObservationRun", "StoredObservation", "StoredSchedule", "SuggestionRecord"]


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
    capture_started_at: datetime | None = Field(
        default=None, description="When the first exposure began, after the slew. `None` if not recorded."
    )
    pauses_s: list[float] = Field(
        default_factory=list,
        description="Seconds lost between two frames of a row, without the row's own delay.",
    )
    dither_pauses_s: list[float] = Field(
        default_factory=list, description="The same, for the pauses that held a dither."
    )


class SuggestionRecord(BaseModel):
    """Why the library suggested an observation, and what it was based on.

    It stays on the observation for good, whatever its status becomes. An
    observation that someone creates has none.
    """

    reason: str = Field(default="", description="The reason, in plain words.")
    confidence: str = Field(default="", description="How sure the library is: partly_measured or estimate.")
    use: str = Field(default="", description="``imaging``, ``photometry`` or ``spectroscopy``.")
    noise_reduction_per_hour: float | None = Field(
        default=None, description="How much an hour lowers the noise, from 0 to 1."
    )
    limiting_magnitude_now: float | None = Field(
        default=None, description="The faintest star the stack shows now."
    )
    limiting_magnitude_after: float | None = Field(
        default=None, description="The faintest star it would show with the exposures taken."
    )
    evidence_fingerprint: str = Field(
        default="", description="A short code for the stack. A dismissal lasts until it changes."
    )


class StoredObservation(BaseModel):
    """One row of the table ``observations``."""

    id: str
    target_id: str
    configuration_id: str | None = None
    # Read under its old name too.
    schedule_id: str | None = Field(default=None, validation_alias=AliasChoices("schedule_id", "package_id"))
    night: str | None = None
    state: Literal["suggested", "dismissed", "planned"] = "planned"
    plan: ObservationPlan = Field(default_factory=ObservationPlan)
    suggestion: SuggestionRecord | None = None
    placed_by_app: bool = Field(
        default=False,
        description="Set while a suggestion is in a schedule because the app chose it, and you have not "
        "changed it. Taken out before it ran, it is a suggestion again.",
    )
    runs: list[ObservationRun] = Field(default_factory=list, description="Oldest first.")
    notes: str = ""
    skipped_at: datetime | None = Field(
        default=None,
        description="When the user ended this target for good tonight. No later run takes it.",
    )
    finished_at: datetime | None = Field(
        default=None,
        description="When the user marked it finished with the pictures it has. No run takes another "
        "picture of it; its darks are still taken.",
    )
    telescope_rows: dict[int, int] | None = Field(
        default=None,
        description="By a row's place in the plan, the frames the telescope's count stands for: those "
        "from before the send and those taken since. `None` once the library alone counts.",
    )
    telescope_send: str | None = Field(
        default=None, description="The id of the latest send to the telescope that held this observation."
    )
    telescope_settled: bool = Field(
        default=False,
        description="Set once that send's frames were downloaded, so its count is no longer kept.",
    )
    job_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(default=0, ge=0)


class CarriedCalibration(BaseModel):
    """A `calibration` row that earlier nights did not finish."""

    row: ExposureRequest = Field(description="The settings the row is counted by.")
    since_night: str = Field(description="The first night whose frames count for it.")
    credited: int = Field(description="How many of the frames since then the earlier nights kept.")


class StoredSchedule(BaseModel):
    """One row of the table ``night_schedules``."""

    id: str
    night: str
    configuration_id: str
    state: Literal["suggested", "planned"] = "planned"
    reason: str = Field(default="", description="Why the last run ended early. Empty when it did not.")
    observation_ids: list[str] = Field(default_factory=list, description="In the order to take them.")
    calibration: list[ExposureRequest] = Field(
        default_factory=list,
        description="The night's own dark, flat and bias rows. A record without any has none.",
    )
    carried_calibration: list[CarriedCalibration] = Field(
        default_factory=list, description="The rows of `calibration` that came from earlier nights."
    )
    calibration_moved_on: int | None = Field(
        default=None,
        description="Set once the night is over and its calibration was dealt with: the dark and bias "
        "frames that moved on to a later night, 0 when none did. `calibration` then holds what the night "
        "took of darks and biases, which is not counted again, and its flat rows as they were.",
    )
    checklist: list[ChecklistItem] = Field(default_factory=list)
    weather: list[WeatherSample] = Field(default_factory=list)
    faults: list[Fault] = Field(default_factory=list)
    job_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(default=0, ge=0)
