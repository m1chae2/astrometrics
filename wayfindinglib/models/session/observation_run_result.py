"""Purpose: The record that says what a run of observations did.

Description: `observatory.run` returns an `ObservationRunResult`. It has the
same shape as the result of a processing pipeline, with a night's package and
its observations where a pipeline has a stack.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from astrometricslib import JobSummary
from wayfindinglib.models.planning.observation import Observation
from wayfindinglib.models.planning.observation_package import ObservationPackage

__all__ = ["ObservationRunResult"]


class ObservationRunResult(BaseModel):
    """What one run of observations did."""

    model_config = ConfigDict(frozen=True)

    job: JobSummary = Field(description="The job that did the run.")
    outcome: Literal["ran", "skipped", "stopped"] = Field(
        description="``ran``: every observation had its turn, or the telescope accepted the night "
        "and ``reason`` says so. ``skipped``: no exposure was missing. "
        "``stopped``: the run ended early, by a pause, a stop or unsafe weather."
    )
    package: ObservationPackage | None = Field(
        default=None, description="The night's package after the run, or `None` without one."
    )
    observations: list[Observation] = Field(
        default_factory=list, description="The observations the run worked on, in order."
    )
    reason: str = Field(
        default="",
        description="Why it was skipped or stopped, or that the telescope runs the night by itself. "
        "Empty when this app took every observation.",
    )
    notes: list[str] = Field(
        default_factory=list, description="One sentence for each observation that is not complete."
    )
