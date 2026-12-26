"""Purpose: What the equipment in use normally manages, as plain limits.

Description: ``observatory.performance.get_limits`` returns `EquipmentLimits`.
Each limit is worked out when it is read, from the equipment and from how it
did on past nights, so a change of equipment changes every limit. `notes` says
where each limit comes from, or what is missing for it.
"""

from pydantic import BaseModel, Field

from wayfindinglib.models.equipment_and_site.performance_envelope import TrackingRiskMap

__all__ = ["EquipmentLimits"]


class EquipmentLimits(BaseModel):
    """What the default equipment normally manages."""

    guiding_rms_arcsec: float | None = Field(
        default=None,
        description=(
            "The largest good guiding error for each axis: together the two axes make one pixel of the "
            "main camera."
        ),
    )
    trailing_arcsec: float | None = Field(
        default=None,
        description="How far a star may move during one exposure before it looks wider than it should.",
    )
    guide_excursion_arcsec: float | None = Field(
        default=None, description="A guide error above this is a jump, such as a wrong star."
    )
    guiding_lost_fraction: float | None = Field(
        default=None, description="Losing a larger share of the guide frames than this is unusual."
    )
    refocus_interval_c: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "By filter name: focus again after the focuser temperature changed this many degrees C. Empty "
            "when nothing can be worked out."
        ),
    )
    tracking_risk: TrackingRiskMap | None = Field(
        default=None, description="How risky each part of the sky is for tracking."
    )
    notes: list[str] = Field(default_factory=list, description="What each limit rests on.")
