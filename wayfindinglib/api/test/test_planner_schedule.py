"""Purpose: Test ``planner.schedules.arrange`` on a stored plan.

Description: A stored plan and a stand-in library, at an example site. The
order itself is tested with ``analytics.night_schedule``. Also what becomes of
a suggestion it put in: taken out unchanged it is a suggestion again, and what
you added, changed or ran stays planned. Either way it keeps what it was
suggested for.
"""

import time
from datetime import UTC, datetime, timedelta

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Target
from astrometricslib.exceptions import ConflictError
from wayfindinglib import DitherConfig, Framing, Observation, ObservationSchedule, ObservationTiming
from wayfindinglib.api.test.test_planner_observations import (
    AFTERNOON,
    NEXT_DAY,
    NIGHT,
    Night,
    night,
    row,
)
from wayfindinglib.drivers.butler import PlanRecords
from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.stored_plan import StoredObservation, SuggestionRecord
from wayfindinglib.observation.planning import night_scheduling
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.remaining_time import TelescopeNight
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, SETUP

__all__ = ["night"]


@pytest.fixture
def placed(night: Night, monkeypatch: pytest.MonkeyPatch) -> Night:
    """Give each target a place in the sky that is up in the night.

    Returns
    -------
    night : `Night`
        The planner.
    """
    positions = {"M 106": (10.0, 80.0), "M 57": (350.0, 40.0)}

    def library_target(_astrometrics: object, target_id: str) -> Target:
        """Give the target with its position.

        Returns
        -------
        target : `Target`
            The target.
        """
        ra_deg, dec_deg = positions[target_id]
        return Target(id=target_id, sky=SkyCoord(ra_deg, dec_deg, unit="deg"))

    monkeypatch.setattr(night_scheduling, "library_target", library_target)
    return night


def test_a_schedule_is_built_then_sorting_it_changes_nothing(placed: Night) -> None:
    """The user's planned observations are taken, each once."""
    made = [placed.plan("M 57", count=5), placed.plan("M 106", count=5)]

    schedule = placed.planner.schedules.arrange(night=NIGHT)

    assert sorted(item.id for item in schedule.observations) == sorted(item.id for item in made)
    assert all(item.plan.exposures[0].count == 5 for item in schedule.observations)
    again = placed.planner.schedules.arrange(schedule)
    assert (again.revision, [item.id for item in again.observations]) == (
        schedule.revision,
        [item.id for item in schedule.observations],
    )


def test_sorting_keeps_what_does_not_fit_at_the_end(placed: Night) -> None:
    """Nothing is removed."""
    too_long = placed.plan("M 106", count=1000)
    short = placed.plan("M 57", count=5)
    schedule = placed.planner.schedules.create(NIGHT, [too_long, short])

    schedule = placed.planner.schedules.arrange(schedule)

    assert [item.id for item in schedule.observations] == [short.id, too_long.id]
    assert schedule.revision == 1


def test_with_nothing_to_take_the_schedule_is_empty(placed: Night) -> None:
    """No observation is made up."""
    assert placed.planner.schedules.arrange(night=NIGHT).observations == []


def test_a_running_session_is_not_reordered(placed: Night) -> None:
    """The telescope was given its order."""
    placed.planner._context.telescope_night = lambda: TelescopeNight(NIGHT, {"M 57": (5, 1)}, "M 57")

    with pytest.raises(ConflictError):
        placed.planner.schedules.arrange(night=NIGHT)


def test_a_plan_without_exposures_is_never_taken(placed: Night) -> None:
    """There is nothing to take."""
    placed.planner.observations.create(placed.target(), [])
    placed.planner.observations.create(placed.target("M 57"), [row(5)])

    schedule = placed.planner.schedules.arrange(night=NIGHT)

    assert [item.target_id for item in schedule.observations] == ["M 57"]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="The time zone cannot be changed on Windows.")
@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo", "America/Denver"])
def test_the_night_is_that_of_the_telescope_in_any_time_zone(
    placed: Night, monkeypatch: pytest.MonkeyPatch, zone: str
) -> None:
    """The clock of this computer does not move the night."""
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        dark = night_scheduling._night_of(placed.planner._context, NIGHT)
    finally:
        monkeypatch.undo()
        time.tzset()

    # The example site is in America: the night of the date ends the next day.
    assert dark.dark_starts is not None and dark.dark_ends is not None
    assert dark.dark_ends - dark.dark_starts > timedelta(hours=8)
    assert dark.starts < dark.dark_starts
    assert f"{dark.dark_ends:%m-%d}" == "10-25"


# -- A suggestion that is taken out again ------------------------------------

REASON = "An hour helps."


def offer(night: Night, *names: str) -> list[Observation]:
    """Store one suggestion for each target, as `suggest` does.

    Returns
    -------
    observations : `list` [`Observation`]
        The suggestions, in the order named.
    """
    record = SuggestionRecord(reason=REASON, confidence="estimate", noise_reduction_per_hour=0.2)
    made = [
        StoredObservation(
            id=f"suggested {name}",
            target_id=name,
            configuration_id=SETUP,
            state="suggested",
            plan=ObservationPlan(exposures=[row(5)]),
            suggestion=record,
            created_at=AFTERNOON,
        )
        for name in names
    ]

    def add(records: PlanRecords) -> None:
        """Store them."""
        records.observations.update({item.id: item for item in made})

    night.butler.change_plan(add)
    return [night.planner.observations.get(item.id) for item in made]


def take_out(night: Night, schedule: ObservationSchedule) -> None:
    """Empty a schedule, at its stored revision."""
    night.planner.schedules.update(night.planner.schedules.get(schedule.night), observations=[])


def test_taken_out_unchanged_it_is_a_suggestion_again(placed: Night) -> None:
    """It keeps its id, its reason and its exposures, and has no night."""
    offered = offer(placed, "M 57", "M 106")
    schedule = placed.planner.schedules.arrange(night=NIGHT)
    assert [item.status for item in schedule.observations] == ["planned"] * 2

    kept, left = schedule.observations
    placed.planner.schedules.update(schedule, observations=[kept])
    back = placed.again(left)
    assert (back.status, back.night, back.reason) == ("suggested", None, REASON)
    assert back.plan == next(item.plan for item in offered if item.id == left.id)
    assert back.revision > left.revision
    assert placed.again(kept).status == "planned"


def test_emptying_or_deleting_the_schedule_gives_them_back(placed: Night) -> None:
    """Also after they were put in and taken out before."""
    offer(placed, "M 57", "M 106")
    take_out(placed, placed.planner.schedules.arrange(night=NIGHT))
    assert [item.status for item in placed.planner.observations.query()] == ["suggested"] * 2

    again = placed.planner.schedules.arrange(night=NIGHT)
    assert [item.status for item in again.observations] == ["planned"] * 2
    placed.planner.schedules.delete(placed.planner.schedules.get(NIGHT))
    assert [item.status for item in placed.planner.observations.query()] == ["suggested"] * 2


@pytest.mark.parametrize(
    "changes",
    [
        {"exposures": [row(8)]},
        {"timing": ObservationTiming.FINISH_BY, "timing_at": NIGHT_START + timedelta(hours=3)},
        {"framing": Framing(center_ra_deg=10.0, center_dec_deg=80.0)},
        {"dither": DitherConfig(enabled=True, every_n_frames=2)},
        {"minimum_altitude_deg": 25.0},
        {"notes": "Try the other side."},
        {"status": "planned"},
    ],
    ids=["exposures", "timing", "framing", "dither", "altitude", "note", "kept"],
)
def test_one_you_changed_stays_planned(placed: Night, changes: dict) -> None:
    """Your change is not thrown away by the next refresh."""
    offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)
    changed = placed.planner.observations.update(schedule.observations[0], **changes)

    take_out(placed, schedule)

    left = placed.again(changed)
    assert (left.status, left.night, left.suggestion.reason) == ("planned", None, REASON)


def test_saving_the_same_values_is_no_change(placed: Night) -> None:
    """The editor may send what is there already."""
    offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)
    one = schedule.observations[0]
    placed.planner.observations.update(one, exposures=one.plan.exposures, notes="")

    take_out(placed, schedule)

    assert placed.again(one).status == "suggested"


def test_a_note_written_on_the_suggestion_keeps_it_planned(placed: Night) -> None:
    """The note is yours, also from before Auto schedule."""
    [one] = offer(placed, "M 57")
    placed.planner.observations.update(one, notes="Only with a dark sky.")

    take_out(placed, placed.planner.schedules.arrange(night=NIGHT))

    assert placed.again(one).status == "planned"


def test_one_you_added_yourself_stays_planned(placed: Night) -> None:
    """Add, on the row, is your choice, not the app's."""
    one, two = offer(placed, "M 57", "M 106")
    schedule = placed.planner.schedules.create(NIGHT, [one])
    placed.planner.schedules.update(schedule, observations=[*schedule.observations, two])
    # Sorting them afterwards does not make them the app's choice.
    placed.planner.schedules.arrange(night=NIGHT)

    take_out(placed, schedule)

    assert [placed.again(item).status for item in (one, two)] == ["planned", "planned"]


def test_one_you_accepted_first_stays_planned(placed: Night) -> None:
    """Accepted on the sky map, then picked by Auto schedule."""
    [one] = offer(placed, "M 57")
    placed.planner.observations.update(one, status="planned")

    take_out(placed, placed.planner.schedules.arrange(night=NIGHT))

    assert placed.again(one).status == "planned"


def test_your_own_plan_never_becomes_a_suggestion(placed: Night) -> None:
    """Auto schedule takes it, and taking it out leaves it yours."""
    own = placed.plan("M 57", count=5)

    take_out(placed, placed.planner.schedules.arrange(night=NIGHT))

    left = placed.again(own)
    assert (left.status, left.suggestion) == ("planned", None)


def test_a_record_from_before_stays_planned(placed: Night) -> None:
    """Nothing says who put it in, so it is left as yours."""
    [one] = offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)

    def forget(records: PlanRecords) -> None:
        """Store it as the older app did."""
        old = records.observations[one.id].model_dump(exclude={"placed_by_app"})
        records.observations[one.id] = StoredObservation.model_validate(old)

    placed.butler.change_plan(forget)
    take_out(placed, schedule)

    left = placed.again(one)
    assert (left.status, left.suggestion.reason) == ("planned", REASON)


@pytest.mark.parametrize(
    ("ran", "status"),
    [
        ({"skipped_at": datetime(2026, 10, 24, 23, 0, tzinfo=UTC)}, "planned"),
        ({"telescope_rows": {0: 2}, "telescope_send": "20261024T220000_1"}, "planned"),
        ({"telescope_send": "20261024T220000_1"}, "suggested"),
    ],
    ids=["next target", "pictures on the telescope", "sent but not begun"],
)
def test_only_one_that_never_ran_goes_back(placed: Night, ran: dict, status: str) -> None:
    """One that was begun stays planned."""
    [one] = offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)

    def mark(records: PlanRecords) -> None:
        """Store what happened to it."""
        stored = records.observations[one.id]
        for name, value in ran.items():
            setattr(stored, name, value)

    placed.butler.change_plan(mark)
    take_out(placed, schedule)

    assert placed.again(one).status == status


def test_one_the_app_stopped_stays_planned(placed: Night) -> None:
    """A run that took nothing still was a run."""
    [one] = offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)
    placed.store_run(one, 0, 2, stop_reason="Stopped by you.")

    take_out(placed, schedule)

    assert placed.again(one).status == "planned"


def test_one_with_pictures_cannot_be_taken_out(placed: Night) -> None:
    """So it never goes back."""
    [one] = offer(placed, "M 57")
    schedule = placed.planner.schedules.arrange(night=NIGHT)
    placed.take("M 57", 0, 1)
    placed.now = NEXT_DAY

    with pytest.raises(ConflictError):
        take_out(placed, schedule)

    assert placed.again(one).status == "incomplete"


def test_the_end_of_a_night_changes_nothing_by_itself(placed: Night) -> None:
    """Only taking it out does."""
    [one] = offer(placed, "M 57")
    placed.planner.schedules.arrange(night=NIGHT)
    placed.now = NEXT_DAY

    left = placed.again(one)
    assert (left.status, left.night, left.suggestion.reason) == ("incomplete", NIGHT, REASON)


def test_the_suggestion_stays_on_it_for_good(placed: Night) -> None:
    """It always says where it came from.

    Queued, changed, taken out, running and complete. One you make for the
    same target says nothing of the kind.
    """
    [one] = offer(placed, "M 57")

    def reason() -> str:
        """Read what the observation was suggested for.

        Returns
        -------
        reason : `str`
            The stored reason.
        """
        return placed.again(one).suggestion.reason

    schedule = placed.planner.schedules.arrange(night=NIGHT)
    assert reason() == REASON
    take_out(placed, schedule)
    assert reason() == REASON
    placed.planner.schedules.arrange(night=NIGHT)
    placed.planner.observations.update(placed.again(one), exposures=[row(3)], notes="Shorter.")
    assert reason() == REASON
    own = placed.plan("M 57", count=3)
    assert own.suggestion is None

    placed.take("M 57", 0, 1)
    placed.now = NIGHT_START + timedelta(minutes=3)
    assert (placed.again(one).status, reason()) == ("running", REASON)
    placed.take("M 57", 2)
    placed.now = NEXT_DAY
    assert (placed.again(one).status, reason()) == ("complete", REASON)
    assert placed.again(own).suggestion is None


@pytest.mark.parametrize(
    ("now", "is_dark_now"),
    [
        (datetime(2026, 12, 31, 20, 35, tzinfo=UTC), True),
        (datetime(2026, 12, 31, 22, 30, tzinfo=UTC), False),
    ],
    ids=["before dawn: this night", "after dawn: the next night"],
)
def test_beyond_the_polar_circle_dusk_and_dawn_are_of_one_night(
    night: Night, now: datetime, is_dark_now: bool
) -> None:
    """With no sunset, the dark shown starts before it ends."""
    night.butler.config.update_config({
        "Observatory.Location": {"latitude": "70.0", "longitude": "135.0", "elevation": "0"}
    })
    night.now = now
    tonight = current_night(now)
    night.planner.schedules.create(tonight, [night.plan()])

    shown = night.planner.schedules.get(tonight)

    assert shown.sunset_at is None
    assert shown.dark_start_at < shown.dark_end_at
    assert shown.dark_end_at - shown.dark_start_at < timedelta(days=1)
    assert now < shown.dark_end_at
    assert (shown.dark_start_at <= now) is is_dark_now
