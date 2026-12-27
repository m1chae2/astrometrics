"""Purpose: The planning sky engine.

Description: `SkyEngine` holds what the planning sums need about the sky:
the observatory site (as an astropy `EarthLocation`), the meridian-flip
delay, the science library handle, the catalog drivers and the
constellation line data. `Planner` builds one, the first time
it is needed, and passes it to the functions in this package
(`coordinate_operations`, `resolution_operations`, `catalog_operations`,
`visibility_operations`, `visibility_report`
and `sky_sources`). Its few methods hand their work to those functions.
"""

import logging
from datetime import datetime
from typing import Any

import astropy.units as u
from astropy.coordinates import EarthLocation
from astropy.time import Time

from astrometricslib import StellarObject, Target
from wayfindinglib.data_access.equipment_catalog_reader import (
    get_meridian_flip_delay_min,
)
from wayfindinglib.data_access.site_profile_reader import require_observer_location
from wayfindinglib.data_access.telescope_options import FlipOption, read_flip_option
from wayfindinglib.drivers.butler import wayfinding_library_path
from wayfindinglib.models.planning.sky_source import SkySource
from wayfindinglib.observation.planning.catalog_operations import build_catalog_driver_registry

logger = logging.getLogger(__name__)


class SkyEngine:
    """The site, catalogs and library handle the planning sums share.

    Parameters
    ----------
    config : `AppConfiguration`, optional
        Application configuration. The site and the meridian-flip delay
        are read from it. Without one, the Denver fallback site and the
        default delay are used.
    latitude, longitude : `float`, optional
        Site latitude and longitude in degrees, used instead of the
        configured ones.
    elevation : `float`, optional
        Site elevation in metres, used instead of the configured one.
    astrometrics : `astrometricslib.Astrometrics`, optional
        The science library handle. If `None`, one is built from
        `config`.
    """

    def __init__(
        self,
        config: Any | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        elevation: float | None = None,
        astrometrics: Any | None = None,
    ) -> None:
        self._config = config
        has_config = config is not None and hasattr(config, "app_config")
        self._given_site = (latitude, longitude, elevation)
        self._own_flip_delay_min = get_meridian_flip_delay_min(config if has_config else None)

        from astrometricslib import Astrometrics
        from wayfindinglib.drivers.catalog import LocalDeepStarStore

        self._astrometrics = astrometrics or Astrometrics(self._config)
        self._catalog_driver_registry = build_catalog_driver_registry(
            star_source=LocalDeepStarStore(self._config)
        )
        # Bundled constellation stick-figure line data -- not a CatalogDriver
        # since it's static cultural/artistic topology, not a live query.

    @property
    def _flip_option(self) -> FlipOption | None:
        """What the telescope was last seen to do at the meridian, if known."""
        if not hasattr(self._config, "app_config"):
            return None
        return read_flip_option(wayfinding_library_path(self._config))

    @property
    def meridian_flip_delay_min(self) -> float:
        """Minutes past the meridian at which the mount changes sides.

        The telescope's own option, read from it, or else the app's setting.
        """
        option = self._flip_option
        return self._own_flip_delay_min if option is None else option.delay_min

    @property
    def mount_flips(self) -> bool:
        """Whether the mount changes sides at the meridian at all."""
        option = self._flip_option
        return option is None or option.is_on

    @property
    def latitude(self) -> float:
        """Latitude of the site, in degrees; needs a site."""
        return self._site_value(0, "latitude")

    @property
    def longitude(self) -> float:
        """Longitude of the site, degrees east; needs a site."""
        return self._site_value(1, "longitude")

    @property
    def elevation(self) -> float:
        """Elevation of the site, in metres; needs a site."""
        return self._site_value(2, "elevation")

    @property
    def location(self) -> EarthLocation:
        """The site as Astropy takes it; needs a site."""
        return EarthLocation(
            lat=self.latitude * u.deg, lon=self.longitude * u.deg, height=self.elevation * u.m
        )

    def _site_value(self, index: int, key: str) -> float:
        """Read one value of the site, as given or as configured now.

        Returns
        -------
        value : `float`
            The value.
        """
        given = self._given_site[index]
        if given is not None:
            return given
        return require_observer_location(self._config)[key]

    def get_local_sidereal_time(self, time_input: datetime | Time) -> float:
        """Delegate get_local_sidereal_time to coordinate_operations.

        Returns
        -------
        lst_hours : `float`
            The local sidereal time, in hours.
        """
        from wayfindinglib.observation.planning import coordinate_operations

        return coordinate_operations.get_local_sidereal_time(self, time_input)

    def resolve_target_coordinates(self, target_name: str) -> Target | StellarObject | SkySource:
        """Delegate resolve_target_coordinates to resolution_operations.

        Returns
        -------
        target : `Target`, `StellarObject` or `SkySource`
            The resolved target, library star, or SIMBAD star.
        """
        from wayfindinglib.observation.planning import resolution_operations

        return resolution_operations.resolve_target_coordinates(self, target_name)

    def get_sources(
        self,
        ra_deg: float,
        dec_deg: float,
        radius_deg: float,
        include_catalog: bool = False,
        include_stars: bool = True,
    ) -> list[Target | StellarObject | SkySource]:
        """Delegate get_sources to resolution_operations.

        Returns
        -------
        sources : `list` [`Target`, `StellarObject` or `SkySource`]
            The matching targets and stars. SIMBAD stars are `SkySource`.
        """
        from wayfindinglib.observation.planning import resolution_operations

        return resolution_operations.get_sources(
            self, ra_deg, dec_deg, radius_deg, include_catalog, include_stars
        )

    def get_library_star_summaries(
        self,
        ra_deg: float,
        dec_deg: float,
        radius_deg: float,
        magnitude_range: tuple[float, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Delegate get_library_star_summaries to resolution_operations.

        Returns
        -------
        summaries : `list` [`dict`]
            Quick summaries of the user's own stars inside the region.
        """
        from wayfindinglib.observation.planning import resolution_operations

        return resolution_operations.get_library_star_summaries(
            self, ra_deg, dec_deg, radius_deg, magnitude_range
        )

    def list_catalog_driver_metadata(self) -> list[dict[str, Any]]:
        """Delegate list_catalog_driver_metadata to catalog_operations.

        Returns
        -------
        driver_metadata : `list` [`dict`]
            Metadata describing each registered catalog driver.
        """
        from wayfindinglib.observation.planning import catalog_operations

        return catalog_operations.list_catalog_driver_metadata(self)
