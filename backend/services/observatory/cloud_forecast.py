"""Purpose: Tell the apps how cloudy each hour of the planned night will be.

Description: The forecast comes from Open-Meteo, through the library's
`~astrometricslib.drivers.get_cloud_cover`, which sends only the site's rounded
latitude and longitude. The site is the one in the settings, and the night is
the one the plan shows.

The forecast is asked for at most once an hour and kept in memory. After a
failure it is not asked for again for some minutes, and the last forecast is
still given while it is less than six hours old. A forecast that cannot be had
is a status, not an error: the answer then has no hours. Nothing else in the
app uses this forecast, and it never changes a session.
"""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from astrometricslib.drivers import get_cloud_cover
from astrometricslib.exceptions import AstrometricsError
from backend.services.observatory.plan_views import NightMoon

logger = logging.getLogger(__name__)

# A forecast changes every few hours, so once an hour is often enough.
FETCH_AGE = timedelta(hours=1)
# How long to leave the server alone after it gave no answer.
RETRY_WAIT = timedelta(minutes=10)
# An older forecast than this says too little to show.
OLDEST_SHOWN = timedelta(hours=6)
# Today and the next two days, which hold the whole of the planned night.
FORECAST_DAYS = 3


class CloudHour(BaseModel):
    """The cloud of one hour of the night."""

    start_utc: datetime = Field(description="When the hour starts.")
    cloud_percent: int | None = Field(
        default=None, description="How much of the sky is under cloud, 0 to 100. `None` when not forecast."
    )


class CloudForecast(BaseModel):
    """The cloud of the planned night, hour by hour."""

    hours: list[CloudHour] = Field(default_factory=list, description="From sunset to sunrise, in order.")
    fetched_at_utc: datetime | None = Field(
        default=None, description="When the forecast was had. `None` with no hours."
    )
    moon: NightMoon | None = Field(
        default=None, description="The Moon that night. `None` when the site is not known."
    )


class CloudForecastService:
    """Ask for the cloud forecast, keep it, and cut it to the night."""

    def __init__(
        self,
        config: Any,
        night_times: Callable[[], dict[str, datetime]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        night_moon: Callable[[], NightMoon | None] = lambda: None,
    ) -> None:
        """Keep what the forecast depends on.

        Parameters
        ----------
        config : `AppConfiguration`
            The settings, for the observatory's place.
        night_times : callable
            Gives ``sunset_utc`` and ``sunrise_utc`` of the planned night.
        clock : callable, optional
            Gives the present moment.
        night_moon : callable, optional
            Gives the Moon of the planned night.
        """
        self._night_moon = night_moon
        self._config = config
        self._night_times = night_times
        self._clock = clock
        self._lock = threading.Lock()
        self._place: tuple[float, float] | None = None
        self._cover: dict[datetime, float | None] = {}
        self._fetched_at: datetime | None = None
        self._failed_at: datetime | None = None

    def get_clouds(self) -> CloudForecast:
        """Give the cloud of each hour from sunset to sunrise.

        Returns
        -------
        forecast : `CloudForecast`
            With no hours when no site is set, the night has no sunset and
            sunrise, or there is no forecast less than six hours old. The
            Moon is given with or without hours, when the site is set.
        """
        place = self._site()
        if place is None:
            return CloudForecast()
        night = self._night_times()
        moon = self._night_moon()
        sunset, sunrise = night.get("sunset_utc"), night.get("sunrise_utc")
        if sunset is None or sunrise is None:
            return CloudForecast(moon=moon)
        self._refresh(place)
        cover, fetched_at = self._cover, self._fetched_at
        if self._place != place or fetched_at is None or self._clock() - fetched_at >= OLDEST_SHOWN:
            return CloudForecast(moon=moon)
        hour = sunset.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        hours = []
        while hour < sunrise:
            percent = cover.get(hour)
            hours.append(CloudHour(start_utc=hour, cloud_percent=None if percent is None else round(percent)))
            hour += timedelta(hours=1)
        return CloudForecast(hours=hours, fetched_at_utc=fetched_at, moon=moon)

    def _site(self) -> tuple[float, float] | None:
        """Read the observatory's place from the settings.

        Returns
        -------
        place : `tuple` [`float`, `float`] or `None`
            Latitude and longitude rounded to two decimals, or `None` when
            they are not set.
        """
        settings = self._config.app_config
        try:
            return (
                round(float(settings.get("Observatory.Location", "latitude", fallback=None)), 2),
                round(float(settings.get("Observatory.Location", "longitude", fallback=None)), 2),
            )
        except TypeError, ValueError:
            return None

    def _refresh(self, place: tuple[float, float]) -> None:
        """Ask for a new forecast when it is time.

        A call that arrives while another one is asking does not wait for it.

        Parameters
        ----------
        place : `tuple` [`float`, `float`]
            Latitude and longitude.
        """
        if not self._lock.acquire(blocking=False):
            return
        try:
            now = self._clock()
            if place != self._place:
                self._place, self._cover, self._fetched_at, self._failed_at = place, {}, None, None
            if self._fetched_at is not None and now - self._fetched_at < FETCH_AGE:
                return
            if self._failed_at is not None and now - self._failed_at < RETRY_WAIT:
                return
            try:
                hours = get_cloud_cover(*place, days=FORECAST_DAYS)
            except AstrometricsError:
                self._failed_at = now
                logger.debug("No cloud forecast was had.")
                return
            self._cover, self._fetched_at, self._failed_at = dict(hours), now, None
        finally:
            self._lock.release()
