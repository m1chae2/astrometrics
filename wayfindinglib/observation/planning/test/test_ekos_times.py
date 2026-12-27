"""Purpose: Test what the forecast of a running night does with a set start.

Description: During a night Ekos says which job it is on. Its predicted starts
of the jobs that wait are not used: on real nights they moved by a minute for
each minute a calibration took. The forecast works out the starts and ends
from the pictures still to take, splits a target at a set start, and says on
both targets that they conflict.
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


def _hour(began: datetime | None = None, **facts: object) -> Job:
    """Make a target with an hour of pictures and two minutes of setup.

    Returns
    -------
    job : `Job`
        The job.
    """
    return Job(
        "first", exposures_s=3600.0, setup_s=120.0, target_id="M 81", began=began, is_current=True, **facts
    )


def _set_start(seconds: float, *, timing: str = "START_AT") -> Job:
    """Make a target of ten minutes, to begin its pictures at a moment.

    Returns
    -------
    job : `Job`
        The job.
    """
    return Job("fixed", 600.0, 120.0, target_id="M 1", timing=timing, timing_at=_at(seconds))


@pytest.mark.parametrize("began", [None, NIGHT], ids=["before it begins", "under way"])
def test_a_set_start_part_way_through_keeps_every_picture(began: datetime | None) -> None:
    """Both stretches show, and both targets say they conflict."""
    times = run_times([_hour(began), _set_start(1500.0)], NIGHT, is_running=True)

    first, fixed = times["first"], times["fixed"]
    pictures = [(part[1], part[2]) for part in first.parts]
    assert pictures == [(_at(120.0), _at(1380.0)), (_at(2220.0), _at(4560.0))]
    # All the pictures are counted: the two stretches hold the whole hour.
    assert first.own_s == pytest.approx(3600.0)
    assert (fixed.pictures_from, first.end) == (_at(1500.0), _at(4560.0))
    assert (first.problem_kind, first.problem_target) == ("overlaps", "M 1")
    assert (fixed.problem_kind, fixed.problem_target) == ("overlaps", "M 81")


@pytest.mark.parametrize(
    "other",
    [_set_start(1500.0, timing="SOONEST"), _set_start(9000.0)],
    ids=["changed to Soonest", "set after it"],
)
def test_no_conflict_without_a_set_start_inside(other: Job) -> None:
    """Nothing is marked, and nothing is split."""
    times = run_times([_hour(), other], NIGHT, is_running=False)

    assert [(time.problem_kind, time.parts) for time in times.values()] == [(None, ()), (None, ())]


def test_the_conflict_stays_while_the_set_one_is_taken() -> None:
    """The one it cut still waits for the rest of its pictures."""
    fixed = Job("fixed", 600.0, target_id="M 1", began=NIGHT, timing="START_AT", timing_at=_at(0.0))
    cut = Job("first", 1800.0, 120.0, target_id="M 81", was_cut=True)

    times = run_times([cut, fixed], _at(60.0), is_running=True)

    assert (times["first"].problem_kind, times["first"].problem_target) == ("overlaps", "M 1")
    assert (times["fixed"].problem_kind, times["fixed"].problem_target) == ("overlaps", "M 81")
    # Once it is done, nothing is in the way any more.
    after = run_times([cut], _at(900.0), is_running=True)
    assert after["first"].problem_kind is None


def test_only_the_target_really_cut_is_named() -> None:
    """One before it, done by then, is no part of the conflict."""
    short = Job("short", 300.0, 120.0, target_id="M 82", is_current=True)
    long = Job("long", 3600.0, 120.0, target_id="M 81")

    times = run_times([short, long, _set_start(1500.0)], NIGHT, is_running=True)

    assert times["short"].problem_kind is None
    assert times["fixed"].problem_target == "M 81"


def test_the_one_ekos_is_on_goes_first_before_a_set_start_that_is_near() -> None:
    """The set one then cuts in."""
    times = run_times([_hour(), _set_start(300.0)], NIGHT, is_running=True)

    assert times["first"].start == NIGHT
    assert times["fixed"].pictures_from == _at(300.0)


def test_a_waiting_job_follows_the_one_before_with_no_gap() -> None:
    """A gap says that something is waited for."""
    jobs = [_hour(NIGHT), Job("next", 60.0, 120.0, target_id="M 82")]

    later = run_times(jobs, NIGHT, is_running=True)["next"]

    assert (later.start, later.gap_min, later.wait_kind) == (_at(3720.0), None, None)


def test_a_setup_that_takes_longer_moves_the_end_with_the_clock() -> None:
    """The time left then stays the same: it does not jump."""
    job = Job("first", 600.0, 0.0, target_id="M 81", began=NIGHT, awaits_first=True)

    left = [
        run_times([job], _at(seconds), is_running=True)["first"].end - _at(seconds)
        for seconds in (600, 661, 725)
    ]

    assert left == [timedelta(seconds=600)] * 3


def test_the_move_to_a_set_start_begins_with_the_reserve_to_spare() -> None:
    """The pictures still begin at the set time."""
    job = Job(
        "fixed", 600.0, 300.0, target_id="M 1", timing="START_AT", timing_at=_at(3600.0), reserve_s=60.0
    )

    time = run_times([job], NIGHT, is_running=True)["fixed"]

    assert (time.start, time.pictures_from, time.end) == (_at(3240.0), _at(3600.0), _at(4200.0))
    # A set time that has passed adds no wait.
    late = run_times([job], _at(3600.0), is_running=True)["fixed"]
    assert late.pictures_from == _at(3900.0)
