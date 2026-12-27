"""Purpose: Read the observatory site from the configuration.

Description: The site is the latitude, longitude and elevation of the
observatory. It decides which stars are up, when they rise and set, and
where the mount points. The ``[Observatory.Location]`` section of the
configuration holds it::

    ["Observatory.Location"]
    latitude = "39.74"     # degrees, north is positive
    longitude = "-104.99"  # degrees, east is positive (west is negative)
    elevation = "1609"     # metres above sea level; 0 if unknown

Every part of wayfindinglib reads the site through this module, which uses
astrometricslib's reading (`AppConfiguration.get_observatory_site`), so both
libraries agree on what counts as a site. No default site is ever used. A
missing, non-numeric or out-of-range value means there is no site:
`configured_observer_location` returns `None`, and
`require_observer_location` raises `ConfigurationError` for work that cannot
be done without one.
`get_or_seed_default_site_profile` stores the configured site as the default
`SiteProfile` the first time it is asked for
(`Wayfinding_Library_Architecture.md` Section 3.2).
"""

import logging
from typing import Any

from astrometricslib.exceptions import ConfigurationError
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile

logger = logging.getLogger(__name__)

LOCATION_SECTION = "Observatory.Location"
"""The configuration section that holds the site."""

_DEFAULT_SITE_PROFILE_ID = "default"

SITE_NOT_SET = (
    "The observatory's location is not set. Enter the latitude and longitude in the settings, then try again."
)
"""The message of work that cannot be done without a site."""

_noted: set[str] = set()


def configured_observer_location(config: Any) -> dict[str, float] | None:
    """Read the observatory site from the configuration.

    Parameters
    ----------
    config : `AppConfiguration` or `None`
        The application configuration.

    Returns
    -------
    location : `dict` [`str`, `float`] or `None`
        The ``"latitude"``, ``"longitude"`` and ``"elevation"`` (metres,
        0.0 if unset), or `None` if the configuration gives no usable site.
    """
    read = getattr(config, "get_observatory_site", None)
    site = None if read is None else read()
    if site is None:
        return None
    return {"latitude": site.latitude_deg, "longitude": site.longitude_deg, "elevation": site.elevation_m}


def require_observer_location(config: Any) -> dict[str, float]:
    """Return the observatory site, or refuse when there is none.

    Parameters
    ----------
    config : `AppConfiguration` or `None`
        The application configuration.

    Returns
    -------
    location : `dict` [`str`, `float`]
        As `configured_observer_location` gives it.

    Raises
    ------
    ConfigurationError
        If the configuration gives no usable site.
    """
    site = configured_observer_location(config)
    if site is None:
        raise ConfigurationError(SITE_NOT_SET)
    return site


def note_missing_site() -> None:
    """Say once that values which need a site are left out."""
    if "site" not in _noted:
        _noted.add("site")
        logger.info("%s Until then, times and altitudes that depend on it are left out.", SITE_NOT_SET)


def get_or_seed_default_site_profile(butler: Any, config: Any = None) -> SiteProfile:
    """Return the recorded default `SiteProfile`, seeding one if none exists.

    Parameters
    ----------
    butler : `wayfindinglib.drivers.butler.DiskButler`
        The storage layer to read from and, if seeding, write to.
    config : `AppConfiguration`, optional
        Application configuration to seed the default from.

    Returns
    -------
    site_profile : `SiteProfile`
        The recorded or newly seeded default site profile.

    Notes
    -----
    Raises `ConfigurationError` if none is recorded and the configuration
    gives no usable site.
    """
    existing = butler.get("site_profile", {"id": _DEFAULT_SITE_PROFILE_ID})
    if existing is not None:
        return existing
    site = require_observer_location(config)
    seeded = SiteProfile(
        id=_DEFAULT_SITE_PROFILE_ID,
        name="Default Site",
        latitude_deg=site["latitude"],
        longitude_deg=site["longitude"],
        elevation_m=site["elevation"],
    )
    butler.put(seeded, "site_profile", {"id": _DEFAULT_SITE_PROFILE_ID})
    return seeded
