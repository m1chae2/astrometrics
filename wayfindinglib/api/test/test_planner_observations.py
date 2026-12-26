"""Purpose: Test ``planner.observations`` and ``planner.schedules``.

Description: Runs the planner on a stored plan in a temporary folder and a
stand-in library that holds frames in memory. The tests follow a night: plan
targets, put them in the night's schedule, let frames arrive, and read what
each observation got. They also check what is refused: a second schedule for a
night, a changed plan after the first picture, a stale copy.
"""

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration, Target
from astrometricslib.exceptions import ConfigurationError, ConflictError, InvalidArgumentError, NotFoundError
from wayfindinglib import (
    ChecklistItem,
    DitherConfig,
    ExposureRequest,
    Framing,
    Observation,
    ObservationTiming,
)
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler, PlanRecords
from wayfindinglib.models.planning.observation import ObservationPlan
from wayfindinglib.models.planning.stored_plan import ObservationRun, StoredObservation, SuggestionRecord
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.shared.observation_reading import (
    ObservationReader,
    current_night,
    record_captured_observations,
)
from wayfindinglib.shared.remaining_time import TelescopeNight
from wayfindinglib.shared.session_memory import SessionMemory
from wayfindinglib.shared.test.frame_library_helpers import NIGHT_START, SETUP, FakeLibrary, make_frame
from wayfindinglib.test.camera_profile_support import use_camera_profile

NIGHT = "2026-10-24"
"""The observing night of `NIGHT_START`."""

AFTERNOON = NIGHT_START - timedelta(hours=5)
"""When the tests plan the night."""

NEXT_DAY = NIGHT_START + timedelta(hours=30)
"""A time when the night is over."""


class Night:
    """A planner, its library, and a clock the test can move."""

    def __init__(self, butler: DiskButler, monkeypatch: pytest.MonkeyPatch) -> None:
        """Build the planner over an empty library."""
        self.butler = butler
        self.library = FakeLibrary({"M 106": [], "M 57": []})
        self.planner = Planner(butler=butler, astrometrics=self.library)
        self.now = AFTERNOON
        monkeypatch.setattr(planning_context, "utc_now", lambda: self.now)

    def target(self, name: str = "M 106") -> Target:
        """Read a target.

        Returns
        -------
        target : `Target`
            The target.
        """
        return self.library.targets.get(name)

    def plan(self, name: str = "M 106", count: int = 20) -> Observation:
        """Plan luminance exposures of 60 s for a target.

        Returns
        -------
        observation : `Observation`
            The planned observation.
        """
        return self.planner.observations.create(self.target(name), [row(count)])

    def take(self, name: str, *minutes: int, **changes: object) -> None:
        """Let frames of a target arrive in the library."""
        self.library.frames_by_target[name] += [
            make_frame(minute, target_id=name, **changes) for minute in minutes
        ]

    def again(self, observation: Observation) -> Observation:
        """Read an observation again.

        Returns
        -------
        observation : `Observation`
            The observation as it is now.
        """
        return self.planner.observations.get(observation.id)

    def record_frames(self, *names: str) -> list[str]:
        """Do what a download does after new frames came in.

        Returns
        -------
        observation_ids : `list` [`str`]
            What it wrote.
        """
        return record_captured_observations(self.butler, self.library, names, self.now)

    def store_run(
        self, observation: Observation, first_minute: int, last_minute: int, **changes: object
    ) -> None:
        """Store that the app took an observation."""
        values = {
            "started_at": NIGHT_START + timedelta(minutes=first_minute),
            "ended_at": NIGHT_START + timedelta(minutes=last_minute),
            "is_open": False,
            "process_id": 1,
        }

        def add(records: PlanRecords) -> None:
            """Add the run."""
            records.observations[observation.id].runs.append(ObservationRun(**{**values, **changes}))

        self.butler.change_plan(add)


def row(count: int = 20, **changes: object) -> ExposureRequest:
    """Build a row of luminance exposures.

    Returns
    -------
    row : `ExposureRequest`
        The row.
    """
    values = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": 60.0, "count": count}
    return ExposureRequest(**{**values, **changes})


@pytest.fixture
def night(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> Night:
    """Build a planner over an isolated database.

    Returns
    -------
    night : `Night`
        The planner, the library and the clock.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({
        "Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")},
        "Observatory.Location": {"latitude": "39.7392", "longitude": "-104.9903", "elevation": "1600"},
    })
    return Night(DiskButler(app_config=config), monkeypatch)


def test_the_worked_example_shares_the_frames_between_two_visits(night: Night) -> None:
    """M 106, M 57, M 106 again: 20 frames fill the first, 12 the second."""
    visits = [night.plan(), night.plan("M 57", 5), night.plan()]
    schedule = night.planner.schedules.create(NIGHT, visits)
    assert [item.target_id for item in schedule.observations] == ["M 106", "M 57", "M 106"]
    assert [item.status for item in schedule.observations] == ["planned"] * 3

    night.take("M 106", *range(20), *range(60, 72))
    night.take("M 57", *range(30, 35))
    night.now = NIGHT_START + timedelta(minutes=75)
    tonight = night.planner.schedules.get(schedule.night)
    assert [item.status for item in tonight.observations] == ["complete", "complete", "running"]
    assert tonight.status == "running"

    night.now = NEXT_DAY
    first, between, second = night.planner.schedules.query(night=NIGHT)[0].observations
    assert (first.status, first.captured.frame_count, first.captured.planned_fraction) == (
        "complete",
        20,
        1.0,
    )
    assert (between.status, between.captured.frame_count) == ("complete", 5)
    assert (second.status, second.captured.frame_count) == ("incomplete", 12)
    assert second.captured.planned_fraction == pytest.approx(0.6)
    assert second.reason == "The night ended after 12 of 20 exposures."
    assert len(second.frames) == 12
    assert night.planner.schedules.get(schedule.night).status == "incomplete"


def test_frames_the_app_took_go_to_the_visit_that_ran(night: Night) -> None:
    """The second visit ran, so its frames do not fill the first."""
    first, second = night.plan(), night.plan()
    night.planner.schedules.create(NIGHT, [first, second])
    night.store_run(first, 0, 5, stop_reason="Stopped by you.")
    night.store_run(second, 60, 65)
    night.take("M 106", 1, 2, 61, 62, 63)
    night.now = NIGHT_START + timedelta(hours=3)

    first, second = night.again(first), night.again(second)
    assert (first.captured.frame_count, second.captured.frame_count) == (2, 3)
    assert first.status == "incomplete"
    assert first.reason == "Stopped by you. 2 of 20 exposures were taken."


def test_a_failed_capture_is_not_complete(night: Night) -> None:
    """The status comes from the frames, not from the end of the run."""
    observation = night.plan(count=5)
    night.planner.schedules.create(NIGHT, [observation])
    night.store_run(observation, 0, 3, frames_taken=[2], stop_reason="Camera offline.")
    night.now = NIGHT_START + timedelta(minutes=30)

    observation = night.again(observation)
    assert observation.status == "incomplete"
    assert observation.reason == "Camera offline. 2 of 5 exposures were taken."


def test_frames_on_the_telescope_computer_are_named_in_the_reason(night: Night) -> None:
    """The app took all of them, and the download has not run yet."""
    observation = night.plan(count=5)
    night.planner.schedules.create(NIGHT, [observation])
    night.store_run(observation, 0, 5, frames_taken=[5])
    night.now = NIGHT_START + timedelta(minutes=30)

    observation = night.again(observation)
    assert observation.status == "planned"
    assert observation.reason == (
        "Waiting for download. The app took 5 pictures that are not in the library yet."
    )
    with pytest.raises(ConflictError, match="has pictures"):
        night.planner.observations.update(observation, exposures=[row(9)])


def test_a_frame_set_aside_leaves_the_observation_incomplete(night: Night) -> None:
    """It still counts as taken, but not as kept."""
    first, second = night.plan(count=3), night.plan(count=3)
    night.planner.schedules.create(NIGHT, [first, second])
    night.take("M 106", 0, 2, 60, 61, 62)
    night.take("M 106", 1, excluded=True)
    night.now = NEXT_DAY

    first, second = night.again(first), night.again(second)
    assert (first.captured.frame_count, first.captured.frames_excluded, first.captured.exposure_s) == (
        3,
        1,
        120,
    )
    assert (first.status, second.status) == ("incomplete", "complete")


def test_a_night_can_have_one_schedule(night: Night) -> None:
    """The second one is refused, and so is moving another to the night."""
    night.planner.schedules.create(NIGHT)
    with pytest.raises(ConflictError, match="already has a schedule"):
        night.planner.schedules.create(NIGHT)
    other = night.planner.schedules.create("2026-10-25")
    with pytest.raises(ConflictError, match="already has a schedule"):
        night.planner.schedules.update(other, night=NIGHT)
    assert night.planner.schedules.update(other, night="2026-10-26").night == "2026-10-26"
    assert [schedule.night for schedule in night.planner.schedules.query()] == ["2026-10-26", NIGHT]


def test_a_schedule_takes_the_whole_new_list(night: Night) -> None:
    """Add, reorder and take out, all with one list of observations."""
    first, second = night.plan(), night.plan("M 57")
    schedule = night.planner.schedules.create(NIGHT, [first])
    schedule = night.planner.schedules.update(schedule, observations=[second, *schedule.observations])
    assert [item.id for item in schedule.observations] == [second.id, first.id]
    assert {item.night for item in schedule.observations} == {NIGHT}

    schedule = night.planner.schedules.update(schedule, observations=[schedule.observations[0]])
    left_out = night.again(first)
    assert (left_out.night, left_out.status) == (None, "planned")


def test_a_schedule_refuses_what_it_cannot_hold(night: Night) -> None:
    """The same one twice, one of another night, one that is not stored."""
    observation = night.plan()
    schedule = night.planner.schedules.create(NIGHT, [observation])
    other = night.planner.schedules.create("2026-10-25")
    with pytest.raises(InvalidArgumentError, match="there twice"):
        night.planner.schedules.update(schedule, observations=[observation, observation])
    with pytest.raises(ConflictError, match="another night"):
        night.planner.schedules.update(other, observations=[observation])
    with pytest.raises(NotFoundError):
        night.planner.schedules.update(other, observations=[observation.model_copy(update={"id": "gone"})])


def test_an_observation_with_pictures_stays_as_it_is(night: Night) -> None:
    """No new plan, no removal, no delete; notes may change."""
    observation = night.plan()
    schedule = night.planner.schedules.create(NIGHT, [observation])
    night.take("M 106", 0)
    observation = night.again(observation)

    with pytest.raises(ConflictError, match="plan the target again"):
        night.planner.observations.update(observation, exposures=[row(40)])
    with pytest.raises(ConflictError, match="stays in the schedule"):
        night.planner.schedules.update(schedule, observations=[])
    with pytest.raises(ConflictError, match="cannot be deleted"):
        night.planner.observations.delete(observation)
    with pytest.raises(ConflictError, match="has run"):
        night.planner.schedules.delete(schedule)
    assert night.planner.observations.update(observation, notes="Windy.").notes == "Windy."

    # To take more, the target is planned again and comes last.
    schedule = night.planner.schedules.get(schedule.night)
    more = night.planner.schedules.update(schedule, observations=[*schedule.observations, night.plan()])
    assert [item.captured is not None for item in more.observations] == [True, False]


def test_a_stale_copy_is_refused(night: Night) -> None:
    """The error names the stored revision."""
    observation = night.plan()
    night.planner.observations.update(observation, notes="first")
    with pytest.raises(ConflictError) as refused:
        night.planner.observations.update(observation, notes="second")
    assert refused.value.details["current_revision"] == 1

    schedule = night.planner.schedules.create(NIGHT)
    night.planner.schedules.update(schedule, checklist=[ChecklistItem(rule="flats_noisy")])
    with pytest.raises(ConflictError):
        night.planner.schedules.update(schedule, checklist=[])


def test_the_plan_holds_everything_that_was_given(night: Night) -> None:
    """Each part of a plan is stored, changed and cleared by its name."""
    observation = night.planner.observations.create(
        night.target(),
        [row(3)],
        dither=DitherConfig(enabled=True, every_n_frames=2),
        minimum_altitude_deg=30.0,
        timing=ObservationTiming.START_AT,
        timing_at="2026-10-25T02:00:00",
        framing=Framing(center_ra_deg=184.7, center_dec_deg=47.3),
        notes="Dust lanes.",
    )
    observation = night.again(observation)
    assert observation.configuration_id == SETUP
    assert observation.plan.exposure_s == pytest.approx(180.0)
    assert observation.plan.dither.every_n_frames == 2
    assert observation.plan.timing == ObservationTiming.START_AT
    assert observation.plan.timing_at == datetime.fromisoformat("2026-10-25T02:00:00+00:00")
    assert observation.plan.framing.center_ra_deg == pytest.approx(184.7)

    observation = night.planner.observations.update(observation, dither=None, exposures=[row(4)])
    assert observation.plan.dither is None
    assert observation.plan.minimum_altitude_deg == pytest.approx(30.0)
    assert observation.plan.exposures[0].count == 4


@pytest.mark.parametrize(
    "change",
    [
        lambda planner, item: planner.observations.update(item),
        lambda planner, item: planner.observations.update(item, color="red"),
        lambda planner, item: planner.observations.update(item, status="complete"),
        lambda planner, item: planner.observations.update(item, minimum_altitude_deg=200.0),
        lambda planner, item: planner.observations.create("M 106"),
        lambda planner, item: planner.observations.query(status="done"),
        lambda planner, item: planner.observations.query(order_by="name"),
        lambda planner, item: planner.schedules.create("tonight"),
    ],
)
def test_a_value_that_makes_no_sense_is_refused(
    night: Night, change: Callable[[Planner, Observation], object]
) -> None:
    """An unknown name, status, order or night, or a bad number."""
    with pytest.raises(InvalidArgumentError):
        change(night.planner, night.plan())


def test_observations_and_schedules_are_deleted(night: Night) -> None:
    """A schedule goes and its observations stay; an observation goes."""
    observation = night.plan()
    schedule = night.planner.schedules.create(NIGHT, [observation])
    assert night.planner.schedules.delete(schedule).items == [schedule.id]
    observation = night.again(observation)
    assert (observation.night, observation.status) == (None, "planned")
    assert night.planner.observations.delete(observation).outcome == "deleted"
    assert night.again(observation) is None
    with pytest.raises(NotFoundError):
        night.planner.observations.delete(observation)


def test_a_suggestion_is_accepted_dismissed_and_brought_back(night: Night) -> None:
    """The status changes; putting it in a schedule accepts it too."""
    record = SuggestionRecord(reason="An hour helps.", confidence="estimate")
    stored = [
        StoredObservation(
            id=name, target_id="M 57", state="suggested", suggestion=record, created_at=AFTERNOON
        )
        for name in ("one", "two")
    ]

    def add(records: PlanRecords) -> None:
        """Store the suggestions."""
        records.observations.update({item.id: item for item in stored})

    night.butler.change_plan(add)
    observations = night.planner.observations
    one = observations.get("one")
    assert (one.status, one.reason, one.suggestion.confidence) == ("suggested", "An hour helps.", "estimate")

    one = observations.update(one, status="dismissed")
    assert [item.id for item in observations.query(status="suggested")] == ["two"]
    one = observations.update(one, status="suggested")
    one = observations.update(one, exposures=[row(3)])
    assert (one.status, one.suggestion.reason) == ("planned", "An hour helps.")
    with pytest.raises(ConflictError):
        observations.update(one, status="dismissed")

    schedule = night.planner.schedules.create(NIGHT, [observations.get("two")])
    assert schedule.observations[0].status == "planned"


def test_a_night_ekos_ran_without_a_plan_gets_an_observation(night: Night) -> None:
    """The oldest fitting plan takes the night; else a new one is made."""
    night.now = NEXT_DAY
    night.take("M 57", 0, 1)
    assert len(night.record_frames("M 57", "M 106")) == 1
    assert night.record_frames("M 57", "M 106") == []
    (found,) = night.planner.observations.query(night=NIGHT)
    assert (found.target_id, found.status, found.reason) == ("M 57", "complete", "Taken without a plan.")
    assert found.captured.planned_fraction is None


def test_a_waiting_plan_takes_the_night_it_was_photographed(night: Night) -> None:
    """Only a plan that asks for such a frame does."""
    other_filter = night.planner.observations.create(night.target(), [row(5, filter="Ha")])
    waiting, newer = night.plan(), night.plan()
    night.take("M 106", 0, 1)

    assert night.record_frames("M 106") == [waiting.id]
    assert night.again(waiting).captured.frame_count == 2
    assert [night.again(item).night for item in (other_filter, newer)] == [None, None]


def test_frames_older_than_a_plan_do_not_use_it_up(night: Night) -> None:
    """The past is recorded without a plan; the new plan stays open."""
    night.take("M 106", 0)
    night.now = NEXT_DAY
    waiting = night.plan()
    night.record_frames("M 106")
    assert night.again(waiting).night is None


def test_query_filters_and_orders(night: Night) -> None:
    """By target, night, status, time range and order."""
    first, second = night.plan(), night.plan("M 57")
    night.planner.schedules.create(NIGHT, [first, second])
    waiting = night.plan()
    night.take("M 57", 0)
    night.take("M 106", 30)
    night.now = NEXT_DAY
    query = night.planner.observations.query

    assert [item.id for item in query(target=night.target("M 57"))] == [second.id]
    assert [item.id for item in query(night=NIGHT, order_by="time")] == [second.id, first.id]
    assert [item.id for item in query(status=["planned", "suggested"])] == [waiting.id]
    assert query(until="2026-10-23").total == 0
    page = query(limit=1)
    assert (len(page), page.total) == (1, 3)


def test_the_checklist_is_ticked_and_keeps_its_history(night: Night) -> None:
    """A new time on an item is a tick; a repeated item is not added."""
    schedule = night.planner.schedules.create(NIGHT)
    schedule = night.planner.schedules.update(
        schedule, checklist=[ChecklistItem(rule="flats_noisy"), ChecklistItem(rule="flats_noisy")]
    )
    (item,) = schedule.checklist
    assert item.label
    for hour in (1, 2):
        item = item.model_copy(update={"ticked_at": NIGHT_START + timedelta(hours=hour)})
        schedule = night.planner.schedules.update(schedule, checklist=[item])
        (item,) = schedule.checklist
    assert len(item.tick_history) == 2
    assert night.planner.schedules.update(schedule, checklist=[]).checklist == []


def test_an_unreadable_target_says_so(night: Night) -> None:
    """A night whose frames cannot be read is not called empty."""
    observation = night.plan()
    night.planner.schedules.create(NIGHT, [observation])
    night.library.read_failures.add("M 106")
    night.now = NEXT_DAY
    assert "could not be read" in night.again(observation).reason


def test_a_schedule_refuses_a_setting_the_camera_never_had(
    night: Night, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The camera's profile knows gain 100 with offset 10 only."""
    noise = [SimpleNamespace(gain="100", offset="10", binning="1x1")]
    use_camera_profile(
        monkeypatch,
        SimpleNamespace(camera_name="Test Camera", is_generic_fallback=False, sensor_noise=noise),
    )
    good, bad = (
        night.planner.observations.create(night.target(), [row(2, gain=gain, offset=10)])
        for gain in (100, 250)
    )
    schedule = night.planner.schedules.create(NIGHT, [good])
    with pytest.raises(InvalidArgumentError, match="gain setting 100"):
        night.planner.schedules.update(schedule, observations=[good, bad])
    assert len(night.planner.schedules.get(schedule.night).observations) == 1


def test_a_schedule_needs_equipment(night: Night) -> None:
    """With no equipment given and no default, the error says what to do."""
    night.library.equipment.get_default = lambda: None
    with pytest.raises(ConfigurationError, match="Settings"):
        night.planner.schedules.create(NIGHT)


def test_a_download_records_the_nights_of_the_new_frames(
    night: Night, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The night is there right after the copy; a failure is only logged."""
    from wayfindinglib.observatory.control import remote_sync

    context = SimpleNamespace(butler=night.butler, astrometrics=night.library, night_session=SessionMemory())
    monkeypatch.setattr(remote_sync, "_sync_folder", lambda *_arguments: {"success": True})
    monkeypatch.setattr(
        remote_sync.tasks, "sync_all_remote_folders", lambda *_arguments: {"succeeded": ["Bias", "M 57"]}
    )
    monkeypatch.setattr(remote_sync, "registered_job", lambda **_options: contextlib.nullcontext())

    night.take("M 106", 0)
    remote_sync.download_frames(context, night.target())
    night.take("M 57", 0)
    remote_sync.download_frames(context)
    assert {item.target_id for item in night.planner.observations.query()} == {"M 106", "M 57"}

    def refuse(*_arguments: object) -> None:
        """Fail as a locked database does.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("disk full")

    monkeypatch.setattr(remote_sync, "record_captured_observations", refuse)
    assert remote_sync.download_frames(context, night.target()).success is True


def test_a_time_goes_with_its_timing_and_only_then(night: Night) -> None:
    """It is needed, refused, kept or cleared."""
    observations = night.planner.observations
    for values in ({"timing": ObservationTiming.FINISH_BY}, {"timing_at": "2026-10-25T02:00:00"}):
        with pytest.raises(InvalidArgumentError):
            observations.create(night.target(), [row(3)], **values)
    observation = observations.create(
        night.target(), [row(3)], timing="FINISH_BY", timing_at="2026-10-25T02:00:00"
    )

    observation = observations.update(observation, timing=ObservationTiming.START_AT)
    assert observation.plan.timing_at is not None
    observation = observations.update(observation, timing=ObservationTiming.SOONEST)

    assert (observation.plan.timing, observation.plan.timing_at) == (ObservationTiming.SOONEST, None)


@pytest.mark.parametrize(
    ("start", "timing"),
    [("2026-10-25T02:00:00Z", ObservationTiming.START_AT), (None, ObservationTiming.SOONEST)],
)
def test_a_plan_stored_with_a_fixed_start_keeps_its_time(
    start: str | None, timing: ObservationTiming
) -> None:
    """The old field is read as a start at that time."""
    plan = ObservationPlan.model_validate({"exposures": [], "start_at": start})

    assert plan.timing == timing
    assert plan.timing_at == (None if start is None else datetime.fromisoformat("2026-10-25T02:00:00+00:00"))


def test_an_observation_says_which_calibration_rows_it_lacks(night: Night) -> None:
    """Until the library holds the frames, or the plan asks for them."""
    night.library.config = SimpleNamespace(get_minimum_calibration_frames=lambda: 3)
    nothing = SimpleNamespace(problem="none", fallbacks=[], count=0)
    night.library.calibration = SimpleNamespace(
        query=lambda kind: [],
        match=lambda settings: [SimpleNamespace(dark=nothing, flat=nothing) for _ in settings],
    )
    observation = night.plan()

    missing = observation.missing_calibration

    assert [(row.frame_type.value, row.exposure_s, row.count) for row in missing] == [
        ("DARK", 60.0, 30),
        ("FLAT", 1.0, 30),
    ]
    observation = night.planner.observations.update(
        observation, exposures=[*observation.plan.exposures, *missing]
    )
    assert observation.missing_calibration == []


def test_an_unreadable_library_calls_nothing_missing(night: Night) -> None:
    """No false alarm."""
    assert night.plan().missing_calibration == []


def test_a_new_time_must_lie_ahead_and_in_the_night(night: Night) -> None:
    """Scripts get the refusal too; an old time that is kept is let be."""
    with pytest.raises(InvalidArgumentError, match="has passed"):
        night.planner.observations.create(
            night.target(), [row()], timing="START_AT", timing_at=night.now - timedelta(hours=1)
        )
    with pytest.raises(InvalidArgumentError, match="dark hours"):
        night.planner.observations.create(
            night.target(), [row()], timing="START_AT", timing_at=NIGHT_START + timedelta(hours=18)
        )
    at = NIGHT_START + timedelta(hours=6)
    planned = night.planner.observations.create(night.target(), [row()], timing="START_AT", timing_at=at)

    night.now = NEXT_DAY
    kept = night.planner.observations.update(planned, timing="START_AT", timing_at=at, notes="kept")

    assert kept.plan.timing_at == at
    with pytest.raises(InvalidArgumentError, match="has passed"):
        night.planner.observations.update(kept, timing_at=at + timedelta(minutes=5))


def test_only_the_filters_there_are_can_be_planned(night: Night) -> None:
    """A dark needs none, and a row that stays as it was is not refused."""
    config = night.planner._context.config
    planned = night.planner.observations.create(night.target(), [row(filter="Red")])
    config.update_config({"Observatory.Filters": {"available": "L, SPEC"}})

    with pytest.raises(InvalidArgumentError, match="RED filter cannot be used: the telescope has L, SPEC"):
        night.planner.observations.create(night.target(), [row(filter="Red")])
    with pytest.raises(InvalidArgumentError, match="without a filter"):
        night.planner.observations.create(night.target(), [row(filter="None")])
    assert night.planner.observations.update(planned, exposures=[row(filter="Red")], notes="as it was")
    with pytest.raises(InvalidArgumentError, match="RED"):
        night.planner.observations.update(night.again(planned), exposures=[row(5, filter="Red")])
    assert night.planner.observations.create(night.target(), [row(filter="None", frame_type="DARK")])


def test_tonights_plan_is_locked_while_a_session_runs(night: Night) -> None:
    """Other observations and the checklist can still be changed."""
    tonight, other = night.plan("M 106"), night.plan("M 57")
    schedule = night.planner.schedules.create(current_night(night.now), [tonight])
    night.planner._context.telescope_night = lambda: TelescopeNight(
        current_night(night.now), current_target_id="M 106"
    )

    with pytest.raises(ConflictError, match="session is running"):
        night.planner.observations.update(night.again(tonight), notes="no")
    with pytest.raises(ConflictError, match="session is running"):
        night.planner.observations.delete(night.again(tonight))
    with pytest.raises(ConflictError, match="session is running"):
        night.planner.schedules.update(schedule, observations=[])
    assert night.planner.observations.update(other, notes="yes").notes == "yes"
    night.planner.schedules.update(schedule, checklist=[ChecklistItem(rule="flats")])

    night.planner._context.telescope_night = lambda: None
    assert night.planner.observations.update(night.again(tonight), notes="after").notes == "after"


def test_a_night_taken_without_a_filter_is_still_recorded(night: Night) -> None:
    """A record of a past night is made whatever filters are set up now."""
    night.planner._context.config.update_config({"Observatory.Filters": {"available": "L"}})
    night.take("M 106", 0, 1, filter_value="None")

    night.record_frames("M 106")

    (recorded,) = night.planner.observations.query().items
    assert recorded.night is not None
    assert recorded.captured is not None


@pytest.mark.parametrize(
    ("taken", "expected"),
    [((20, 0), (20, 20)), ((25, 0), (20, 20)), ((8, 0), (20, 8)), ((0, 0), (20, 0))],
    ids=["complete", "more than planned", "ended early", "nothing"],
)
def test_the_pictures_of_the_sky_are_counted_also_when_none_is_missing(
    night: Night, taken: tuple[int, int], expected: tuple[int, int]
) -> None:
    """A finished observation says what it has, never more than planned."""
    planned = night.plan("M 106", 20)
    night.planner.schedules.create(NIGHT, [planned])
    night.take("M 106", *range(taken[0]))
    night.now = NEXT_DAY

    found = night.again(planned)

    assert (found.light_frames, found.light_frames_taken) == expected


def test_two_rows_count_each_and_darks_count_for_none(night: Night) -> None:
    """Skipped after some pictures, the count stays and no time is left."""
    rows = [
        row(3),
        row(2, exposure_s=120.0),
        row(5, frame_type="DARK"),
    ]
    planned = night.planner.observations.create(night.target(), rows)
    night.planner.schedules.create(NIGHT, [planned])
    night.take("M 106", 0, 1, 2)
    night.take("M 106", 10, exposure_s=120.0)
    night.now = NEXT_DAY

    part = night.again(planned)
    assert (part.light_frames, part.light_frames_taken) == (5, 4)
    assert part.light_left_s > 0

    def skip(records: PlanRecords) -> None:
        """Skip it."""
        records.observations[planned.id].skipped_at = night.now

    night.butler.change_plan(skip)
    skipped = night.again(planned)
    assert (skipped.light_frames, skipped.light_frames_taken, skipped.light_left_s) == (5, 4, 0.0)

    night.butler.change_plan(lambda records: setattr(records.observations[planned.id], "skipped_at", None))
    night.take("M 106", 11, exposure_s=120.0)
    done = night.again(planned)
    assert (done.light_frames, done.light_frames_taken, done.light_left_s) == (5, 5, 0.0)


def _read_again(night: Night, monkeypatch: pytest.MonkeyPatch, *planned: Observation) -> list[str]:
    """Read observations and say which were worked out anew.

    Returns
    -------
    target_ids : `list` [`str`]
        The targets of those not given from memory.
    """
    built: list[str] = []
    build = ObservationReader._build

    def spy(self: ObservationReader, observation: StoredObservation) -> Observation:
        """Note it, then work it out.

        Returns
        -------
        made : `Observation`
            The record.
        """
        built.append(observation.target_id)
        return build(self, observation)

    with monkeypatch.context() as patched:
        patched.setattr(ObservationReader, "_build", spy)
        for observation in planned:
            night.again(observation)
    return built


def test_a_new_frame_reads_its_own_target_only(night: Night, monkeypatch: pytest.MonkeyPatch) -> None:
    """What is kept of other targets stays."""
    first, second = night.plan("M 106"), night.plan("M 57")
    _read_again(night, monkeypatch, first, second)
    assert _read_again(night, monkeypatch, first, second) == []

    night.take("M 57", 0)

    assert _read_again(night, monkeypatch, first, second) == ["M 57"]


@pytest.mark.parametrize("shared", ["wayfinding records", "equipment", "settings", "calibration"])
def test_what_every_observation_shares_reads_all_again(
    night: Night, monkeypatch: pytest.MonkeyPatch, shared: str
) -> None:
    """Each shared input of the planning context drops every reading."""
    first, second = night.plan("M 106"), night.plan("M 57")
    _read_again(night, monkeypatch, first, second)

    if shared == "wayfinding records":
        counters = night.butler.control_records.data_versions
        monkeypatch.setattr(
            night.butler.control_records, "data_versions", lambda tables: {**counters(tables), "x": 1}
        )
    elif shared == "equipment":
        monkeypatch.setattr(planning_context, "equipment_signs", lambda config: "changed")
    elif shared == "settings":
        monkeypatch.setattr(planning_context, "config_signs", lambda config: "changed")
    else:
        path = night.planner._context.config.get_library_file_path("calibration_frames.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")

    assert _read_again(night, monkeypatch, first, second) == ["M 106", "M 57"]
