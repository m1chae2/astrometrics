"""Tests for what the night's sky holds: the meridian flip and the Moon."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from wayfindinglib.observation.planning import schedule_reading
from wayfindinglib.observation.planning.schedule_reading import _moon
from wayfindinglib.observation.planning.target_sky import TargetSky


def test_a_flip_needs_pictures_on_both_sides() -> None:
    """Pictures that start after the meridian see no change of side."""
    noon = datetime(2026, 12, 25, 18, tzinfo=UTC)
    crossing, due = noon + timedelta(hours=10), noon + timedelta(hours=10, minutes=4)
    sky = TargetSky(crossings=[(crossing, due)])
    hour = timedelta(hours=1)

    assert sky.flip_between(crossing - hour, crossing + hour) == due
    assert sky.flip_between(crossing + timedelta(minutes=1), crossing + hour) is None
    assert sky.flip_between(crossing - hour, crossing) is None


def test_the_moon_distance_is_that_of_the_middle() -> None:
    """Of the expected time, else of the dark time the target is high."""
    dusk = datetime(2026, 12, 26, 1, tzinfo=UTC)
    rows = [(dusk + timedelta(hours=step), -30.0, 10.0 * step, 40.0 + step) for step in range(6)]
    sky = TargetSky(moon=rows)

    assert sky.moon_distance(dusk, dusk + timedelta(hours=2), 0.0) == 41
    assert sky.moon_distance(None, None, 20.0) == 44
    assert sky.moon_distance(None, None, 80.0) is None


def test_the_moon_is_close_only_when_near_bright_and_up() -> None:
    """All three are needed, over the expected or the usable time."""
    dusk = datetime(2026, 12, 26, 1, tzinfo=UTC)
    hour = timedelta(hours=1)
    near = TargetSky(moon=[(dusk + hour * step, -30.0, 50.0, 20.0) for step in range(6)])
    far = TargetSky(moon=[(dusk + hour * step, -30.0, 50.0, 31.0) for step in range(6)])
    up = [(dusk, dusk + 2 * hour)]

    assert near.is_moon_close(dusk, dusk + hour, 20.0, 0.8, up)
    assert near.is_moon_close(None, None, 20.0, 0.8, up)
    assert not near.is_moon_close(dusk + 3 * hour, dusk + 4 * hour, 20.0, 0.8, up)
    assert not near.is_moon_close(dusk, dusk + hour, 20.0, 0.5, up)
    assert not near.is_moon_close(None, None, 60.0, 0.8, up)
    assert not far.is_moon_close(dusk, dusk + hour, 20.0, 0.8, up)


@pytest.mark.parametrize(
    ("spans", "expected"),
    [
        ([(-8, 20)], (True, None, None)),
        ([], (False, None, None)),
        ([(-8, 4)], (True, None, 4)),
        ([(5, 20)], (False, 5, None)),
    ],
)
def test_a_moon_up_all_night_is_told_from_one_never_up(
    spans: list[tuple[int, int]], expected: tuple[bool, int | None, int | None]
) -> None:
    """Without a rise or set, `is_up_at_sunset` says which."""
    sunset = datetime(2026, 12, 26, 0, tzinfo=UTC)
    night = {"sunset": sunset, "sunrise": sunset + timedelta(hours=14)}
    report = SimpleNamespace(
        illumination_fraction=0.75,
        above_horizon=[
            SimpleNamespace(
                start=(sunset + timedelta(hours=a)).isoformat(),
                end=(sunset + timedelta(hours=b)).isoformat(),
            )
            for a, b in spans
        ],
    )

    moon, _up = _moon(report, night)

    hours = [
        None if value is None else int((value - sunset).total_seconds() // 3600)
        for value in (moon.rise_at, moon.set_at)
    ]
    assert (moon.is_up_at_sunset, *hours) == expected


def test_a_night_that_runs_keeps_its_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A change of the telescope's minimum shows once it is over."""
    limit = 20.0
    telescope = SimpleNamespace(altitude_limits_enabled=True, min_altitude_deg=limit)
    catalog = SimpleNamespace(active_telescope=lambda: telescope)
    monkeypatch.setattr(schedule_reading, "get_equipment_catalog", lambda _config: catalog)
    context, memory = SimpleNamespace(config=None), schedule_reading.ScheduleMemory()
    item = SimpleNamespace(id="a", target_id="M 81", plan=SimpleNamespace(minimum_altitude_deg=None))
    floors = schedule_reading._floors

    assert floors(context, memory, [item], False) == {"a": 20.0}
    assert floors(context, memory, [item], True) == {"a": 20.0}
    telescope.min_altitude_deg = 30.0
    assert floors(context, memory, [item], True) == {"a": 20.0}
    assert floors(context, memory, [item], False) == {"a": 30.0}
