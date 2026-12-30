"""Purpose: The reply of `observatory.guiding.measure_brightness`.

Description: A few numbers that describe one picture of the guide camera. The
picture itself is not kept and is not part of the reply.
"""

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["GuideFrameBrightness"]


class GuideFrameBrightness(BaseModel):
    """How bright one guide camera picture is, in numbers only."""

    model_config = ConfigDict(frozen=True)

    block_levels: list[list[float]] = Field(
        description="The median pixel value of each block: 6 rows of 8 blocks, in camera counts."
    )
    full_scale: float = Field(description="The largest value a pixel can hold.")
    saturated_fraction: float = Field(description="The part of the pixels at or near full scale, 0 to 1.")
    noise: float = Field(description="The random noise of one pixel, in camera counts.")
    exposure_s: float = Field(description="The exposure length, in seconds.")
    gain: float | None = Field(
        default=None, description="The camera gain it was taken with, or `None` if the camera reports none."
    )
