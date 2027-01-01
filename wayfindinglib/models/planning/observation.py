"""Purpose: The record of one observation: what to photograph, what came in.

Description: An `Observation` is one target, planned and captured. Its `plan`
says which exposures to take; `captured` says what was taken; `suggestion`
says why the library asked for it; `remaining` says what is left and how long
it takes. A night's group of observations is an
`ObservationSchedule` (`observation_schedule.py`). A target may have several
observations in one night, each with its own plan and its own share of the
frames.

`status`, `reason`, `captured`, `remaining`, `missing_calibration` and
`frames` are worked out when an
observation is read, from the frames in the library. They are not stored. What
is stored is `StoredObservation` (`stored_plan.py`).

`ExposureRequest`, `DitherConfig`, `Framing` and `ObservationTiming` are the
parts a script builds to make a plan.
"""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from astrometricslib import FilterType, FrameRecord
from wayfindinglib.models.planning.framing import Framing
from wayfindinglib.models.session.equipment_performance import ObservationPerformance

__all__ = [
    "CapturedFrames",
    "DitherConfig",
    "ExposureRequest",
    "FrameType",
    "Observation",
    "ObservationPlan",
    "ObservationTiming",
    "RemainingExposure",
    "RemainingTime",
    "Suggestion",
]


class FrameType(StrEnum):
    """The role of a requested exposure within an observation."""

    LIGHT = "LIGHT"
    DARK = "DARK"
    FLAT = "FLAT"
    BIAS = "BIAS"


class ObservationTiming(StrEnum):
    """When an observation is to run."""

    SOONEST = "SOONEST"
    """After the target before it, or once it can be seen. No picture is taken
    before full darkness."""
    START_AT = "START_AT"
    """The first picture not before a time; the move comes earlier."""
    FINISH_BY = "FINISH_BY"
    """Started early enough to be done by a time. An estimate: nothing is cut
    off at that time."""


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
    exposure_s: float | None = Field(
        ...,
        gt=0.0,
        alias="exposureS",
        description="The exposure of one frame, in seconds. `None` only for a flat, whose exposure is then "
        "found automatically, and for a bias, which is taken with the camera's shortest.",
    )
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

    @model_validator(mode="after")
    def _needs_an_exposure(self) -> ExposureRequest:
        """Refuse a picture of the sky or a dark frame with no exposure.

        Returns
        -------
        request : `ExposureRequest`
            The row.

        Raises
        ------
        ValueError
            If a light or dark row has no exposure.
        """
        if self.exposure_s is None and self.frame_type in (FrameType.LIGHT, FrameType.DARK):
            raise ValueError(
                f"A {self.frame_type.value} row needs exposure_s. Only FLAT and BIAS rows may leave it None."
            )
        return self


class ObservationPlan(BaseModel):
    """What an observation asks for."""

    exposures: list[ExposureRequest] = Field(default_factory=list, description="The rows, in order.")
    dither: DitherConfig | None = Field(default=None, description="`None` for no dithering.")
    minimum_altitude_deg: float | None = Field(
        default=None, ge=-90.0, le=90.0, description="The lowest altitude to photograph the target at."
    )
    timing: ObservationTiming = Field(default=ObservationTiming.SOONEST, description="When it is to run.")
    timing_at: datetime | None = Field(
        default=None, description="The time `timing` is about. `None` with ``SOONEST``."
    )
    framing: Framing | None = Field(
        default=None, description="Where the camera points, with any mosaic panels."
    )

    @model_validator(mode="before")
    @classmethod
    def _read_old_start(cls, data: object) -> object:
        """Read a stored plan that has a fixed start under its old name.

        Returns
        -------
        data : `object`
            The values, with ``start_at`` as ``timing`` and ``timing_at``.
        """
        if not isinstance(data, dict) or "start_at" not in data:
            return data
        values = dict(data)
        start = values.pop("start_at")
        if start is not None and "timing" not in values:
            values["timing"], values["timing_at"] = ObservationTiming.START_AT, start
        return values

    @computed_field(description="The total planned exposure, in seconds.")
    @property
    def exposure_s(self) -> float:
        """The total planned exposure, in seconds, without the waits."""
        return sum(row.exposure_s * row.count for row in self.exposures if row.exposure_s is not None)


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


class RemainingExposure(BaseModel):
    """What is left of one row of a plan."""

    filter: FilterType = Field(description="The row's filter.")
    exposure_s: float = Field(description="The exposure of one frame, in seconds.")
    frames_taken: int = Field(
        description="Frames taken and not set aside, whether or not they are in the library yet."
    )
    frames_planned: int = Field(description="Frames the row asks for.")
    time_s: float = Field(description="The time the row still needs by the clock, in seconds. 0 when done.")


class RemainingTime(BaseModel):
    """What is left of an observation, and how long it takes by the clock.

    The times hold the exposures, the waits between them, the downloads and
    the dithers. They do not hold autofocus, or the slews and alignment
    between targets.
    """

    time_s: float = Field(
        description="The time still needed, in seconds: the sum of the rows. It leaves out autofocus, "
        "and the moves and alignment between targets."
    )
    exposures: list[RemainingExposure] = Field(
        description="One entry for each row of the plan, in plan order, finished rows included."
    )


class Suggestion(BaseModel):
    """Why the library suggests an observation."""

    reason: str = Field(description="One sentence for the user.")
    confidence: str = Field(description="``partly_measured``, or ``estimate`` for a best case.")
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


class ExpectedTimes(BaseModel):
    """When an observation is expected to run, and what may go wrong."""

    start_at: datetime | None = Field(
        default=None, description="When its pictures are expected to start. `None` when it is not to run."
    )
    end_at: datetime | None = None
    problem_kind: str | None = Field(
        default=None,
        description=(
            """``"before_dark"``, ``"after_dawn"``, ``"overlaps"``, ``"not_up"``, ``"sets"`` or ``"late"`` """
            "when the plan cannot be kept."
        ),
    )
    problem_at: datetime | None = None
    problem_target: str | None = Field(
        default=None, description='The one it interrupts, or that interrupts it, for ``"overlaps"``.'
    )
    wait_kind: str | None = Field(
        default=None,
        description='``"start_time"``, ``"altitude"`` or ``"darkness"`` when the telescope waits for it.',
    )
    wait_until: datetime | None = None
    meridian_flip_at: datetime | None = Field(
        default=None, description="When the mount changes sides while its pictures are taken."
    )
    moon_distance_deg: float | None = Field(
        default=None, description="Degrees between the Moon and the target in the middle of its time."
    )
    is_moon_close: bool = Field(default=False, description="Whether moonlight is likely to spoil it.")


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
    remaining: RemainingTime | None = Field(
        default=None,
        description="What is left to take and how long it takes. `None` when nothing is left, "
        "or the plan has no exposures.",
    )
    missing_calibration: list[ExposureRequest] = Field(
        default_factory=list,
        description="The dark and flat rows that the library does not hold for the light rows and the plan "
        "does not ask for, ready to be added to the plan. Empty when nothing is missing, or when it cannot "
        "be told.",
    )
    performance: ObservationPerformance | None = Field(
        default=None,
        description="How the equipment did. `None` until frames were taken, and while they are taken.",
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
    light_frames: int = Field(default=0, description="Pictures of the sky planned.")
    light_frames_taken: int = Field(default=0, description="Those taken.")
    light_left_s: float = Field(
        default=0.0,
        description="Time the ones left take, in seconds. 0 for one skipped or left out.",
    )
    expected: ExpectedTimes | None = Field(
        default=None,
        description="Its expected times. Only in a schedule read with `get`, or given back by `create`, "
        "`update`, `arrange` or `start`.",
    )
    frames: list[FrameRecord] = Field(default_factory=list, exclude=True, repr=False)
