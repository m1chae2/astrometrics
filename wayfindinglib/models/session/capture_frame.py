"""Purpose: One recorded light frame, reduced to what capture analysis uses.

Description: The science library keeps a full record for every frame. The
capture analysis needs only a few numbers from each: when it was taken, how
long the exposure was, how warm the sensor was, and how sharp the stars are.
`CaptureFrame` holds those and nothing else, so the analysis works on plain
data and never touches the frame library itself.
"""

from pydantic import BaseModel, ConfigDict, Field


class CaptureFrame(BaseModel):
    """One light frame taken with the equipment in use.

    Attributes
    ----------
    path : `str`
        Where the frame is stored.
    target_id : `str`
        The target the frame belongs to.
    timestamp : `float`
        When the exposure began, in seconds since the Unix epoch.
    exposure_s : `float`
        Exposure length, in seconds.
    is_spectral : `bool`
        Whether the frame was taken through a spectroscopy filter (a
        dispersing grating). A dispersed star has no meaningful width.
    sensor_temperature_c : `float` or `None`
        Sensor temperature at capture, in degrees Celsius.
    star_width_arcsec : `float` or `None`
        Star width (FWHM), in arcseconds. `None` when it was not measured.
    star_definition_version : `int` or `None`
        How the star width was measured (see `star_definitions`). Widths of
        two versions are not comparable. `None` when there is no width.
    """

    model_config = ConfigDict(populate_by_name=True)

    path: str
    target_id: str = Field(alias="targetId")
    timestamp: float
    exposure_s: float = Field(alias="exposureS")
    is_spectral: bool = Field(alias="isSpectral")
    sensor_temperature_c: float | None = Field(default=None, alias="sensorTemperatureC")
    star_width_arcsec: float | None = Field(default=None, alias="starWidthArcsec")
    star_definition_version: int | None = Field(default=None, alias="starDefinitionVersion")
