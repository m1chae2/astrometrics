"""Data structures for the answers of the catalog lookups.

The target and star catalogs each have one general lookup, `query`, that
reads and never changes anything. These structures are what those lookups
return:

- `OverlayStar`: one star drawn over a target's image
  (`Visualization.get_star_overlay`).
- `TargetRecordVersions` from `TargetCatalog.get_record_versions`: an opaque
  text for each target's stored record, which changes when the record does.
"""

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "OverlayStar",
    "TargetRecordVersions",
]


class OverlayStar(BaseModel):
    """One star placed on a target's image, for drawing labels over it.

    The positions are pixels of the target's reference image (its stacked
    image). The field names turn into the camelCase keys the app reads.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    # Pixel column and row of the star's center, 1-based as in FITS and DS9
    # (the center of the first pixel is 1, 1).
    x: float
    y: float
    spectral_type: str = Field(default="", alias="spectralType")
    # True when the star was matched to an outside catalog, not only found
    # in the image.
    is_catalog_identified: bool = Field(default=False, alias="isCatalogIdentified")
    # Size of the reference image in pixels, or None when it is not known.
    reference_width: int | None = Field(default=None, alias="referenceWidth")
    reference_height: int | None = Field(default=None, alias="referenceHeight")
    # The star's measured radius in reference-image pixels, or None when it
    # was never measured.
    radius_px: float | None = Field(default=None, alias="radiusPx")


class TargetRecordVersions(BaseModel):
    """The answer of `TargetCatalog.get_record_versions`.

    Parameters
    ----------
    versions : `dict` [`str`, `str`]
        Each stored target's id and an opaque text that changes whenever
        the target's stored record (its frames and stacks) changes. Compare
        a text with an earlier one; read nothing else into it.
    """

    model_config = ConfigDict(frozen=True)

    versions: dict[str, str] = Field(default_factory=dict)
