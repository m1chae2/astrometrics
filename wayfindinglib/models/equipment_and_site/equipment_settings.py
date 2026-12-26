"""Purpose: The settings that say how one set of equipment is operated.

Description: `EquipmentSettings` holds what telescope control needs to know
about a setup and image processing does not: where the telescope may point,
when the mount flips, how fast the camera may cool, how each device is
reached, and which parts of the sky are blocked. The optics and the sensor
are in the science library's `ObservatoryConfiguration`.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from wayfindinglib.models.planning.visibility import HorizonZone

__all__ = ["EquipmentSettings"]


class EquipmentSettings(BaseModel):
    """How one set of equipment is operated.

    ``flip_hour_angle_deg`` is the value in force: the one set in Ekos, as it
    was last read, or the stored one until Ekos was read once. It can only be
    changed in Ekos.
    """

    model_config = ConfigDict(frozen=True)

    configuration_id: str = Field(
        description="The observatory configuration the settings belong to. Empty when none is stored for it."
    )
    altitude_limits_enabled: bool = Field(description="Whether the altitude limits apply.")
    min_altitude_deg: float = Field(ge=-90.0, le=90.0, description="Lowest altitude to point at.")
    max_altitude_deg: float = Field(ge=-90.0, le=90.0, description="Highest altitude to point at.")
    hour_angle_limits_enabled: bool = Field(description="Whether the hour angle limit applies.")
    max_hour_angle_hours: float = Field(gt=0.0, le=12.0, description="Largest hour angle to point at.")
    flip_hour_angle_deg: float = Field(
        ge=0.0,
        description="Hour angle past the meridian at which the mount flips. It is set in Ekos.",
    )
    min_cooling_temperature_c: float = Field(description="Coldest temperature the camera may be set to.")
    max_cooling_rate_c_per_min: float = Field(gt=0.0, description="Fastest safe cooling or warming.")
    mount_protocol: str = Field(description="How the mount is reached, such as ``indi``.")
    focuser_protocol: str = Field(description="How the focuser is reached.")
    filter_wheel_protocol: str = Field(description="How the filter wheel is reached.")
    guiding_protocol: str = Field(description="Which guider guides: ``phd2``, ``internal`` or ``simulator``.")
    camera_protocol: str = Field(description="How the main camera is reached.")
    horizon_zones: list[HorizonZone] = Field(description="Blocked parts of the sky, such as a tree line.")

    @model_validator(mode="after")
    def _check_altitude_order(self) -> EquipmentSettings:
        """Check that the altitude limits leave some sky to point at.

        Returns
        -------
        settings : `EquipmentSettings`
            The settings, unchanged.

        Raises
        ------
        ValueError
            If the lowest altitude is above the highest.
        """
        if self.min_altitude_deg > self.max_altitude_deg:
            raise ValueError(
                f"min_altitude_deg ({self.min_altitude_deg}) exceeds "
                f"max_altitude_deg ({self.max_altitude_deg})"
            )
        return self
