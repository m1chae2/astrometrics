"""Purpose: Serve the preview of a mosaic.

Description: The Planetarium shows where the panels of a mosaic would lie.
``Wayfinder.planner.sky.get_panels`` works out their centers. Nothing is
stored.
"""

from typing import Any

from astrometricslib import SkyPosition
from wayfindinglib import MosaicPanel


class MosaicService:
    """Preview mosaic grids."""

    def __init__(self, wayfinder: Any) -> None:
        """Keep the Wayfinder whose planner does the work.

        Parameters
        ----------
        wayfinder : `wayfindinglib.Wayfinder`
            The shared Wayfinder.
        """
        self.wayfinder = wayfinder

    def preview_mosaic(
        self, center_ra: float, center_dec: float, grid: dict[str, Any], rotation_deg: float = 0.0
    ) -> list[MosaicPanel]:
        """Work out the panel centers of a grid around a point.

        Parameters
        ----------
        center_ra : `float`
            Right ascension of the grid center, in degrees.
        center_dec : `float`
            Declination of the grid center, in degrees.
        grid : `dict`
            ``rows``, ``cols`` and ``overlap`` (percent); each defaults
            to 1, 1 and 0.
        rotation_deg : `float`, optional
            How far the camera is turned, in degrees east of north, as Ekos
            and KStars give it. The library defines the convention.

        Returns
        -------
        panels : `list` [`MosaicPanel`]
            One panel per grid cell.
        """
        center = SkyPosition(ra_deg=float(center_ra) % 360.0, dec_deg=float(center_dec))
        return self.wayfinder.planner.sky.get_panels(
            center,
            grid.get("rows", 1),
            grid.get("cols", 1),
            overlap_pct=float(grid.get("overlap", 0.0)),
            rotation_deg=float(rotation_deg),
        )
