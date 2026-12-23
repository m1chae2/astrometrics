"""Purpose: The sky data the Planetarium reads that is not a source list.

Description: `ObservationPlanning.query_catalogs` returns a list of
`CatalogDriverInfo`, one for each online catalog driver. The Planetarium
shows them in its catalog settings. The fields keep the names the app already
reads.
"""

from pydantic import BaseModel, Field


class CatalogDriverInfo(BaseModel):
    """What the app needs to know about one online catalog driver."""

    driver_name: str = Field(
        ..., description="The name the driver is registered under, such as 'deep_stars'."
    )
    display_name: str = Field(..., description="The name to show a person.")
    maximum_query_radius_deg: float = Field(
        ...,
        description="The widest search circle the driver answers, in degrees.",
    )
