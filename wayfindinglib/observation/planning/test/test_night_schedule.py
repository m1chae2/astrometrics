"""Purpose: Test the order of a night with the least air mass.

Description: The targets are given by their altitudes over a short night, so
the best order can also be found by trying every order.
"""

import itertools
from datetime import UTC, datetime, timedelta

import pytest
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.time import Time

from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.observation.planning.night_schedule import (
    Candidate,
    Night,
    _follow,
    best_order,
    mean_airmass,
)
from wayfindinglib.observation.planning.run_times import Job, SkySample
from wayfindinglib.observation.planning.schedule_reading import _never_starts

DUSK = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
"""When the night of the tests gets dark."""

NIGHT = Night(DUSK, DUSK, DUSK + timedelta(hours=6))
"""Six dark hours."""


def _sky(start_deg: float, per_hour_deg: float) -> list[SkySample]:
    """Give a target that rises or sets steadily.

    Returns
    -------
    sky : `list` [`SkySample`]
        A sample every 10 minutes.
    """
    return [
        SkySample(
            DUSK + timedelta(minutes=step * 10),
            -30.0,
            max(min(start_deg + per_hour_deg * step / 6, 85.0), -10.0),
        )
        for step in range(48)
    ]


def _candidate(key: str, hours: float, sky: list[SkySample], **values: object) -> Candidate:
    """Make an observation that takes some hours.

    Returns
    -------
    candidate : `Candidate`
        With a lowest altitude of 20 degrees.
    """
    own = values.pop("is_own", True)
    job = Job(key, exposures_s=hours * 3600.0, floor_deg=20.0, sky=sky, target_id=key, **values)
    return Candidate(job, is_own=bool(own))


def _ids(order: list[int], candidates: list[Candidate]) -> list[str]:
    """Name an order.

    Returns
    -------
    ids : `list` [`str`]
        The observation ids.
    """
    return [candidates[index].job.observation_id for index in order]


def test_a_setting_target_goes_first_and_a_rising_one_last() -> None:
    """Each is taken while it is high."""
    candidates = [
        _candidate("rising", 2.0, _sky(25.0, 10.0)),
        _candidate("high", 2.0, _sky(70.0, 0.0)),
        _candidate("setting", 2.0, _sky(75.0, -10.0)),
    ]

    assert _ids(best_order(candidates, NIGHT), candidates) == ["setting", "high", "rising"]


@pytest.mark.parametrize("seed", range(4))
def test_the_order_is_the_best_of_all(seed: int) -> None:
    """Trying every order finds nothing better."""
    candidates = [
        _candidate(f"t{index}", 1.0 + 0.5 * ((index + seed) % 3), _sky(25.0 + 9 * ((index * seed) % 7), rate))
        for index, rate in enumerate((9.0, -6.0, 0.0, 4.0, -12.0))
    ]
    states = [
        _follow(order, candidates, NIGHT)
        for size in range(len(candidates) + 1)
        for order in itertools.permutations(range(len(candidates)), size)
    ]
    best = min((state for state in states if state is not None), key=lambda state: state.cost)

    found = _follow(best_order(candidates, NIGHT), candidates, NIGHT)

    # The search looks at steps of 5 minutes, which may cost a few seconds.
    assert found.cost <= best.cost + 0.01 * abs(best.cost)


def test_a_fixed_time_is_kept_and_the_others_go_around_it() -> None:
    """The set time holds although another order looks through less air."""
    later = DUSK + timedelta(hours=3)
    candidates = [
        _candidate("fixed", 1.0, _sky(50.0, 0.0), timing="START_AT", timing_at=later),
        _candidate("a", 2.0, _sky(60.0, 0.0)),
        _candidate("b", 1.0, _sky(60.0, -5.0)),
    ]

    order = best_order(candidates, NIGHT)
    state = _follow(order, candidates, NIGHT)

    assert state.fixed == 1
    assert _follow(order[: order.index(0)], candidates, NIGHT).cursor <= later
    assert len(order) == 3


def test_it_does_not_wait_for_a_slightly_higher_target() -> None:
    """An hour of waiting costs more than a little air."""
    candidates = [_candidate("climbing", 1.0, _sky(55.0, 5.0))]

    state = _follow(best_order(candidates, NIGHT), candidates, NIGHT)

    assert state.cursor == DUSK + timedelta(hours=1)


def test_what_does_not_fit_wholly_is_left_out_and_nothing_is_cut_short() -> None:
    """The higher one of two that do not both fit is taken."""
    candidates = [
        _candidate("too long", 7.0, _sky(60.0, 0.0)),
        _candidate("higher", 4.0, _sky(80.0, 0.0), is_own=False),
        _candidate("lower own", 4.0, _sky(40.0, 0.0)),
    ]

    assert _ids(best_order(candidates, NIGHT), candidates) == ["higher"]


def test_your_own_decides_only_between_about_equal_ones() -> None:
    """A little air is worth it; a lot is not."""
    candidates = [
        _candidate("suggested", 4.0, _sky(62.0, 0.0), is_own=False),
        _candidate("own", 4.0, _sky(60.0, 0.0)),
    ]

    assert _ids(best_order(candidates, NIGHT), candidates) == ["own"]


def test_a_low_target_is_left_out_unless_the_schedule_is_sorted() -> None:
    """Air mass above 2 is not worth the time it fills."""
    candidates = [_candidate("low", 2.0, _sky(25.0, 0.0))]

    assert best_order(candidates, NIGHT) == []
    assert best_order(candidates, NIGHT, keep_all=True) == [0]


@pytest.mark.parametrize("seed", range(3))
def test_it_is_no_worse_than_by_transit_or_greedy(seed: int) -> None:
    """Orders that are easy to think of do not beat it."""
    candidates = [
        _candidate(
            f"t{index}", 0.5 + 0.25 * ((index * 3 + seed) % 5), _sky(22.0 + (index * 13 + seed) % 40, rate)
        )
        for index, rate in enumerate((12.0, -8.0, 0.0, 6.0, -11.0, 3.0, 9.0, -4.0))
    ]
    transit = sorted(
        range(len(candidates)),
        key=lambda index: max(candidates[index].job.sky, key=lambda sample: sample.target_deg).at,
    )

    def filled(order: list[int]) -> float:
        """Give the cost of an order, leaving out what does not fit or pay.

        Returns
        -------
        cost : `float`
            The cost of what is kept.
        """
        kept, cost = [], 0.0
        for index in order:
            state = _follow([*kept, index], candidates, NIGHT)
            if state is not None and state.cost < cost:
                kept, cost = [*kept, index], state.cost
        return cost

    greedy = sorted(
        range(len(candidates)),
        key=lambda index: (_follow([index], candidates, NIGHT) or _follow([], candidates, NIGHT)).cost,
    )
    found = _follow(best_order(candidates, NIGHT), candidates, NIGHT)

    for order in (transit, greedy):
        assert found.cost <= filled(order) + 0.01 * abs(found.cost)


def test_many_targets_give_the_same_order_each_time() -> None:
    """Also when the list comes in another order."""
    candidates = [
        _candidate(f"t{index:02}", 0.4, _sky(25.0 + 5 * (index % 8), (index % 5) * 4 - 8))
        for index in range(12)
    ]
    order = best_order(candidates, NIGHT)
    resorted = [candidates[index] for index in order]
    resorted += [candidate for candidate in candidates if candidate not in resorted]

    assert _ids(best_order(resorted, NIGHT), resorted) == _ids(order, candidates)
    assert 1.0 <= mean_airmass(order, candidates, NIGHT) < 3.0


def test_nothing_to_take_gives_an_empty_order() -> None:
    """No candidate, no order."""
    assert best_order([], NIGHT) == []


def _real_candidates(hours: dict[str, float]) -> tuple[list[Candidate], Night]:
    """Give real targets over a winter night at a made-up site.

    Returns
    -------
    candidates : `list` [`Candidate`]
        With their altitudes every 10 minutes.
    night : `Night`
        The dark hours of 2026-12-25 at 40 N, 105 W.
    """
    positions = {
        "M 31": (10.68, 41.27),
        "M 45": (56.75, 24.12),
        "NGC 2244": (97.98, 4.94),
        "NGC 2403": (114.21, 65.60),
        "NGC 2903": (143.04, 21.50),
        "M 81": (148.89, 69.07),
        "M 101": (210.80, 54.35),
    }
    dusk = datetime(2026, 12, 26, 1, 20, tzinfo=UTC)
    night = Night(dusk, dusk, dusk + timedelta(hours=11, minutes=40))
    moments = [dusk + timedelta(minutes=10 * step) for step in range(-6, 78)]
    frame = AltAz(obstime=Time(moments), location=EarthLocation(lat=40.0 * u.deg, lon=-105.0 * u.deg))
    candidates = []
    for name, length in hours.items():
        ra_deg, dec_deg = positions[name]
        altitudes = SkyCoord(ra_deg, dec_deg, unit="deg").transform_to(frame).alt.deg
        sky = [
            SkySample(moment, -30.0, float(altitude))
            for moment, altitude in zip(moments, altitudes, strict=True)
        ]
        candidates.append(_candidate(name, length, sky, is_own=name in ("M 31", "M 81")))
    return candidates, night


def test_a_real_winter_night_is_the_best_of_all_orders() -> None:
    """Seven targets: every order of every set was tried."""
    lengths = {
        "M 31": 2.0,
        "M 45": 0.5,
        "NGC 2244": 2.7,
        "NGC 2403": 1.5,
        "NGC 2903": 1.7,
        "M 81": 1.9,
        "M 101": 0.4,
    }
    candidates, night = _real_candidates(lengths)
    best = 0.0
    held: list[tuple[int, ...]] = [()]
    while held:
        held = [
            (*order, index)
            for order in held
            for index in range(len(candidates))
            if index not in order and _follow((*order, index), candidates, night) is not None
        ]
        best = min([best, *(_follow(order, candidates, night).cost for order in held)])

    found = _follow(best_order(candidates, night), candidates, night)

    assert found.cost <= best + 0.01 * abs(best)


def test_one_target_twice_in_a_row_is_set_up_once() -> None:
    """The two observations are one job on the telescope."""
    first = _candidate("a", 1.0, _sky(60.0, 0.0))
    again = Candidate(
        Job("b", exposures_s=3600.0, floor_deg=20.0, sky=first.job.sky, target_id="a"),
        is_own=True,
        first_setup_s=600.0,
        later_setup_s=300.0,
    )
    candidates = [Candidate(first.job, is_own=True, first_setup_s=600.0, later_setup_s=300.0), again]

    state = _follow([0, 1], candidates, NIGHT)

    assert state.cursor == DUSK + timedelta(hours=2, minutes=10)


def test_a_high_target_after_dawn_is_not_called_down() -> None:
    """Once the dark is over, that is the reason, however high it is."""
    dawn = DUSK + timedelta(hours=6)
    schedule = ObservationSchedule.model_construct(dark_start_at=DUSK, dark_end_at=dawn)
    high, low = _sky(70.0, 0.0), _sky(5.0, 0.0)

    assert _never_starts(high, 20.0, dawn + timedelta(minutes=7), schedule) == ("after_dawn", dawn)
    assert _never_starts(low, 20.0, DUSK, schedule) == ("not_up", DUSK)
