"""Purpose: One object to draw on the sky map: a star or a target.

Description: This is also the record the online catalog drivers and the
SIMBAD name lookup return for a catalog star. The library's own
`StellarObject` holds only stars detected in our images, so a catalog star
is never one of those.

`ObservationPlanning.query_sources` returns a
`SourceQueryResult`, which holds a list of `SkySource`. Each one holds the
position in degrees, a name, the brightness when known, and what data the
library holds for it. The field names turn into the camelCase keys the app's
Planetarium reads. `has_catalog_magnitude` tells the map whether the
brightness is a real catalog magnitude it can draw by.
"""

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from wayfindinglib.models.planning.deep_catalog import DeepCatalogStatus

BRIGHTEST_CATALOG_MAGNITUDE = -2.0
"""The brightest value that counts as a catalog magnitude.

A copy of the science library's limit of the same name. A value below it is an
instrument reading from photometry, not a catalog magnitude. A test checks
that the two rules still agree.
"""


def has_catalog_magnitude(magnitude: object) -> bool:
    """Tell whether a star's magnitude is a real catalog magnitude.

    This copies the science library's rule, so that a catalog source
    follows the same rule.

    Parameters
    ----------
    magnitude : `object`
        The raw magnitude. It may be a number, `None`, or an empty string.

    Returns
    -------
    has_magnitude : `bool`
        `True` for a finite number at or above `BRIGHTEST_CATALOG_MAGNITUDE`
        that is not exactly zero. Zero is what is saved for a star whose
        catalog gave no magnitude, so it means "unknown", not "very bright".
    """
    return bool(
        isinstance(magnitude, int | float)
        and not isinstance(magnitude, bool)
        and math.isfinite(magnitude)
        and magnitude >= BRIGHTEST_CATALOG_MAGNITUDE
        and magnitude != 0
    )


class SkySource(BaseModel):
    """A star or target placed on the sky, ready for the Planetarium."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="The star's or target's id.")
    ra: float = Field(..., description="Right ascension, in degrees.")
    dec: float = Field(..., description="Declination, in degrees.")
    name: str = Field(..., description="The name to show. The id when there is no other name.")
    common_name: str = Field(..., alias="commonName", description="The common name, or the id.")
    spectral_type: str | None = Field(
        default=None, alias="spectralType", description="A star's catalog spectral type. None for a target."
    )
    object_type: str | None = Field(
        default=None,
        alias="objectType",
        description="The catalog's object type, such as SIMBAD's 'Star' or 'Galaxy'. None when the catalog "
        "gave none, and for the library's own stars and targets.",
    )
    magnitude: float | None = Field(default=None, description="A star's magnitude. None when unknown.")
    has_spectra: bool = Field(
        default=False, alias="hasSpectra", description="True when the library holds a spectrum for it."
    )
    has_photometry: bool = Field(
        default=False,
        alias="hasPhotometry",
        description="A star: true when it has a light curve. A target: true when it has a stacked or "
        "processed image.",
    )
    type: Literal["star", "target"] = Field(..., description="Whether this is a star or a target.")
    is_global: bool = Field(
        default=False,
        alias="global",
        description="True when it came from an online catalog, not from the user's own library.",
    )
    catalog_source: str | None = Field(
        default=None,
        alias="catalogSource",
        description="The online catalog driver that found it, such as 'deep_stars'. None for the library.",
    )
    stacked_image: str | None = Field(
        default=None,
        alias="stackedImage",
        description="A target's stacked image, or its longest light frame when it has no stack.",
    )
    major_axis_arcmin: float | None = Field(
        default=None,
        alias="majorAxisArcmin",
        description="A target's catalog size: SIMBAD's major axis of the object, in arcminutes. None for a "
        "star, a planet, or an object the catalog gives no size for.",
    )

    @computed_field(alias="hasCatalogMagnitude")
    @property
    def has_catalog_magnitude(self) -> bool:
        """Check if the magnitude is a real catalog magnitude.

        `False` for a missing magnitude, an instrument reading from
        photometry, or the 0 saved when a catalog gave none (see
        the module function `has_catalog_magnitude`).
        """
        return has_catalog_magnitude(self.magnitude)


class SourceQueryResult(BaseModel):
    """What `ObservationPlanning.query_sources` found near a point."""

    sources: list[SkySource] = Field(
        ..., description="Targets first, then stars. Stars are brightest first when the answer is limited."
    )
    total_stars: int = Field(..., description="How many stars were found, before any cut at the limit.")
    stars_truncated: bool = Field(..., description="True when the limit cut the star list short.")
    failed_catalogs: list[str] = Field(
        default_factory=list,
        description="Names of the catalog drivers whose query failed. Empty when every driver answered.",
    )
    deep_catalog: DeepCatalogStatus = Field(
        ..., description="How much of the downloaded deep-star catalog is on this computer."
    )
