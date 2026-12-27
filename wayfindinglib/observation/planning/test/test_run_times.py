"""Purpose: Test the expected start and end of each target of tonight."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from wayfindinglib.observation.planning.run_times import Job, PastRun, SkySample, night_events, run_times

NOW = datetime(2026, 6, 1, 1, 0, tzinfo=UTC)


def _sky(
    dark_from: float = 0, dawn_at: float = 600, sets_at: float = 600, rises_at: float = 0
) -> list[SkySample]:
    """Make altitudes every 10 minutes, with the times in minutes from now.

    Returns
    -------
    samples : `list` [`SkySample`]
        The Sun is down between `dark_from` and `dawn_at`; the target is up
        from `rises_at` until `sets_at`.
    """
    return [
        SkySample(
            NOW + timedelta(minutes=minute),
            -20.0 if dark_from <= minute < dawn_at else 0.0,
            50.0 if rises_at <= minute < sets_at else 5.0,
        )
        for minute in range(0, 601, 10)
    ]


def _job(key: str, minutes: float, **more: object) -> Job:
    """Make one job that takes some minutes.

    Returns
    -------
    job : `Job`
        With a lowest altitude of 20 degrees.
    """
    values = {"sky": _sky(), **more}
    return Job(key, exposures_s=minutes * 60.0, floor_deg=20.0, **values)


def _minutes(moment: datetime) -> float:
    """Give a time in minutes from now.

    Returns
    -------
    minutes : `float`
        The minutes.
    """
    return (moment - NOW).total_seconds() / 60.0


def test_targets_run_one_after_another_in_order() -> None:
    """Each starts when the one before ends, with its setup time."""
    times = run_times([_job("a", 30), _job("b", 20, setup_s=300.0)], NOW, is_running=False)
    assert [(_minutes(t.start), _minutes(t.end)) for t in times.values()] == [(0, 30), (30, 55)]
    assert all(t.problem_kind is None for t in times.values())


def test_the_first_waits_for_darkness_before_a_session() -> None:
    """Before a session the times count from when it is dark."""
    times = run_times([_job("a", 30, sky=_sky(dark_from=120))], NOW, is_running=False)
    assert _minutes(times["a"].start) == pytest.approx(120)


def test_a_target_that_sets_in_the_middle_is_named() -> None:
    """The next target starts when the telescope gives this one up."""
    times = run_times([_job("a", 60, sky=_sky(sets_at=40)), _job("b", 10)], NOW, is_running=False)
    assert (times["a"].problem_kind, _minutes(times["a"].problem_at)) == ("sets", 40)
    assert _minutes(times["b"].start) == pytest.approx(40)


def test_a_run_outside_full_darkness_is_named_first() -> None:
    """Before dusk ends or after dawn starts, whatever else is wrong."""
    dusk, dawn = NOW + timedelta(minutes=30), NOW + timedelta(minutes=60)
    jobs = [_job("a", 20, sky=_sky(sets_at=10), timing="START_AT", timing_at=NOW), _job("b", 90)]
    times = run_times(jobs, NOW, is_running=False, dark_starts=dusk, dark_ends=dawn)
    assert (times["a"].problem_kind, times["a"].problem_at) == ("before_dark", dusk)
    # Soonest waits for full darkness.
    assert _minutes(times["b"].start) == pytest.approx(30)
    later = run_times([_job("b", 90)], dusk, is_running=False, dark_starts=dusk, dark_ends=dawn)
    assert (later["b"].problem_kind, later["b"].problem_at) == ("after_dawn", dawn)


def test_during_a_session_times_follow_what_is_left() -> None:
    """The one being taken started earlier and ends after what is left."""
    began = NOW - timedelta(minutes=12)
    times = run_times([_job("a", 8, began=began), _job("b", 10)], NOW, is_running=True)
    assert (_minutes(times["a"].start), _minutes(times["a"].end)) == (-12, 8)
    assert _minutes(times["b"].start) == pytest.approx(8)


@pytest.mark.parametrize(
    ("more", "kind"),
    [({"timing": "START_AT", "timing_at": NOW + timedelta(minutes=8)}, "start_time"), ({}, "darkness")],
)
def test_the_one_being_taken_waits_for_its_first_picture(more: dict, kind: str) -> None:
    """The telescope is on it, and the camera is held until the time."""
    began = NOW - timedelta(minutes=4)
    jobs = [_job("a", 20, began=began, awaits_first=True, **more)]

    held = run_times(jobs, NOW, is_running=True, dark_starts=NOW + timedelta(minutes=8))["a"]

    assert (held.wait_kind, _minutes(held.wait_until), _minutes(held.pictures_from)) == (kind, 8, 8)
    assert (_minutes(held.start), _minutes(held.end)) == (-4, 28)
    taken = run_times(
        [_job("a", 20, began=began, **more)], NOW, is_running=True, dark_starts=NOW + timedelta(minutes=8)
    )["a"]
    assert taken.wait_kind is None


def test_a_wait_is_named_only_when_it_is_worth_saying() -> None:
    """Darkness, a low target or a fixed start holds the telescope up."""
    jobs = [_job("a", 30, sky=_sky(dark_from=60)), _job("b", 10, timing="START_AT")]
    jobs[1] = replace(jobs[1], timing_at=NOW + timedelta(minutes=93))
    times = run_times(jobs, NOW, is_running=False)
    assert (times["a"].wait_kind, _minutes(times["a"].wait_until)) == ("darkness", 60)
    assert times["b"].wait_kind is None
    jobs[1] = replace(jobs[1], timing_at=NOW + timedelta(minutes=120))
    late = run_times(jobs, NOW, is_running=False)["b"]
    assert (late.wait_kind, _minutes(late.start)) == ("start_time", 120)


def test_a_fixed_start_the_plan_cannot_keep_is_named() -> None:
    """The target before is not done, or the target is not up then."""
    first = _job("a", 60, target_id="M 81")
    second = _job("b", 10, timing="START_AT", timing_at=NOW + timedelta(minutes=30))
    overlapped = run_times([first, second], NOW, is_running=False)["b"]
    assert (overlapped.problem_kind, overlapped.problem_target) == ("overlaps", "M 81")
    low = _job("c", 10, sky=_sky(rises_at=60), timing="START_AT", timing_at=NOW + timedelta(minutes=30))
    waiting = run_times([low], NOW, is_running=False)["c"]
    assert waiting.problem_kind == "not_up"
    # It comes high enough between the samples at 50 and 60 minutes.
    assert 50 < _minutes(waiting.start) <= 60


def test_finish_by_ends_at_the_time_or_says_when_it_ends() -> None:
    """It starts just early enough, and is late when there is no room."""
    on_time = _job("a", 30, timing="FINISH_BY", timing_at=NOW + timedelta(minutes=120))
    assert _minutes(run_times([on_time], NOW, is_running=False)["a"].end) == pytest.approx(120)
    short = _job("b", 60, timing="FINISH_BY", timing_at=NOW + timedelta(minutes=30))
    late = run_times([short], NOW, is_running=False)["b"]
    assert (late.problem_kind, _minutes(late.problem_at)) == ("late", 60)


def test_soonest_starts_at_full_darkness_and_the_gaps_are_counted() -> None:
    """The first gap counts from full darkness, a later one from the card."""
    dusk = NOW + timedelta(minutes=33, seconds=28)
    jobs = [_job("a", 10), _job("b", 10, timing="START_AT", timing_at=NOW + timedelta(minutes=150))]
    times = run_times(jobs, NOW, is_running=False, dark_starts=dusk)
    assert (times["a"].start, times["a"].problem_kind, times["a"].gap_min) == (dusk, None, None)
    assert times["b"].gap_min == 107


def test_a_rising_target_starts_when_it_comes_high_enough() -> None:
    """Between two samples of the sky, not at the next one."""
    sky = [SkySample(NOW + timedelta(minutes=10 * step), -30.0, 5.0 + 10.0 * step) for step in range(5)]
    times = run_times([_job("a", 10, sky=sky)], NOW, is_running=False)
    assert _minutes(times["a"].start) == pytest.approx(15)


@pytest.mark.parametrize(
    ("start", "end", "kind"),
    [
        (0, 600, "all_night"),
        (1, 300, "until"),
        (300, 599, "from"),
        (100, 300, "between"),
        (None, None, "not_tonight"),
    ],
)
def test_how_a_time_lies_in_the_dark(start: int | None, end: int | None, kind: str) -> None:
    """Within two minutes of an end of the darkness is at that end."""
    from backend.services.data.stellar_service import observable_kind

    def at(minutes: int | None) -> str | None:
        """Write a time of the night as the library does.

        Returns
        -------
        moment : `str` or `None`
            ISO 8601 text.
        """
        return None if minutes is None else (NOW + timedelta(minutes=minutes)).isoformat()

    assert observable_kind(at(start), at(end), NOW, NOW + timedelta(minutes=600)) == kind


def test_the_night_is_a_list_of_events_that_adds_up() -> None:
    """A gap and a setup stand before their target; the darks come last."""
    dusk = NOW + timedelta(minutes=30)
    jobs = [
        _job("a", 10, setup_s=300.0),
        _job("b", 10, setup_s=300.0, timing="START_AT", timing_at=NOW + timedelta(minutes=90)),
    ]
    times = run_times(jobs, NOW, is_running=False, dark_starts=dusk)
    events = night_events(
        ["a", "b"], times, past=[PastRun("done", NOW, NOW, 60.0, 120.0)], darks_s=600.0, darks_left=True
    )
    assert [(e.kind, e.observation_id, e.state) for e in events] == [
        ("setup", "done", "done"),
        ("target", "done", "done"),
        ("setup", "a", "next"),
        ("target", "a", "next"),
        ("gap", None, "next"),
        ("setup", "b", "next"),
        ("target", "b", "next"),
        ("darks", None, "next"),
    ]
    setup, target, gap, next_setup = events[2:6]
    assert (setup.start, setup.duration_s, target.start) == (dusk - timedelta(minutes=5), 300.0, dusk)
    assert gap.start == target.end
    assert (gap.end, gap.duration_s) == (next_setup.start, (next_setup.start - target.end).total_seconds())


def test_the_dark_left_after_the_last_target_is_an_event() -> None:
    """With nothing planned it is the whole night; under five minutes none."""
    dusk, dawn = NOW + timedelta(minutes=30), NOW + timedelta(minutes=600)
    [whole] = night_events([], {}, now=NOW, dark_starts=dusk, dark_ends=dawn)
    assert (whole.kind, whole.start, whole.end, whole.duration_s) == ("dark", dusk, dawn, 570 * 60.0)
    times = run_times([_job("a", 60)], NOW, is_running=False, dark_starts=dusk)
    events = night_events(["a"], times, darks_s=60.0, now=NOW, dark_starts=dusk, dark_ends=dawn)
    assert [e.kind for e in events] == ["target", "dark", "darks"]
    assert events[1].start == times["a"].end
    assert not night_events([], {}, now=dawn - timedelta(minutes=4), dark_starts=dusk, dark_ends=dawn)


def test_the_first_picture_is_at_dusk_or_the_set_time() -> None:
    """The move comes before it, and no gap lies on it."""
    dusk, dawn = NOW + timedelta(minutes=60), NOW + timedelta(minutes=600)
    jobs = [
        _job("a", 30, setup_s=600.0),
        _job("b", 20, setup_s=300.0, timing="START_AT", timing_at=NOW + timedelta(minutes=200)),
    ]

    times = run_times(jobs, NOW, is_running=False, dark_starts=dusk, dark_ends=dawn)

    assert [_minutes(times[key].pictures_from) for key in "ab"] == [60, 200]
    assert [_minutes(times[key].start) for key in "ab"] == [50, 195]
    assert [times[key].problem_kind for key in "ab"] == [None, None]
    assert (times["a"].gap_min, times["b"].gap_min) == (None, 105)


def test_a_set_start_that_has_passed_is_no_reason_for_before_dark() -> None:
    """Only when the pictures are really taken counts."""
    dusk, dawn = NOW - timedelta(minutes=60), NOW + timedelta(minutes=600)
    passed = _job("a", 30, timing="START_AT", timing_at=dusk - timedelta(minutes=90))

    times = run_times([passed], NOW, is_running=False, dark_starts=dusk, dark_ends=dawn)

    assert times["a"].problem_kind is None


@pytest.mark.parametrize(
    ("values", "start_min", "why"),
    [
        ({"sky": _sky(dark_from=200)}, 195, "darkness"),
        ({"sky": _sky(rises_at=200)}, 200, "altitude"),
        ({"timing": "START_AT", "timing_at": NOW + timedelta(minutes=200)}, 195, "start_time"),
    ],
)
def test_a_session_that_waits_shows_the_wait_and_then_the_setup(
    values: dict[str, object], start_min: int, why: str
) -> None:
    """For dusk, a low target or a set time: a gap, not a setup under way."""
    dusk = NOW + timedelta(minutes=200) if why == "darkness" else NOW
    job = _job("a", 30, setup_s=300.0, **values)

    times = run_times([job], NOW, is_running=True, dark_starts=dusk, dark_ends=NOW + timedelta(hours=10))
    events = night_events(["a"], times, running_id="a", step="Waiting", is_running=True, now=NOW)

    start = times["a"].start
    assert abs(start - (NOW + timedelta(minutes=start_min))) < timedelta(minutes=10)
    assert (times["a"].wait_kind, times["a"].wait_until) == (why, start)
    assert times["a"].pictures_from == start + timedelta(seconds=300)
    assert [(event.kind, event.state, event.step) for event in events] == [
        ("gap", "running", None),
        ("setup", "next", None),
        ("target", "next", None),
    ]


def _waiting_and_later(**first: object) -> list[Job]:
    """Make "a", which rises at minute 60, before "b", which is up.

    Returns
    -------
    jobs : `list` [`Job`]
        In the plan's order.
    """
    return [
        _job("a", 30, sky=_sky(rises_at=60), target_id="a", setup_s=300.0, **first),
        _job("b", 120, target_id="b", setup_s=300.0),
    ]


def test_a_later_target_is_taken_while_an_earlier_one_waits() -> None:
    """It is broken off when the earlier one comes up, and goes on after it."""
    times = run_times(_waiting_and_later(), NOW, is_running=True)

    risen = _minutes(times["a"].start)
    assert 50 <= risen <= 60
    assert _minutes(times["b"].start) == 0
    # Its own 120 minutes, "a" in between, and a second setup.
    assert _minutes(times["b"].end) == pytest.approx(5 + 120 + 35 + 5)
    assert times["b"].own_s == pytest.approx(120 * 60)
    assert times["a"].gap_min is None
    assert times["a"].wait_kind is None
    events = night_events(["b", "a"], times, now=NOW)
    taken = [e for e in events if e.kind == "target"]
    assert [e.observation_id for e in taken] == ["b", "a", "b"]
    assert sum(e.duration_s for e in taken if e.observation_id == "b") == pytest.approx(120 * 60)


def test_a_later_target_that_gains_ten_minutes_or_less_waits_its_turn() -> None:
    """The telescope's scheduler holds to the order then."""
    jobs = [
        _job("a", 30, sky=_sky(rises_at=10), target_id="a"),
        _job("b", 30, target_id="b"),
    ]
    times = run_times(jobs, NOW, is_running=True)
    assert _minutes(times["a"].start) < _minutes(times["b"].start)


@pytest.mark.parametrize("reason", ["dusk", "start_time", "altitude"])
def test_a_wait_ends_at_the_same_time_an_hour_later(reason: str) -> None:
    """The wait counts down; the clock time it names stays."""
    more: dict[str, object] = {}
    dark = {}
    if reason == "dusk":
        dark = {"dark_starts": NOW + timedelta(minutes=90), "dark_ends": NOW + timedelta(hours=9)}
    elif reason == "start_time":
        more = {"timing": "START_AT", "timing_at": NOW + timedelta(minutes=90)}
    else:
        more = {"sky": _sky(rises_at=90)}
    jobs = [_job("a", 30, **more)]
    found = {
        run_times(jobs, NOW + timedelta(minutes=minute), is_running=False, **dark)["a"].start
        for minute in range(0, 61, 5)
    }
    assert len(found) == 1


def test_a_timed_job_within_ten_minutes_is_taken_as_soon_as_the_telescope_is_free() -> None:
    """Ekos 3.8.6 did so: it takes it early and holds the pictures.

    A night of 2026-12-25: the first target ended, the next had its first
    picture 16 minutes later with 9 of them for the setup, and Ekos took it
    before the third, which could have started at once.
    """
    first = _job("NGC 891", 7, target_id="NGC 891")
    timed = _job(
        "M 1",
        6,
        target_id="M 1",
        setup_s=540.0,
        timing="START_AT",
        timing_at=NOW + timedelta(minutes=23),
    )
    last = _job("NGC 1499", 20, target_id="NGC 1499", setup_s=300.0)

    times = run_times([first, timed, last], NOW, is_running=True)

    assert (_minutes(times["M 1"].start), _minutes(times["M 1"].pictures_from)) == (7, 23)
    assert _minutes(times["M 1"].end) == 29
    assert _minutes(times["NGC 1499"].start) == 29
    assert times["NGC 1499"].own_s is None


def test_a_timed_job_further_off_lets_another_run_and_breaks_it_off_at_its_time() -> None:
    """One without a time fills the wait, wherever it is in the plan."""
    start = NOW + timedelta(minutes=40)
    timed = _job("a", 10, target_id="a", setup_s=300.0, timing="START_AT", timing_at=start)
    filler = _job("b", 60, target_id="b", setup_s=300.0)

    times = run_times([filler, timed], NOW, is_running=True)

    assert (_minutes(times["b"].start), _minutes(times["a"].start)) == (0, 35)
    assert _minutes(times["a"].pictures_from) == 40
    assert times["b"].own_s == pytest.approx(60 * 60)
    assert _minutes(times["b"].end) == 85


def test_a_running_job_is_broken_off_by_a_timed_one_that_is_nearly_due() -> None:
    """The night of 2026-12-26: its end counts the other and a second setup.

    The timed job's setup begins six minutes on. Ekos breaks the running one
    off then, takes the other, and sets the first up again.
    """
    running = _job("b", 12, target_id="b", began=NOW)
    timed = _job(
        "a", 3, target_id="a", setup_s=300.0, timing="START_AT", timing_at=NOW + timedelta(minutes=11)
    )

    times = run_times([running, timed], NOW, is_running=True)

    assert (_minutes(times["a"].start), _minutes(times["a"].pictures_from), _minutes(times["a"].end)) == (
        6,
        11,
        14,
    )
    assert _minutes(times["b"].end) == pytest.approx(14 + 5 + 6)
    assert times["b"].own_s == pytest.approx(12 * 60)
    # The timed one starts as set, and both say that it cuts into the other.
    assert (times["a"].problem_kind, times["a"].problem_target) == ("overlaps", "b")
    assert (times["b"].problem_kind, times["b"].problem_target) == ("overlaps", "a")
    events = night_events(["b", "a"], times, running_id="b", step="imaging", is_running=True, now=NOW)
    shown = [
        (event.observation_id, _minutes(event.start), _minutes(event.end))
        for event in events
        if event.kind == "target"
    ]
    assert shown == [("b", 0, 6), ("a", 11, 14), ("b", 19, 25)]
