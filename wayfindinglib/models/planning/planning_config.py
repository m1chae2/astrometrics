"""Purpose: Observation Planning Configuration Domain Model.

Description: Design-estimate parameters governing night-window
resolution and mosaic generation. None has
been validated against a full observing night
(values in `Wayfinding_Library_Implementation.md` Table 4) -- each is a design
estimate rather than a tuned value, with the exception of the twilight
threshold, which is a standard astronomical definition.
"""

from pydantic import BaseModel, ConfigDict, Field

ASTRONOMICAL_NIGHT_SUN_ALTITUDE_DEG = -18.0
"""The Sun's altitude below which the sky is fully dark."""


class PlanningConfig(BaseModel):
    """Configuration parameters for the Observation Planning subsystem."""

    model_config = ConfigDict(populate_by_name=True)

    night_window_time_step_min: float = Field(default=5.0, gt=0.0)
    twilight_sun_altitude_deg: float = Field(
        default=ASTRONOMICAL_NIGHT_SUN_ALTITUDE_DEG,
        description="Astronomical twilight threshold; a standard astronomical definition.",
    )
    dither_every_n_frames_default: int = Field(default=3, gt=0)
    dither_pixels_default: float = Field(default=3.0, gt=0.0)
    mosaic_panel_overlap_pct: float = Field(default=10.0, ge=0.0, lt=100.0)
