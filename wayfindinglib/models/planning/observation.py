"""Purpose: The record of one observation: what to photograph, what came in.

Description: An `Observation` is one target, planned and captured. Its `plan`
says which exposures to take; `captured` says what was taken; `suggestion`
says why the library asked for it. A night's group of observations is an
`ObservationPackage` (`observation_package.py`). A target may have several
observations in one night, each with its own plan and its own share of the
frames.

`status`, `reason`, `captured` and `frames` are worked out when an observation
is read, from the frames in the library. They are not stored. What is stored
is `StoredObservation` (`stored_plan.py`).

`ExposureRequest`, `DitherConfig` and `Framing` are the parts a script builds
to make a plan.
"""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, computed_field

from astrometricslib import FilterType, FrameRecord
from wayfindinglib.models.planning.framing import Framing

__all__ = [
    "CapturedFrames",
    "DitherConfig",
    "ExposureRequest",
    "FrameType",
    "Observation",
    "ObservationPerformance",
    "ObservationPlan",
    "Suggestion",
]


class FrameType(StrEnum):
    """The role of a requested exposure within an observation."""

    LIGHT = "LIGHT"
    DARK = "DARK"
    FLAT = "FLAT"
    BIAS = "BIAS"


class DitherConfig(BaseModel):
    """How often and how far to shift the pointing between exposures."""

    model_config = ConfigDict(populate_by_name=True)

    enabled: bool = Field(default=False, alias="enabled")
    every_n_frames: int = Field(default=3, gt=0, alias="everyNFrames")
    pixels: float = Field(default=3.0, gt=0.0, alias="pixels")


class ExposureRequest(BaseModel):
    """One row of a plan: a number of equal exposures."""

    model_config = ConfigDict(populate_by_name=True)

    frame_type: FrameType = Field(alias="frameType")
    filter: FilterType = Field(default=FilterType.NONE, alias="filter")
    exposure_s: float = Field(..., gt=0.0, alias="exposureS")
    count: int = Field(..., gt=0, alias="count")
    delay_s: float = Field(default=0.0, ge=0.0, alias="delayS")
    gain: int | None = Field(
        default=None,
        ge=0,
        alias="gain",
        description="The camera's gain setting (a unitless index, not electrons per ADU). None: not set.",
    )
    offset: int | None = Field(
        default=None,
        ge=0,
        alias="offset",
        description="The constant the camera adds to every pixel. None: not set.",
    )
    binning: int | None = Field(
        default=None,
        ge=1,
        alias="binning",
        description="The binning factor (1 means no binning). None: not set.",
    )
    source_key: str = Field(
        default="",
        alias="sourceKey",
        description="For a row the library suggested: what it came from (rule, target, capture setting).",
    )
    reason: str = Field(
        default="", alias="reason", description="For a row the library suggested: why, in plain words."
    )
    evidence_fingerprint: str = Field(
        default="",
        alias="evidenceFingerprint",
        description="For a suggested row: a short code for its evidence. A dismissal lasts until it changes.",
    )


class ObservationPlan(BaseModel):
    """What an observation asks for."""

    exposures: list[ExposureRequest] = Field(default_factory=list, description="The rows, in order.")
    dither: DitherConfig | None = Field(default=None, description="`None` for no dithering.")
    minimum_altitude_deg: float | None = Field(
        default=None, ge=-90.0, le=90.0, description="The lowest altitude to photograph the target at."
    )
    start_at: datetime | None = Field(
        default=None, description="A fixed start, or `None` for as soon as possible."
    )
    framing: Framing | None = Field(
        default=None, description="Where the camera points, with any mosaic panels."
    )

    @computed_field(description="The total planned exposure, in seconds.")
    @property
    def exposure_s(self) -> float:
        """The total planned exposure, in seconds, without the waits."""
        return sum(row.exposure_s * row.count for row in self.exposures)


class CapturedFrames(BaseModel):
    """What was taken for an observation, counted from its own frames."""

    frame_count: int = Field(description="Every frame taken.")
    frames_excluded: int = Field(description="How many of them were set aside later.")
    exposure_s: float = Field(description="The total exposure of the frames kept, in seconds.")
    planned_fraction: float | None = Field(
        description="How much of the plan is there, from 0 to 1. `None` when nothing was planned."
    )
    started_at: datetime = Field(description="When the first frame began.")
    ended_at: datetime = Field(description="When the last frame ended.")


class Suggestion(BaseModel):
    """Why the library suggests an observation."""

    reason: str = Field(description="One sentence for the user.")
    confidence: str = Field(description="``measured``, ``partly_measured`` or ``estimate``.")
    exposure_s: float | None = Field(default=None, description="How much time to add, in seconds.")
    limiting_magnitude_now: float | None = Field(
        default=None, description="The faintest star the stack shows now."
    )
    limiting_magnitude_after: float | None = Field(
        default=None, description="The faintest star it would show with the time added."
    )
    noise_reduction_per_hour: float | None = Field(
        default=None, description="How much an hour lowers the noise, from 0 to 1."
    )
    use: str = Field(default="", description="``imaging``, ``photometry`` or ``spectroscopy``.")


class ObservationPerformance(BaseModel):
    """How the equipment did during an observation's own exposures."""

    guiding_rms_arcsec: float | None = Field(default=None, description="Guiding error for each axis.")
    guiding_lost_fraction: float | None = Field(
        default=None, description="Share of the time the guide star was lost, from 0 to 1."
    )
    pointing_error_arcsec: float | None = Field(
        default=None, description="How far off the target the first slew ended."
    )
    tracking_drift_arcsec_per_min: float | None = None
    focus_change_c: float | None = Field(
        default=None, description="Change of the focuser temperature since the last focus."
    )
    time_lost_s: float | None = Field(
        default=None, description="Time between its exposures not spent on another observation."
    )
    notes: list[str] = Field(default_factory=list)


class Observation(BaseModel):
    """One target, planned and captured.

    `target_id` and `configuration_id` name records of the science library.
    ``frames`` holds the observation's share of the target's frames that
    night. It is left out when the record is turned into plain data, because
    the target already lists every frame.
    """

    id: str
    target_id: str
    configuration_id: str | None = Field(default=None, description="The equipment it is planned for.")
    package_id: str | None = Field(default=None, description="The package it is in, or `None`.")
    night: str | None = Field(
        default=None, description="The observing night, ``YYYY-MM-DD``. `None` until it has one."
    )
    status: str = Field(
        description="``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``."
    )
    reason: str = Field(default="", description="Why it has this status, in one sentence.")
    plan: ObservationPlan = Field(default_factory=ObservationPlan)
    captured: CapturedFrames | None = Field(
        default=None, description="What was taken. `None` with no frames."
    )
    performance: ObservationPerformance | None = Field(
        default=None, description="How the equipment did. `None` until it is measured."
    )
    suggestion: Suggestion | None = Field(
        default=None, description="Why the library suggested it. Kept after you accept it."
    )
    notes: str = Field(default="", description="Your own text.")
    job_id: str | None = Field(
        default=None, description="The job that ran it or suggested it. `None` for a night Ekos ran."
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revision: int = Field(
        default=0, ge=0, description="Counts the changes. A change made from an older copy is refused."
    )
    frames: list[FrameRecord] = Field(default_factory=list, exclude=True, repr=False)
