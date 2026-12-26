"""Purpose: The working state of a run of the night's schedule.

Description: While the app runs a schedule, the run keeps an
`ScheduleRunState` in memory: one queue entry for each observation that
still has exposures to take, and the state of each. It is built from the
stored schedule before every step and is never stored. What the run did is
written to the observations (`schedule_run`).
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from wayfindinglib.models.planning.observation import DitherConfig, ExposureRequest


class RunStatus(StrEnum):
    """The state of a run.

    `SUSPENDED` means an unsafe verdict halted the run without ending the
    night, since conditions may clear.
    """

    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    SUSPENDED = "SUSPENDED"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


class QueueEntryStatus(StrEnum):
    """The state of one queue entry."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class QueuedObservation(BaseModel):
    """One observation to take, with only the exposures that are missing."""

    id: str = Field(description="The observation's id.")
    target_id: str
    exposure_requests: list[ExposureRequest] = Field(default_factory=list)
    plan_rows: list[int] = Field(
        default_factory=list, description="The place in the plan of each exposure request."
    )
    dither_config: DitherConfig | None = None
    computed_start_time: datetime | None = Field(default=None, description="When it may start.")
    not_before: datetime | None = Field(default=None, description="The earliest moment of its first picture.")
    actual_start_time: datetime | None = None
    actual_end_time: datetime | None = None
    frames_captured: int = Field(default=0, ge=0)
    status: QueueEntryStatus = QueueEntryStatus.PENDING
    status_detail: str = ""


class ScheduleRunState(BaseModel):
    """The queue and the state of one run."""

    id: str = Field(description="The schedule's id.")
    status: RunStatus = RunStatus.PLANNED
    status_detail: str = ""
    queue: list[QueuedObservation] = Field(default_factory=list)
    closed_at: datetime | None = None
