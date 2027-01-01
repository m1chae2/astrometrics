"""Deep-star catalog driver: faint Gaia DR3 stars from copies kept on disk.

The Planetarium draws faint stars from a copy of the Gaia DR3 catalog that
was downloaded once with ``python -m
wayfindinglib.scripts.build_deep_star_catalog``. Looking stars up in it is
a local database read, so it takes milliseconds and never touches the
internet.

For a zoomed view, a circle of at most 2 degrees radius, the stars come from
the full Gaia catalog of ``astrometricslib`` instead, when that catalog is on
this computer and covers the whole circle
(``astrometricslib.drivers.find_local_gaia_stars``). It also covers the parts
of the sky that the deep-star download left out.

With neither catalog, this driver returns no stars.
"""

import logging
from typing import Any, Protocol

from astrometricslib.drivers import find_local_gaia_stars
from wayfindinglib.drivers.catalog.base_catalog_driver import CatalogDriver
from wayfindinglib.models.planning.sky_source import SkySource

logger = logging.getLogger(__name__)

# The most stars one lookup returns, brightest first.
#
# Derivation: the map draws every star it is given as a point, and a
# lookup of about 19,000 stars (a 5 degree view at magnitude 15 on a
# synthetic 10 million star catalog) took 47 ms and produced about a
# megabyte of JSON. 20,000 is just above that, so a normal view is never cut
# short, while an unusually dense field (the Milky Way) cannot make one
# response grow without bound. When it does hit the limit, the brightest
# stars still arrive first and only the faintest are dropped. Not yet
# measured on the real catalog, whose dense fields hold far more stars.
_MAXIMUM_STARS_PER_QUERY = 20000

# The widest circle, as a radius in degrees, whose stars come from the full
# Gaia catalog when it can answer. The user chose 2 degrees (2026-12-31),
# which the Planetarium asks for at a field of view of about 1.3 degrees or
# less. That catalog's time grows with the area: a 2 degree circle in the
# Milky Way took about 0.2 s to read on the same day, and the densest field
# tried, 1.3 degrees in Baade's Window, took 0.4 s.
_FULL_GAIA_MAXIMUM_RADIUS_DEG = 2.0

# Used when the caller gives no magnitude limit: fainter than any star in
# the catalog, so nothing is left out by the limit.
_NO_MAGNITUDE_LIMIT = 99.0


class DeepStarSource(Protocol):
    """Where the driver reads the downloaded stars from.

    `LocalDeepStarStore` provides this, reading from wayfindinglib's own
    local deep-star catalog (`wayfindinglib.drivers.catalog.deep_star_store`).
    """

    def find_deep_stars(
        self, ra: float, dec: float, radius: float, magnitude_limit: float, maximum_stars: int | None = None
    ) -> list[tuple[int, float, float, float]] | None:
        """Return ``(source_id, ra, dec, magnitude)`` for stars in a circle."""


class LocalDeepStarStore:
    """Adapts the catalogs on this computer to the `DeepStarSource` protocol.

    A small circle of sky is read from the full Gaia catalog when that can
    answer, and every other circle from the deep-star catalog. Binds a config
    object once so a caller (`SkyEngine`) doesn't have to thread it through
    every lookup. Provisioning (downloading the catalog) lives in
    `deep_star_catalog_builder.py`; this only reads what has already been
    saved.

    Parameters
    ----------
    config : `Any`, optional
        The application settings, used to find the catalog file. Defaults
        to `astrometricslib.get_configuration()` when not given.
    """

    def __init__(self, config: Any = None) -> None:
        if config is None:
            from astrometricslib import get_configuration

            config = get_configuration()
        self._config = config

    def find_deep_stars(
        self, ra: float, dec: float, radius: float, magnitude_limit: float, maximum_stars: int | None = None
    ) -> list[tuple[int, float, float, float]] | None:
        """Look up the saved stars inside a circle of sky.

        Returns
        -------
        stars : `list` [`tuple`] or `None`
            One ``(source_id, ra, dec, magnitude)`` tuple per star, or
            `None` if neither catalog is on this computer. See
            `astrometricslib.drivers.find_local_gaia_stars` and
            `deep_star_store.find_deep_stars`.
        """
        if radius <= _FULL_GAIA_MAXIMUM_RADIUS_DEG:
            stars = find_local_gaia_stars(ra, dec, radius, magnitude_limit, maximum_stars)
            if stars is not None:
                return stars
        from wayfindinglib.drivers.catalog import deep_star_store

        return deep_star_store.find_deep_stars(self._config, ra, dec, radius, magnitude_limit, maximum_stars)


class DeepStarCatalogDriver(CatalogDriver):
    """Query driver for the Gaia DR3 stars downloaded to this computer.

    Parameters
    ----------
    star_source : `DeepStarSource`, optional
        Where to read the downloaded stars from. Without one, no stars are
        ever returned.
    """

    def __init__(self, star_source: DeepStarSource | None = None) -> None:
        self._star_source = star_source

    @property
    def driver_name(self) -> str:
        """The registry key for this driver ("deep_stars")."""
        return "deep_stars"

    @property
    def display_name(self) -> str:
        """The human-readable catalog name."""
        return "Gaia DR3 (downloaded)"

    @property
    def maximum_query_radius_deg(self) -> float:
        """The largest radius, in degrees, this driver accepts (whole sky)."""
        return 180.0

    def query_region(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_limit: float | None = None,
    ) -> list[SkySource]:
        """Look up the downloaded stars in a circular sky region.

        Parameters
        ----------
        ra_degrees : float
            Center Right Ascension in degrees (ICRS).
        dec_degrees : float
            Center Declination in degrees (ICRS).
        radius_degrees : float
            Search radius in degrees.
        magnitude_limit : float, optional
            Faintest Gaia G magnitude wanted.

        Returns
        -------
        List[SkySource]
            Transient sky-source records, brightest first, at most
            _MAXIMUM_STARS_PER_QUERY of them. Empty if no catalog on this
            computer can answer. Their IDs are ``Gaia DR3 <source_id>``, the
            same names the star library gives the same stars, so a star that
            is both in the library and in this catalog is only drawn once.
        """
        objects, _ = self.query_region_with_status(ra_degrees, dec_degrees, radius_degrees, magnitude_limit)
        return objects

    def query_region_with_status(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_limit: float | None = None,
    ) -> tuple[list[SkySource], bool]:
        """Look up the downloaded stars and say whether the cap cut the list.

        Asks the store for one star more than the cap. Getting that extra star
        proves that at least one star was left out.

        Parameters
        ----------
        ra_degrees : float
            Center Right Ascension in degrees (ICRS).
        dec_degrees : float
            Center Declination in degrees (ICRS).
        radius_degrees : float
            Search radius in degrees.
        magnitude_limit : float, optional
            Faintest Gaia G magnitude wanted.

        Returns
        -------
        objects : `list` [`SkySource`]
            The stars, brightest first, at most _MAXIMUM_STARS_PER_QUERY.
        truncated : `bool`
            True when fainter stars in the region were dropped by the cap.
        """
        if self._star_source is None:
            return [], False
        limit = _NO_MAGNITUDE_LIMIT if magnitude_limit is None else magnitude_limit
        stars = self._star_source.find_deep_stars(
            ra_degrees, dec_degrees, radius_degrees, limit, maximum_stars=_MAXIMUM_STARS_PER_QUERY + 1
        )
        if stars is None:
            return [], False
        truncated = len(stars) > _MAXIMUM_STARS_PER_QUERY
        return [
            SkySource(
                id=f"Gaia DR3 {source_id}",
                name=f"Gaia DR3 {source_id}",
                common_name=f"Gaia DR3 {source_id}",
                ra=star_ra,
                dec=star_dec,
                magnitude=magnitude,
                spectral_type="",
                type="star",
                is_global=True,
                catalog_source=self.driver_name,
            )
            for source_id, star_ra, star_dec, magnitude in stars[:_MAXIMUM_STARS_PER_QUERY]
        ], truncated
