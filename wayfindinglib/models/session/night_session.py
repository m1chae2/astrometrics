"""Purpose: The record of the night that the telescope runs by itself.

Description: The program on the telescope's computer can take a whole night
alone. `NightSessionState` says what it does now. It is worked out from that
program on every read, so it is right after a restart of this app.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["NightSessionExposure", "NightSessionState"]


EKOS_TIMED_FIRST_S = 600.0
"""When the telescope is free, Ekos takes a job with a time before one without
if that time is at most this far off (``MIN_RUN_SECS`` of its greedy
scheduler), and starts it then. The plan files and the forecast of the night
both follow this."""


class NightSessionExposure(BaseModel):
    """The row of exposures being taken now."""

    model_config = ConfigDict(frozen=True)

    filter: str = Field(description="The filter's name.")
    exposure_s: float = Field(description="The exposure of one frame, in seconds.")
    frames_taken: int = Field(description="Frames of this row taken since the plan was sent.")
    frames_planned: int = Field(description="Frames the plan sent to the telescope asks of this row.")


class NightSessionState(BaseModel):
    """What the night that the telescope runs by itself does now."""

    model_config = ConfigDict(frozen=True)

    state: Literal["idle", "running", "pausing", "paused", "stopping", "done", "offline"] = Field(
        description="``offline``: the telescope computer cannot be reached."
    )
    target_id: str | None = Field(default=None, description="The library target being taken.")
    target_name: str | None = Field(default=None, description="Its name.")
    step: (
        Literal["moving", "aligning", "focusing", "guiding", "imaging", "dithering", "waiting", "parking"]
        | None
    ) = Field(default=None, description="What the telescope does for the target.")
    exposure: NightSessionExposure | None = Field(
        default=None, description="The exposures being taken, while the telescope takes pictures."
    )
    remaining_s: float | None = Field(
        default=None, description="Time left for the pictures of this target, in seconds, while imaging."
    )
    next_target_name: str | None = Field(default=None, description="The target after this one.")
    message: str | None = Field(default=None, description="One sentence for you, when there is one.")
    since: str = Field(description="When this app first saw the present ``state``, as ISO 8601 UTC.")
