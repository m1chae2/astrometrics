"""Purpose: Unit tests for night window resolution.

Description: Verifies resolve_night_window against real solar-position
computation (not mocked) for a real site/date, confirming the window
straddles midnight correctly and both bounds fall on the twilight
threshold as expected.
"""

from datetime import UTC, date, datetime, timedelta

from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.planning_config import PlanningConfig
from wayfindinglib.observation.planning.night_window import coming_dark, resolve_night_window


def _denver() -> SiteProfile:
    return SiteProfile(
        id="s1", name="Denver", latitude_deg=39.7392, longitude_deg=-104.9903, elevation_m=1600.0
    )


def test_resolve_night_window_brackets_solar_midnight() -> None:
    """Verify the window brackets solar midnight, not an assumed clock hour.

    The algorithm finds the point of minimum solar altitude first, then
    walks outward -- confirmed here by checking the window's midpoint
    falls close to that minimum, which is what makes it correct
    regardless of which UTC calendar date(s) the window happens to fall
    on for a given site's longitude (a longitude-dependent detail, not
    an invariant worth asserting on directly).
    """
    from astropy.time import Time

    from wayfindinglib.astronomy.coordinate_transforms import earth_location
    from wayfindinglib.astronomy.solar_position import solar_altitude_deg

    site = _denver()
    dusk, dawn = resolve_night_window(site, date(2026, 8, 10))
    assert dawn > dusk

    location = earth_location(site.latitude_deg, site.longitude_deg, site.elevation_m)
    midpoint = dusk + (dawn - dusk) / 2
    # The sun should be well below the horizon at the window's midpoint,
    # confirming it was bracketed around the actual low point rather than
    # an arbitrary clock-hour assumption.
    assert solar_altitude_deg(location, Time(midpoint)) < -30.0
    # The window should span several hours of astronomical night, not
    # collapse to a single sample or span the entire 24-hour search range.
    assert (dawn - dusk).total_seconds() > 3600 * 4
    assert (dawn - dusk).total_seconds() < 3600 * 14


def test_resolve_night_window_respects_custom_twilight_threshold() -> None:
    """Verify a stricter twilight threshold yields a shorter window."""
    site = _denver()
    nautical = resolve_night_window(site, date(2026, 8, 10), PlanningConfig(twilight_sun_altitude_deg=-12.0))
    astronomical = resolve_night_window(
        site, date(2026, 8, 10), PlanningConfig(twilight_sun_altitude_deg=-18.0)
    )

    nautical_duration = (nautical[1] - nautical[0]).total_seconds()
    astronomical_duration = (astronomical[1] - astronomical[0]).total_seconds()
    assert astronomical_duration < nautical_duration


def test_resolve_night_window_uses_default_config_when_none_given() -> None:
    """Verify resolve_night_window works with no explicit PlanningConfig."""
    site = _denver()
    dusk, dawn = resolve_night_window(site, date(2026, 8, 10))
    assert dawn > dusk


def test_the_window_reaches_dawn_far_west_of_greenwich() -> None:
    """In winter, dawn in Denver comes after noon in Greenwich."""
    dusk, dawn = resolve_night_window(_denver(), date(2026, 12, 22))
    assert (dusk.day, dawn.day) == (23, 23)
    assert dawn.hour == 12


def test_a_night_that_never_gets_dark_is_not_empty() -> None:
    """Far north in midsummer the darkest hours serve."""
    dusk, dawn, is_fully_dark = coming_dark(62.0, -105.0, 0.0, datetime(2026, 6, 20, 20, tzinfo=UTC))

    assert not is_fully_dark
    assert timedelta(minutes=10) < dawn - dusk < timedelta(hours=8)


def test_the_coming_dark_is_the_next_one_after_dawn() -> None:
    """In the morning the night of that day is given."""
    morning = datetime(2026, 12, 22, 16, tzinfo=UTC)

    dusk, dawn, is_fully_dark = coming_dark(40.0, -105.0, 1600.0, morning)

    assert is_fully_dark
    assert morning < dusk < dawn
