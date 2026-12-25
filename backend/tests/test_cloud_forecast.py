"""Purpose: Test the cloud forecast the apps read.

Description: The library's request is replaced, so no test uses the network.
The place is made up.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ExternalServiceError
from backend.services.observatory import cloud_forecast
from backend.services.observatory.cloud_forecast import CloudForecastService
from backend.services.observatory.plan_views import NightMoon

SUNSET = datetime(2026, 1, 1, 23, 40, tzinfo=UTC)
SUNRISE = datetime(2026, 1, 2, 14, 20, tzinfo=UTC)
SITE = {"latitude": "40.0012", "longitude": "-104.9987"}


class Settings:
    """A settings file that holds one section."""

    def __init__(self, values: dict[str, str]) -> None:
        """Keep the values of the section."""
        self.values = values

    def get(self, _section: str, key: str, fallback: str | None = None) -> str | None:
        """Give one value.

        Returns
        -------
        value : `str` or `None`
            The value, or `fallback`.
        """
        return self.values.get(key, fallback)


class World:
    """A service with a clock and a forecast server that can be changed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, site: dict[str, str]) -> None:
        """Make the service with 40 percent cloud in the first hour."""
        self.now = datetime(2026, 1, 1, 20, 0, tzinfo=UTC)
        self.asked: list[tuple[float, float]] = []
        self.is_down = False
        monkeypatch.setattr(cloud_forecast, "get_cloud_cover", self.ask)
        self.service = CloudForecastService(
            SimpleNamespace(app_config=Settings(site)),
            lambda: {"sunset_utc": SUNSET, "sunrise_utc": SUNRISE},
            clock=lambda: self.now,
        )

    def ask(self, latitude: float, longitude: float, *, days: int) -> list:
        """Stand in for the library's request.

        Returns
        -------
        hours : `list`
            One forecast hour.

        Raises
        ------
        ExternalServiceError
            While the server is down.
        """
        self.asked.append((latitude, longitude))
        if self.is_down:
            raise ExternalServiceError("down")
        return [(SUNSET.replace(minute=0), 40.4)]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    """Give a service at the made-up site.

    Returns
    -------
    world : `World`
        The service and what it depends on.
    """
    return World(monkeypatch, SITE)


def test_the_hours_run_from_sunset_to_sunrise(world: World) -> None:
    """The hour of the sunset comes first, and one with no value is `None`."""
    forecast = world.service.get_clouds()

    assert world.asked == [(40.0, -105.0)]
    assert forecast.fetched_at_utc == world.now
    assert forecast.hours[0].start_utc == datetime(2026, 1, 1, 23, tzinfo=UTC)
    assert forecast.hours[0].cloud_percent == 40
    assert forecast.hours[1].cloud_percent is None
    assert forecast.hours[-1].start_utc == datetime(2026, 1, 2, 14, tzinfo=UTC)
    assert len(forecast.hours) == 16


def test_the_forecast_is_asked_for_once_an_hour(world: World) -> None:
    """A repeat call within the hour answers from what is kept."""
    world.service.get_clouds()
    world.now += timedelta(minutes=59)
    world.service.get_clouds()
    assert len(world.asked) == 1

    world.now += timedelta(minutes=1)
    world.service.get_clouds()
    assert len(world.asked) == 2


def test_an_old_forecast_is_given_for_six_hours(world: World) -> None:
    """A failure waits some minutes, and the old hours stay until too old."""
    world.service.get_clouds()
    world.is_down = True
    world.now += timedelta(hours=2)
    assert world.service.get_clouds().hours
    world.now += timedelta(minutes=9)
    world.service.get_clouds()
    assert len(world.asked) == 2

    world.now += timedelta(hours=4)
    forecast = world.service.get_clouds()
    assert forecast.hours == []
    assert forecast.fetched_at_utc is None


def test_with_no_site_nothing_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """A settings file without a site gives no hours and sends nothing."""
    world = World(monkeypatch, {})

    assert world.service.get_clouds().hours == []
    assert world.asked == []


@pytest.mark.parametrize("site", [{"latitude": "40.0", "longitude": "-105.0"}, {}])
def test_the_moon_comes_with_or_without_a_forecast(
    monkeypatch: pytest.MonkeyPatch, site: dict[str, str]
) -> None:
    """It needs a site, not the forecast's server."""
    moon = NightMoon(illumination_percent=40.0, up_at_sunset=True)
    night = {
        "sunset_utc": datetime(2026, 12, 26, 0, tzinfo=UTC),
        "sunrise_utc": datetime(2026, 12, 26, 14, tzinfo=UTC),
    }
    monkeypatch.setattr(cloud_forecast, "get_cloud_cover", lambda *a, **k: [])
    service = CloudForecastService(
        SimpleNamespace(app_config=Settings(site)), night_times=lambda: night, night_moon=lambda: moon
    )

    assert service.get_clouds().moon == (moon if site else None)
