"""Abstract base class for online astronomical catalog query drivers.

Each concrete driver encapsulates the query logic for one online catalog
service and returns transient `SkySource` records that are NEVER
recorded to the local astrometrics database.
"""

import abc
import logging

from wayfindinglib.models.planning.sky_source import SkySource

logger = logging.getLogger(__name__)


class CatalogDriver(abc.ABC):
    """Abstract base for online astronomical catalog query drivers.

    Each subclass implements query_region() for a specific online service
    (SIMBAD, GAIA, VizieR, etc.). Drivers are stateless singletons — they
    hold no per-query mutable state and are safe to call concurrently.
    """

    @property
    @abc.abstractmethod
    def driver_name(self) -> str:
        """Short unique identifier used as a registry key.

        For example, 'simbad' or 'gaia'.
        """

    @property
    @abc.abstractmethod
    def display_name(self) -> str:
        """Human-readable label shown in the UI (e.g. 'SIMBAD', 'GAIA DR3')."""

    @property
    def maximum_query_radius_deg(self) -> float:
        """Maximum query radius accepted by this driver.

        Subclasses should override to enforce service-specific limits and
        prevent runaway queries against large catalogs such as GAIA.

        Returns
        -------
        float
            Maximum search radius in degrees. Defaults to 5.0.
        """
        return 5.0

    @abc.abstractmethod
    def query_region(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_limit: float | None = None,
    ) -> list[SkySource]:
        """Query the catalog for objects in a circular sky region.

        The caller is responsible for clamping radius_degrees to
        maximum_query_radius_deg before calling this method.
        Implementations should still handle oversized radii gracefully.

        Parameters
        ----------
        ra_degrees : float
            Center Right Ascension in degrees (ICRS).
        dec_degrees : float
            Center Declination in degrees (ICRS).
        radius_degrees : float
            Search radius in degrees.
        magnitude_limit : float, optional
            Faintest magnitude the caller wants. A driver that can use this
            to fetch fewer stars should; one that cannot may ignore it.

        Returns
        -------
        List[SkySource]
            Transient sky-source records, marked global, with
            ``catalog_source`` set to this driver's name. Must not be saved
            to the database.
        """

    def query_region_with_status(
        self,
        ra_degrees: float,
        dec_degrees: float,
        radius_degrees: float,
        magnitude_limit: float | None = None,
    ) -> tuple[list[SkySource], bool]:
        """Query a sky region and say whether the answer was cut short.

        A driver that limits how many stars it returns should override this,
        so the caller knows the list may be missing the faintest stars. The
        default suits drivers that never cut their answer.

        Parameters
        ----------
        ra_degrees : float
            Center Right Ascension in degrees (ICRS).
        dec_degrees : float
            Center Declination in degrees (ICRS).
        radius_degrees : float
            Search radius in degrees.
        magnitude_limit : float, optional
            Faintest magnitude the caller wants.

        Returns
        -------
        objects : `list` [`SkySource`]
            What `query_region` returns.
        truncated : `bool`
            True when stars inside the region were left out of ``objects``.
        """
        objects = self.query_region(ra_degrees, dec_degrees, radius_degrees, magnitude_limit)
        return objects, False
