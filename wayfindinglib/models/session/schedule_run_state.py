"""Purpose: The queue of a start: what is left to take tonight.

Description: `ScheduleRun` (`observation.execution.schedule_run`) builds a
`ScheduleRunState` from the stored schedule: one entry for each observation
that still has exposures to take, in the order to send them, and the night's
own darks still to take. The plan sent to Ekos is made from it. It is never
stored.
"""

from datetime import datetime

from pydantic import BaseModel, Field

from wayfindinglib.models.planning.observation import DitherConfig, ExposureRequest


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


class ScheduleRunState(BaseModel):
    """The queue of one start."""

    id: str = Field(description="The schedule's id.")
    queue: list[QueuedObservation] = Field(default_factory=list)
    darks: list[ExposureRequest] = Field(
        default_factory=list,
        description="The night's own calibration rows still to take, with the count left.",
    )
