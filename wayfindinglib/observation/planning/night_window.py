"""Purpose: Night Window Resolution.

Description: Brackets the astronomically usable portion of a calendar
night by sampling solar altitude at a configurable interval and
thresholding against a twilight definition -- coarse, sample-step
bracketing rather than exact rise/set bisection, adequate for the
scheduling granularity this subsystem needs
(`Wayfinding_Library_Architecture.md` Section 8, "Placement
constraints"). This is the *policy* of
which solar altitude brackets a usable night; the underlying solar
altitude calculation itself is Foundation-level, pure calculation in
`wayfindinglib.astronomy.solar_position`.
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache

from astropy.time import Time

from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.astronomy.solar_position import solar_altitude_deg
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.planning_config import PlanningConfig

_TWILIGHT_FALLBACK_DEG = -12.0
"""Nautical twilight: the dark span where the sky never gets fully dark."""


_KEPT_NIGHTS = 64
"""Night windows kept in memory."""


SUNSET_ALTITUDE_DEG = -0.833
"""The Sun's altitude at sunrise and sunset: its upper edge on the horizon."""


def sun_is_up(site: Mapping[str, float] | None, moment: datetime) -> bool:
    """Say whether it is day at a site.

    Parameters
    ----------
    site : `~collections.abc.Mapping` or `None`
        ``latitude``, ``longitude`` and ``elevation``.
    moment : `datetime`
        An aware time.

    Returns
    -------
    is_up : `bool`
        `True` between sunrise and sunset; `False` with no site.
    """
    if site is None:
        return False
    location = earth_location(site["latitude"], site["longitude"], site.get("elevation", 0.0))
    utc = moment.astimezone(UTC).replace(tzinfo=None)
    return solar_altitude_deg(location, Time(utc)) > SUNSET_ALTITUDE_DEG


def night_dark(
    latitude_deg: float, longitude_deg: float, elevation_m: float, night: date
) -> tuple[datetime, datetime, bool]:
    """Give the dark span of one observing night.

    Parameters
    ----------
    latitude_deg, longitude_deg, elevation_m : `float`
        The site.
    night : `datetime.date`
        The date the night began.

    Returns
    -------
    dusk, dawn : `datetime`
        The span, in UTC with its zone.
    is_fully_dark : `bool`
        `False` where the Sun does not get fully dark that night.
    """
    site = SiteProfile(
        id="here",
        name="here",
        latitude_deg=latitude_deg,
        longitude_deg=longitude_deg,
        elevation_m=elevation_m,
    )
    dusk, dawn = (end.replace(tzinfo=UTC) for end in resolve_night_window(site, night))
    location = earth_location(latitude_deg, longitude_deg, elevation_m)
    midpoint = Time((dusk + (dawn - dusk) / 2).replace(tzinfo=None))
    is_fully_dark = solar_altitude_deg(location, midpoint) <= PlanningConfig().twilight_sun_altitude_deg
    return dusk, dawn, is_fully_dark


def coming_dark(
    latitude_deg: float, longitude_deg: float, elevation_m: float, moment: datetime
) -> tuple[datetime, datetime, bool]:
    """Give the dark span that is going on, or else the next one.

    Parameters
    ----------
    latitude_deg, longitude_deg, elevation_m : `float`
        The site.
    moment : `datetime`
        An aware time.

    Returns
    -------
    dusk, dawn : `datetime`
        The span, in UTC with its zone.
    is_fully_dark : `bool`
        `False` where the Sun does not get fully dark that night.
    """
    day = moment.astimezone(UTC).date() - timedelta(days=1)
    for offset in range(3):
        dusk, dawn, is_fully_dark = night_dark(
            latitude_deg, longitude_deg, elevation_m, day + timedelta(days=offset)
        )
        if dawn > moment:
            break
    return dusk, dawn, is_fully_dark


def resolve_night_window(
    site_profile: SiteProfile,
    night_date: date,
    config: PlanningConfig | None = None,
) -> tuple[datetime, datetime]:
    """Bracket the astronomically usable window for one calendar night.

    Samples solar altitude across a 24-hour window centered on solar
    midnight at the site for `night_date`, then walks outward from the point of
    minimum altitude to find where it first crosses the configured
    twilight threshold in each direction -- correctly handling the
    midnight-wrap case by construction, since the search starts from
    the night's actual low point rather than assuming it falls at any
    particular clock hour.

    Parameters
    ----------
    site_profile : `SiteProfile`
        The observing location.
    night_date : `date`
        The calendar date the observing night begins on.
    config : `PlanningConfig`, optional
        Supplies the time step and twilight threshold. Uses documented
        defaults if `None`.

    Returns
    -------
    dusk, dawn : `tuple` [`datetime`, `datetime`]
        The bracketed window, in UTC. Where the Sun does not get that low all
        night, the darkest span: below `_TWILIGHT_FALLBACK_DEG`, or else
        within a degree of the night's lowest.
    """
    config = config or PlanningConfig()
    return _night_window(
        site_profile.latitude_deg,
        site_profile.longitude_deg,
        site_profile.elevation_m,
        night_date,
        config.night_window_time_step_min,
        config.twilight_sun_altitude_deg,
    )


@lru_cache(maxsize=_KEPT_NIGHTS)
def _night_window(
    latitude_deg: float,
    longitude_deg: float,
    elevation_m: float,
    night_date: date,
    step_min: float,
    threshold: float,
) -> tuple[datetime, datetime]:
    """Work out one night's window once; it does not change with the clock.

    Returns
    -------
    dusk, dawn : `datetime`
        As `resolve_night_window`.
    """
    location = earth_location(latitude_deg, longitude_deg, elevation_m)
    # Local noon of the date by the Sun, in UTC. From noon UTC, a site far to
    # the west would lose the end of its night.
    window_start = datetime(night_date.year, night_date.month, night_date.day, 12, 0, 0) - timedelta(
        hours=longitude_deg / 15.0
    )
    step = timedelta(minutes=step_min)
    sample_times = [window_start + step * index for index in range(int(timedelta(hours=24) / step) + 1)]
    # All samples at once: one at a time takes seconds for each night.
    sample_altitudes = [float(value) for value in solar_altitude_deg(location, Time(sample_times))]

    min_idx = min(range(len(sample_altitudes)), key=lambda i: sample_altitudes[i])
    lowest = sample_altitudes[min_idx]
    if lowest > threshold:
        threshold = _TWILIGHT_FALLBACK_DEG if lowest < _TWILIGHT_FALLBACK_DEG else lowest + 1.0
    dusk_idx = 0
    for i in range(min_idx, -1, -1):
        if sample_altitudes[i] > threshold:
            dusk_idx = i + 1
            break

    dawn_idx = len(sample_times) - 1
    for i in range(min_idx, len(sample_altitudes)):
        if sample_altitudes[i] > threshold:
            dawn_idx = i
            break

    return sample_times[dusk_idx], sample_times[dawn_idx]
