"""Tests for the visibility report behind ``planner.sky.get_visibility``.

The report is checked against facts that can be worked out by hand: an
object that crosses the meridian a known time after the start, a blocked
range that removes part of the night, the Sun's dark span, and the request
errors.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import astropy.units as u
import pytest
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_sun
from astropy.time import Time

from astrometricslib import Target, Telescope
from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.models.planning.visibility import HorizonZone, VisibilityReport
from wayfindinglib.tasks.planning_tasks.visibility_report import build_visibility_report

START = 1791061200.0  # 2026-10-03T21:00:00Z, about 15:00 in Denver
"""A start time, in Unix seconds, in the afternoon at the test site."""


def _sky() -> SimpleNamespace:
    """Build a stand-in for `SkyEngine` at an example site (Denver, CO).

    Returns
    -------
    sky : `types.SimpleNamespace`
        An object with the location, sidereal time and flip delay.
    """
    location = EarthLocation(lat=39.74 * u.deg, lon=-104.99 * u.deg, height=0 * u.m)

    def sidereal_hours(time: Time) -> float:
        """Give the local sidereal time in hours.

        Parameters
        ----------
        time : `astropy.time.Time`
            The moment.

        Returns
        -------
        hours : `float`
            Local apparent sidereal time.
        """
        return float(time.sidereal_time("apparent", longitude=location.lon).hour)

    return SimpleNamespace(
        location=location,
        latitude=39.74,
        longitude=-104.99,
        elevation=0.0,
        meridian_flip_delay_min=5.0,
        get_local_sidereal_time=sidereal_hours,
    )


def _object_crossing_after(sky: SimpleNamespace, hours: float) -> Target:
    """Make an object that crosses the meridian a set time after the start.

    Parameters
    ----------
    sky : `types.SimpleNamespace`
        The stand-in sky.
    hours : `float`
        Hours after `START` at which it crosses.

    Returns
    -------
    sky_object : `Target`
        An object whose coordinates are text, like a library target.
    """
    sidereal_start = sky.get_local_sidereal_time(Time(START, format="unix"))
    right_ascension_hours = (sidereal_start + hours * 1.0027379) % 24.0
    # A plain number is read as hours of right ascension (like a target).
    # 5.76 degrees below the site's latitude, so the object peaks about 84
    # degrees up: under the 89 degree limit of the blocked-range test.
    declination = sky.latitude - 5.76
    return Target(
        id="X",
        sky=SkyCoord(str(right_ascension_hours), f"{declination:.2f}", unit=("hourangle", "deg")),
        name="X",
    )


def _table(sky: SimpleNamespace, sky_object: Target, **overrides: object) -> VisibilityReport:
    """Build a 12 hour report with default settings.

    Parameters
    ----------
    sky : `types.SimpleNamespace`
        The stand-in sky.
    sky_object : `Target`
        The object to tabulate.
    **overrides : `object`
        Arguments to change from the defaults. ``end_epoch`` sets the end
        in Unix seconds (`None` for one moment).

    Returns
    -------
    report : `VisibilityReport`
        The result of `build_visibility_report`.
    """
    arguments: dict = {
        "objects": [sky_object],
        "start": Time(START, format="unix"),
        "end": Time(START + 12 * 3600.0, format="unix"),
        "step_min": 30.0,
        "sections": frozenset({"samples", "meridian"}),
        "minimum_altitude_deg": 0.0,
        "horizon_zones": [],
        "timezone_offset_hours": 0.0,
    }
    if "end_epoch" in overrides:
        end_epoch = overrides.pop("end_epoch")
        arguments["end"] = None if end_epoch is None else Time(end_epoch, format="unix")
    arguments.update(overrides)
    return build_visibility_report(sky, **arguments)


def test_the_meridian_crossing_is_found_at_the_expected_time() -> None:
    """An object set to cross 6 hours after the start does so then."""
    sky = _sky()
    entry = _table(sky, _object_crossing_after(sky, 6.0)).objects[0]
    crossing = datetime.fromisoformat(entry.span.meridian_crossings[0].crossing)
    expected = datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert abs((crossing - expected).total_seconds()) < 60.0
    flip = datetime.fromisoformat(entry.span.meridian_crossings[0].flip_due)
    assert 290.0 < (flip - crossing).total_seconds() < 310.0


def test_a_blocked_range_removes_the_time_the_object_is_inside_it() -> None:
    """A limit of 89 degrees at every azimuth leaves no clear time."""
    sky = _sky()
    zones = [HorizonZone(azimuth_start_deg=0, azimuth_end_deg=359.9, min_clear_altitude_deg=89)]
    entry = _table(sky, _object_crossing_after(sky, 6.0), horizon_zones=zones).objects[0]
    assert entry.span.clear_of_horizon == []
    assert entry.span.usable == []
    assert entry.clear is False


def test_usable_time_is_inside_astronomical_night() -> None:
    """The usable span starts once the Sun is below -18 degrees."""
    sky = _sky()
    report = _table(sky, _object_crossing_after(sky, 6.0))
    night = report.night.astronomical_night[0]
    span = report.objects[0].span
    usable = span.usable[0]
    assert usable.start >= night.start
    assert usable.end <= night.end
    assert span.clear_of_horizon[0].hours > usable.hours - 0.01


def test_times_are_written_in_the_requested_offset() -> None:
    """A -6 hour offset shows local times with the offset."""
    sky = _sky()
    report = _table(sky, _object_crossing_after(sky, 6.0), timezone_offset_hours=-6.0)
    assert report.night.start == "2026-10-03T15:00:00-06:00"
    assert report.time == "2026-10-03T15:00:00-06:00"


def test_bad_requests_are_refused() -> None:
    """Too many steps or objects, a reversed span, or span-only arguments."""
    sky = _sky()
    sky_object = _object_crossing_after(sky, 1.0)
    with pytest.raises(InvalidArgumentError, match="time steps"):
        _table(sky, sky_object, step_min=1.0)
    with pytest.raises(InvalidArgumentError, match="before"):
        _table(sky, sky_object, end_epoch=START - 10)
    with pytest.raises(InvalidArgumentError, match="objects per time table"):
        _table(sky, sky_object, objects=[sky_object] * 31)
    with pytest.raises(InvalidArgumentError, match="until"):
        _table(sky, sky_object, end_epoch=None)


def test_no_objects_gives_an_empty_report() -> None:
    """An empty list is answered with no objects, not an error."""
    sky = _sky()
    report = _table(
        sky,
        _object_crossing_after(sky, 1.0),
        objects=[],
        end_epoch=None,
        step_min=None,
        sections=frozenset(),
    )
    assert report.objects == []


@pytest.mark.parametrize("include_samples", [True, False])
def test_samples_can_be_left_out(include_samples: bool) -> None:
    """The row-by-row table appears only when asked for."""
    sky = _sky()
    sections = frozenset({"samples"}) if include_samples else frozenset()
    entry = _table(sky, _object_crossing_after(sky, 6.0), sections=sections).objects[0]
    assert (entry.span.samples is not None) is include_samples


def test_one_moment_gives_position_and_meridian_status() -> None:
    """With no end time each object has its start values and no span."""
    sky = _sky()
    sky_object = _object_crossing_after(sky, 2.0)
    report = _table(sky, sky_object, end_epoch=None, step_min=None, sections=frozenset({"meridian"}))
    entry = report.objects[0]
    assert report.night is None
    assert entry.span is None
    assert entry.meridian.hour_angle_hours == pytest.approx(-2.0, abs=0.01)
    assert entry.meridian.flip_required is False
    assert entry.meridian.time_to_flip_s == pytest.approx(7200.0, abs=60.0)


def test_the_meridian_section_is_left_out_unless_asked_for() -> None:
    """Without include=["meridian"] the meridian field stays empty."""
    sky = _sky()
    entry = _table(sky, _object_crossing_after(sky, 2.0), sections=frozenset()).objects[0]
    assert entry.meridian is None


def test_twilight_stages_come_in_order_and_end_where_the_dark_span_starts() -> None:
    """Sunset, then civil, nautical and astronomical twilight, going down."""
    sky = _sky()
    report = _table(sky, _object_crossing_after(sky, 6.0))
    going_down = [event for event in report.night.sun_events if event.going == "down"]
    assert [event.event.split("(")[1] for event in going_down] == [
        "sunset or sunrise)",
        "civil twilight)",
        "nautical twilight)",
        "astronomical twilight)",
    ]
    times = [event.time for event in going_down]
    assert times == sorted(times)
    last = datetime.fromisoformat(going_down[-1].time)
    night_start = datetime.fromisoformat(report.night.astronomical_night[0].start)
    assert abs((last - night_start).total_seconds()) < 30 * 60


_ONE_MOMENT: dict = {"end_epoch": None, "step_min": None, "sections": frozenset()}
"""The arguments that ask about the start moment only."""


def _telescope(enabled: bool, minimum_deg: float, maximum_deg: float) -> Telescope:
    """Make a telescope with the given altitude limits.

    Returns
    -------
    telescope : `Telescope`
        The telescope.
    """
    return Telescope(
        id="T",
        name="T",
        focal_length_mm=450.0,
        focal_ratio=6.0,
        altitude_limits_enabled=enabled,
        min_altitude_deg=minimum_deg,
        max_altitude_deg=maximum_deg,
    )


_DARK_MOMENT = {**_ONE_MOMENT, "start": Time(START + 8 * 3600.0, format="unix")}
"""One moment at night, about 23:00 in Denver, so darkness changes nothing."""


def test_in_daylight_the_times_are_in_the_coming_dark() -> None:
    """A time it is given lies in the coming night, never in daylight."""
    sky = _sky()
    entry = _table(sky, _object_crossing_after(sky, 4.0), **_ONE_MOMENT).objects[0]

    assert entry.observable_from is not None
    for moment in (entry.observable_from, entry.observable_until):
        frame = AltAz(obstime=Time(moment), location=sky.location)
        assert get_sun(Time(moment)).transform_to(frame).alt.deg < -17.0


@pytest.mark.parametrize(
    ("telescope", "leaves_at_altitude"),
    [
        (None, 0.0),
        (_telescope(False, 30.0, 60.0), 0.0),
        (_telescope(True, -90.0, 90.0), 0.0),
        (_telescope(True, 30.0, 90.0), 30.0),
    ],
)
def test_the_observable_times_follow_the_telescope_limits(
    telescope: Telescope | None, leaves_at_altitude: float
) -> None:
    """Limits off or empty leave only the 0 degree floor."""
    sky = _sky()
    sky_object = _object_crossing_after(sky, 5.0)
    entry = _table(sky, sky_object, **_DARK_MOMENT, telescope=telescope).objects[0]
    # In the dark it can be observed from the moment asked about.
    assert entry.observable_from == _DARK_MOMENT["start"].to_datetime(timezone=UTC).replace(microsecond=0)
    altaz = sky_object.sky.transform_to(AltAz(obstime=Time(entry.observable_until), location=sky.location))
    assert altaz.alt.deg == pytest.approx(leaves_at_altitude, abs=0.3)


def test_a_maximum_and_a_zone_narrow_the_observable_times() -> None:
    """Above the maximum now it says when it comes back under it."""
    sky = _sky()
    sky_object = _object_crossing_after(sky, 8.0)
    entry = _table(sky, sky_object, **_DARK_MOMENT, telescope=_telescope(True, -90.0, 70.0)).objects[0]
    assert entry.altitude_deg > 70.0
    altaz = sky_object.sky.transform_to(AltAz(obstime=Time(entry.observable_from), location=sky.location))
    assert altaz.alt.deg == pytest.approx(70.0, abs=0.3)

    wall = HorizonZone(azimuth_start_deg=0.0, azimuth_end_deg=359.9, min_clear_altitude_deg=89.0)
    blocked = _table(sky, sky_object, **_DARK_MOMENT, horizon_zones=[wall]).objects[0]
    assert (blocked.observable_from, blocked.observable_until, blocked.clear) == (None, None, False)
    assert blocked.model_dump(mode="json")["observable_from"] is None
