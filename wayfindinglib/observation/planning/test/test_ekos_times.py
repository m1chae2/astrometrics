"""Purpose: Test what the forecast takes from Ekos.

Description: During a night Ekos says when each job starts, and so in which
order. The forecast works out everything else from the pictures still to take:
the ends, a split at a set start, the second stretch and the waits.
"""

from datetime import UTC, datetime, timedelta

import pytest

from wayfindinglib.observation.planning.run_times import Job, run_times

NIGHT = datetime(2027, 1, 15, 2, 0, tzinfo=UTC)


def _at(seconds: float) -> datetime:
    """Give a moment of the night.

    Returns
    -------
    moment : `datetime`
        So many seconds after it began.
    """
    return NIGHT + timedelta(seconds=seconds)


@pytest.mark.parametrize("began", [None, NIGHT], ids=["before it begins", "under way"])
def test_a_set_start_after_five_of_twelve_pictures_keeps_all_twelve(began: datetime | None) -> None:
    """Both stretches show, and the night ends after the second one."""
    start = None if began else NIGHT
    jobs = [
        Job("first", exposures_s=3600.0, setup_s=120.0, target_id="NGC 1499", began=began, ekos_start=start),
        Job("fixed", exposures_s=600.0, setup_s=120.0, timing="START_AT", timing_at=_at(1500.0)),
    ]

    times = run_times(jobs, NIGHT, is_running=True)

    first = times["first"]
    pictures = [(part[1], part[2]) for part in first.parts]
    assert pictures == [(_at(120.0), _at(1380.0)), (_at(2220.0), _at(4560.0))]
    # All the pictures are counted: the two stretches hold the whole hour.
    assert first.own_s == pytest.approx(3600.0)
    assert (times["fixed"].pictures_from, first.end) == (_at(1500.0), _at(4560.0))


def test_ekos_gives_the_start_and_the_order() -> None:
    """The one Ekos starts first is taken first, when it says."""
    jobs = [
        Job("a", exposures_s=60.0, target_id="a", ekos_start=_at(900.0)),
        Job("b", exposures_s=60.0, target_id="b", ekos_start=_at(100.0)),
    ]

    times = run_times(jobs, NIGHT, is_running=True)

    assert (times["b"].start, times["b"].end) == (_at(100.0), _at(160.0))
    assert (times["a"].start, times["a"].end) == (_at(900.0), _at(960.0))


def test_an_ekos_start_breaks_nothing_off() -> None:
    """Ekos expects the first job to be shorter than we do."""
    jobs = [
        Job("first", exposures_s=600.0, target_id="a"),
        Job("next", exposures_s=60.0, target_id="b", ekos_start=_at(500.0)),
    ]

    times = run_times(jobs, NIGHT, is_running=True)

    assert (times["first"].parts, times["first"].end) == ((), _at(600.0))
    assert times["next"].start == _at(600.0)


def test_ekos_order_stands_before_a_set_start_that_is_near() -> None:
    """Ekos takes the one that fits before it, and the set one cuts in."""
    jobs = [
        Job("first", exposures_s=600.0, setup_s=60.0, target_id="a", ekos_start=NIGHT),
        Job("fixed", exposures_s=60.0, setup_s=60.0, target_id="b", timing="START_AT", timing_at=_at(300.0)),
    ]

    times = run_times(jobs, NIGHT, is_running=True)

    assert times["first"].start == NIGHT
    assert times["first"].parts[0][1:] == (_at(60.0), _at(240.0))
    assert times["fixed"].pictures_from == _at(300.0)
