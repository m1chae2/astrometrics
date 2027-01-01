"""Purpose: Unit tests for `wayfinder.planner.suggest`.

Description: Verifies what `suggest` stores: one suggestion for each target,
added, changed and removed with the forecast, never removed for missing data;
dismissals that hold until the evidence changes; targets that are planned
already; the suggested schedule of a night; calibration items in the checklist
of tonight's schedule; and nights that Ekos ran. The forecast itself is
replaced
by answers the tests set (it has its own tests). Uses a temporary database, a
fixed clock and an in-memory science library, never real data.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration, CaptureSetting, FilterType, JobSummary, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType, Observation
from wayfindinglib.models.planning.observation_schedule import ChecklistItem, ObservationSchedule
from wayfindinglib.models.planning.stored_plan import SuggestionRecord
from wayfindinglib.observation.planning import suggestion_refresh
from wayfindinglib.observation.planning.suggestion_forecast import ClearSpan, Outlook, Verdict
from wayfindinglib.shared.observation_reading import current_night
from wayfindinglib.shared.test.frame_library_helpers import FakeLibrary, make_frame

NOW = datetime(2026, 10, 24, 20, 0, tzinfo=UTC)
"""The fixed clock: two hours before the first test frame (22:00)."""

NIGHT = current_night(NOW)
DUSK = NOW + timedelta(hours=6)
DAWN = DUSK + timedelta(hours=10)


@pytest.fixture
def isolated_butler(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        The constructed, isolated butler.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


class Clock:
    """A clock the tests can move."""

    def __init__(self, now: datetime) -> None:
        """Start at a time.

        Parameters
        ----------
        now : `datetime`
            The first time.
        """
        self.now = now

    def __call__(self) -> datetime:
        """Give the current fake time.

        Returns
        -------
        now : `datetime`
            The time.
        """
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replace planning's clock with one the test controls.

    Returns
    -------
    clock : `Clock`
        The clock, set to `NOW`.
    """
    fake = Clock(NOW)
    monkeypatch.setattr("wayfindinglib.observation.planning.planning_context.utc_now", fake)
    return fake


def worth_it(target: str, gain: float = 0.2, count: int = 40, evidence: str = "stack 1") -> Outlook:
    """Build the answer for a target that gains from more pictures.

    Parameters
    ----------
    target : `str`
        The target.
    gain : `float`, optional
        What an hour removes of the noise.
    count : `int`, optional
        The frames of 60 s to take.
    evidence : `str`, optional
        The code of the stack.

    Returns
    -------
    outlook : `Outlook`
        The answer.
    """
    return Outlook(
        target,
        Verdict.SUGGEST,
        exposures=ExposureRequest(
            frame_type=FrameType.LIGHT, filter=FilterType.L, exposure_s=60.0, count=count
        ),
        suggestion=SuggestionRecord(
            reason=f"{count} more pictures of {target} help.",
            confidence="partly_measured",
            use="imaging",
            noise_reduction_per_hour=gain,
            evidence_fingerprint=evidence,
        ),
        stacked_at=NOW,
    )


def flats_noisy() -> ChecklistItem:
    """Build the item of a master flat that is too noisy.

    Returns
    -------
    item : `ChecklistItem`
        The item.
    """
    return ChecklistItem(
        rule="master_flat_noisy",
        capture_setting=CaptureSetting(camera="Test Camera", filter_name="L"),
        label="The master flat is noisy.",
    )


class Fixture:
    """The planner under test with the answers the tests change."""

    def __init__(self, planning: Planner, library: FakeLibrary) -> None:
        """Hold the planner and the library.

        Parameters
        ----------
        planning : `Planner`
            The object under test.
        library : `FakeLibrary`
            Its science library stand-in.
        """
        self.planning = planning
        self.library = library
        self.outlooks: dict[str, Outlook] = {}
        self.spans: dict[str, ClearSpan] = {}
        self.calibration: dict[str, list[ChecklistItem]] = {}


class FakeForecast:
    """A stand-in for `SuggestionForecast` that gives a test's answers."""

    def __init__(self, fixture: Fixture, night: str | None) -> None:
        """Keep the answers.

        Parameters
        ----------
        fixture : `Fixture`
            Holds them.
        night : `str` or `None`
            The night asked for.
        """
        self._fixture = fixture
        self.setup = SimpleNamespace(id=fixture.library.equipment.get_default().id)
        self.sky = None if night is None else SimpleNamespace(dusk=DUSK, dawn=DAWN)
        targets = fixture.library.targets.query().items
        self.inputs = SimpleNamespace(targets=lambda: {target.id: target for target in targets}, notes=[])

    def judge(self, target: Target) -> Outlook:
        """Give the answer the test set, else that data is missing.

        Returns
        -------
        outlook : `Outlook`
            The answer.
        """
        missing = Outlook(target.id, Verdict.UNKNOWN, "They have no stack.")
        return self._fixture.outlooks.get(target.id, missing)

    def clear_span(self, target: Target) -> ClearSpan | None:
        """Give the clear time the test set, else the whole night.

        Returns
        -------
        span : `ClearSpan` or `None`
            The time, or `None` with no night.
        """
        whole = ClearSpan(DUSK, DAWN, DUSK)
        return None if self.sky is None else self._fixture.spans.get(target.id, whole)

    def clock_time(self, exposures: Sequence[ExposureRequest]) -> timedelta:
        """Give the exposure time, with nothing lost between frames.

        Returns
        -------
        clock_time : `datetime.timedelta`
            The time.
        """
        return timedelta(seconds=sum(row.count * row.exposure_s for row in exposures))


@pytest.fixture
def fixture(isolated_butler: DiskButler, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> Fixture:
    """Build a planner whose forecast and calibration problems the test sets.

    Returns
    -------
    fixture : `Fixture`
        The planner and its stand-ins.
    """
    library = FakeLibrary({"M 81": [], "M 13": [], "M 57": []})
    library.jobs = SimpleNamespace(
        get=lambda job_id: JobSummary(
            id=job_id, job_type="planning", target_id="suggestions", status="completed"
        )
    )
    made = Fixture(Planner(isolated_butler.config, isolated_butler, astrometrics=library), library)
    monkeypatch.setattr(
        suggestion_refresh, "SuggestionForecast", lambda _context, night: FakeForecast(made, night)
    )
    monkeypatch.setattr(
        suggestion_refresh,
        "CalibrationChecklist",
        lambda _library: SimpleNamespace(items_for=lambda target: made.calibration.get(target.id, [])),
    )
    return made


def target_named(name: str) -> Target:
    """Build the library target a test names.

    Parameters
    ----------
    name : `str`
        The target id.

    Returns
    -------
    target : `Target`
        A bare target with that id.
    """
    return Target(id=name)


def refresh(fixture: Fixture, *names: str, night: str | None = NIGHT) -> SimpleNamespace:
    """Run `suggest` for some targets, or for all.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    *names : `str`
        The targets. Every target when none is named.
    night : `str` or `None`, optional
        The night.

    Returns
    -------
    result : `~types.SimpleNamespace`
        The observations returned, the night's schedule and the job log's
        lines.
    """
    targets = [target_named(name) for name in names] or None
    heard: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: heard.append(record.getMessage())
    log = logging.getLogger(suggestion_refresh.__name__)
    log.addHandler(handler)
    try:
        observations = fixture.planning.suggest(night, targets=targets)
    finally:
        log.removeHandler(handler)
    schedule = None
    if night is not None:
        schedules = fixture.planning.schedules
        planned = schedules.query(night=night, status="planned")
        schedule = next(iter(planned or schedules.query(night=night, status="suggested")), None)
    return SimpleNamespace(observations=observations, schedule=schedule, notes=heard)


def judged(fixture: Fixture, *outlooks: Outlook) -> None:
    """Set the answers of the forecast.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    *outlooks : `Outlook`
        The answers. Any other target lacks data.
    """
    fixture.outlooks = {outlook.target_id: outlook for outlook in outlooks}


def listed(fixture: Fixture, **filters: object) -> list[Observation]:
    """List the stored observations that match.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    **filters : `object`
        The `observations.query` filters.

    Returns
    -------
    observations : `list` [`Observation`]
        The matching observations, newest first.
    """
    return list(fixture.planning.observations.query(**filters))


def current(fixture: Fixture, observation: Observation) -> Observation:
    """Read an observation again, at its stored revision.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    observation : `Observation`
        The observation as once read.

    Returns
    -------
    observation : `Observation`
        The stored observation.
    """
    return fixture.planning.observations.get(observation.id)


def queue(fixture: Fixture, schedule: ObservationSchedule, observation: Observation) -> ObservationSchedule:
    """Add an observation to the stored schedule of a night.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    schedule : `ObservationSchedule`
        The schedule, as once read.
    observation : `Observation`
        The observation to add.

    Returns
    -------
    schedule : `ObservationSchedule`
        The stored schedule.
    """
    stored = fixture.planning.schedules.get(schedule.night)
    return fixture.planning.schedules.update(stored, observations=[*stored.observations, observation])


def suggested(fixture: Fixture, target: str = "M 81") -> list[Observation]:
    """List a target's suggestions, dismissed ones too.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    target : `str`, optional
        The target.

    Returns
    -------
    observations : `list` [`Observation`]
        The suggestions of the target.
    """
    return listed(fixture, status=["suggested", "dismissed"], target=target_named(target))


def tonight_schedule(fixture: Fixture) -> ObservationSchedule:
    """Make the schedule of tonight.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.

    Returns
    -------
    schedule : `ObservationSchedule`
        The schedule.
    """
    return fixture.planning.schedules.create(current_night(NOW))


def frames(count: int, start: int = 0, target: str = "M 81") -> list:
    """Build light frames the test session's equipment took.

    Parameters
    ----------
    count : `int`
        How many frames.
    start : `int`, optional
        The number of the first frame.
    target : `str`, optional
        The target.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames, one minute apart from 22:00.
    """
    return [make_frame(start + index, target_id=target) for index in range(count)]


# -- One suggestion for each target ------------------------------------------


def test_a_target_worth_an_hour_gets_one_suggestion(fixture: Fixture) -> None:
    """It holds the exposures, the reason and the gain."""
    judged(fixture, worth_it("M 81"))
    result = refresh(fixture)
    [observation] = suggested(fixture)
    assert [item.id for item in result.observations] == [observation.id]
    assert (observation.status, observation.night, observation.revision) == ("suggested", None, 0)
    assert observation.plan.exposures[0].count == 40
    suggestion = observation.suggestion
    assert suggestion.reason == observation.reason == "40 more pictures of M 81 help."
    assert (suggestion.noise_reduction_per_hour, suggestion.exposure_s) == (0.2, 2400.0)
    assert (suggestion.confidence, suggestion.use) == ("partly_measured", "imaging")
    assert observation.job_id


def test_the_gain_gives_the_order(fixture: Fixture) -> None:
    """The one an hour helps most comes first."""
    judged(fixture, worth_it("M 81", 0.1), worth_it("M 13", 0.3), worth_it("M 57", 0.2))
    refresh(fixture)
    found = listed(fixture, status="suggested", order_by="gain")
    assert [item.target_id for item in found] == ["M 13", "M 57", "M 81"]


def test_a_second_run_with_the_same_answers_changes_nothing(fixture: Fixture) -> None:
    """Nothing is written, and no second suggestion appears."""
    judged(fixture, worth_it("M 81"))
    first = refresh(fixture)
    second = refresh(fixture)
    assert second.observations == first.observations
    assert second.schedule == first.schedule
    assert suggested(fixture)[0].revision == 0


def test_a_new_answer_changes_the_suggestion(fixture: Fixture) -> None:
    """The same record gets the new exposures and reason."""
    judged(fixture, worth_it("M 81"))
    [before] = refresh(fixture).observations
    judged(fixture, worth_it("M 81", count=120))
    [after] = refresh(fixture).observations
    assert (after.id, after.revision) == (before.id, 1)
    assert after.plan.exposures[0].count == 120
    # The stack and so the evidence are the same, and the text still changes,
    # as after a change of the rule.
    assert after.suggestion.reason == "120 more pictures of M 81 help."


def test_missing_data_changes_nothing_and_is_named(fixture: Fixture) -> None:
    """The suggestion stays, and a note names the target."""
    judged(fixture, worth_it("M 81"))
    refresh(fixture)
    judged(fixture)
    result = refresh(fixture)
    assert len(result.observations) == len(suggested(fixture)) == 1
    assert "They have no stack. Left as they are: M 81, M 13, M 57." in result.notes


@pytest.mark.parametrize("verdict", [Verdict.ENOUGH, Verdict.NEVER, Verdict.NOT_UP])
def test_a_target_that_gains_nothing_loses_its_suggestion(fixture: Fixture, verdict: Verdict) -> None:
    """The forecast says no, which is not the same as missing data."""
    judged(fixture, worth_it("M 81"))
    refresh(fixture)
    judged(fixture, Outlook("M 81", verdict, "It gains nothing."))
    refresh(fixture)
    assert suggested(fixture) == []


def test_only_the_named_targets_are_judged(fixture: Fixture) -> None:
    """After new frames of one target the others stay as they are."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    refresh(fixture, "M 81")
    assert [item.target_id for item in listed(fixture)] == ["M 81"]


def test_a_target_the_library_lost_is_a_note(fixture: Fixture) -> None:
    """The other targets are still done."""
    judged(fixture, worth_it("M 81"))
    result = refresh(fixture, "M 81", "NGC 9999")
    assert len(result.observations) == 1
    assert any("NGC 9999" in note for note in result.notes)


def test_a_past_night_is_refused(fixture: Fixture) -> None:
    """Nothing can be photographed then."""
    with pytest.raises(InvalidArgumentError):
        refresh(fixture, night="2026-10-01")


# -- Planned already ---------------------------------------------------------


def test_a_target_planned_for_the_night_is_not_suggested(fixture: Fixture) -> None:
    """Also when the plan was made by hand."""
    judged(fixture, worth_it("M 81"))
    refresh(fixture)
    queue(fixture, tonight_schedule(fixture), fixture.planning.observations.create(target_named("M 81")))
    refresh(fixture)
    assert suggested(fixture) == []


def test_an_accepted_suggestion_is_not_made_again(fixture: Fixture) -> None:
    """It waits for a night, so asking twice would be noise."""
    judged(fixture, worth_it("M 81"))
    [observation] = refresh(fixture).observations
    accepted = fixture.planning.observations.update(observation, status="planned")
    assert accepted.suggestion.reason == observation.suggestion.reason
    refresh(fixture)
    assert suggested(fixture) == []


def test_a_finished_night_counts_when_its_frames_are_in_the_stack(fixture: Fixture, clock: Clock) -> None:
    """Until then the forecast does not know the new frames."""
    judged(fixture, worth_it("M 81", count=2))
    [observation] = refresh(fixture).observations
    queue(fixture, tonight_schedule(fixture), observation)
    fixture.library.frames_by_target["M 81"] = frames(2)
    clock.now = NOW + timedelta(days=1)
    tomorrow = current_night(clock.now)
    assert current(fixture, observation).status == "complete"
    refresh(fixture, night=tomorrow)
    assert suggested(fixture) == []

    restacked = worth_it("M 81")
    fixture.outlooks["M 81"] = Outlook(**{**vars(restacked), "stacked_at": clock.now})
    refresh(fixture, night=tomorrow)
    assert len(suggested(fixture)) == 1


# -- Dismissal ---------------------------------------------------------------


def test_a_dismissed_suggestion_stays_hidden_until_the_evidence_changes(fixture: Fixture) -> None:
    """Another night or count does not bring it back. A new stack does."""
    judged(fixture, worth_it("M 81"))
    [observation] = refresh(fixture).observations
    fixture.planning.observations.update(observation, status="dismissed")
    judged(fixture, worth_it("M 81", count=30))
    refresh(fixture)
    judged(fixture, Outlook("M 81", Verdict.NOT_UP, "It is too low."))
    refresh(fixture)
    assert listed(fixture, status="suggested") == []
    assert len(suggested(fixture)) == 1

    judged(fixture, worth_it("M 81", evidence="stack 2"))
    refresh(fixture)
    assert [item.id for item in listed(fixture, status="suggested")] == [observation.id]


def test_a_dismissed_suggestion_can_be_brought_back(fixture: Fixture) -> None:
    """Undo shows it again with no new evidence."""
    judged(fixture, worth_it("M 81"))
    [observation] = refresh(fixture).observations
    dismissed = fixture.planning.observations.update(observation, status="dismissed")
    fixture.planning.observations.update(dismissed, status="suggested")
    assert [item.id for item in listed(fixture, status="suggested")] == [observation.id]


# -- The suggested schedule ---------------------------------------------------


def test_the_suggestions_that_fit_become_a_schedule(fixture: Fixture) -> None:
    """The most useful go in first, then in the order they set."""
    judged(
        fixture,
        worth_it("M 81", 0.1, count=300),
        worth_it("M 13", 0.3, count=360),
        worth_it("M 57", 0.2, count=120),
    )
    fixture.spans["M 57"] = ClearSpan(DUSK, DUSK + timedelta(hours=3), DUSK)
    schedule = refresh(fixture).schedule
    assert (schedule.status, schedule.night) == ("suggested", NIGHT)
    # Ten dark hours: M 13 takes 6 and M 57 2, so the 5 of M 81 do not fit.
    assert [item.target_id for item in schedule.observations] == ["M 57", "M 13"]
    assert all(item.status == "suggested" and item.night is None for item in schedule.observations)
    assert len(listed(fixture, status="suggested")) == 3


def test_no_night_makes_no_schedule(fixture: Fixture) -> None:
    """The suggestions alone are written."""
    judged(fixture, worth_it("M 81"))
    result = refresh(fixture, night=None)
    assert result.schedule is None and len(result.observations) == 1
    assert fixture.planning.schedules.query().total == 0


def test_a_night_you_planned_gets_no_suggested_schedule(fixture: Fixture) -> None:
    """The result holds your own schedule."""
    tonight = tonight_schedule(fixture)
    judged(fixture, worth_it("M 81"))
    assert refresh(fixture).schedule.id == tonight.id
    assert fixture.planning.schedules.query(status="suggested").total == 0


def test_making_the_schedule_of_the_night_accepts_the_suggestions(fixture: Fixture) -> None:
    """The suggested schedule does not hold the night, and goes."""
    judged(fixture, worth_it("M 81"))
    offered = refresh(fixture).schedule
    own = fixture.planning.schedules.create(NIGHT, offered.observations)
    assert [item.status for item in own.observations] == ["planned"]
    assert [schedule.id for schedule in fixture.planning.schedules.query()] == [own.id]


def test_changing_a_suggested_schedule_accepts_it(fixture: Fixture) -> None:
    """The schedule and what is left in it become planned."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    offered = refresh(fixture).schedule
    kept = fixture.planning.schedules.update(offered, observations=offered.observations[:1])
    assert (kept.id, kept.status) == (offered.id, "planned")
    assert kept.observations[0].status == "planned"
    assert len(listed(fixture, status="suggested")) == 1


def test_deleting_a_suggested_schedule_keeps_the_suggestions(fixture: Fixture) -> None:
    """Only the group goes."""
    judged(fixture, worth_it("M 81"))
    fixture.planning.schedules.delete(refresh(fixture).schedule)
    [observation] = suggested(fixture)
    assert (observation.status, observation.revision) == ("suggested", 0)


def test_a_dismissed_suggestion_leaves_the_suggested_schedule(fixture: Fixture) -> None:
    """The schedule lists only what is still suggested."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    offered = refresh(fixture).schedule
    fixture.planning.observations.update(offered.observations[0], status="dismissed")
    (left,) = fixture.planning.schedules.query(night=offered.night, status="suggested")
    assert len(left.observations) == 1


def test_a_suggestion_taken_out_again_is_refreshed_like_any_other(fixture: Fixture) -> None:
    """The same one is changed, then removed when it is no longer useful."""
    judged(fixture, worth_it("M 81"))
    offered = refresh(fixture).schedule
    # A reorder accepts the suggested schedule. The app chose what is in it.
    kept = fixture.planning.schedules.update(offered, observations=offered.observations)
    [observation] = kept.observations
    fixture.planning.schedules.update(kept, observations=[])
    assert [item.id for item in listed(fixture, status="suggested")] == [observation.id]

    judged(fixture, worth_it("M 81", count=30))
    refresh(fixture)
    [changed] = suggested(fixture)
    assert (changed.id, changed.plan.exposures[0].count) == (observation.id, 30)
    assert changed.suggestion.reason == "30 more pictures of M 81 help."

    judged(fixture, Outlook("M 81", Verdict.ENOUGH, "It has enough."))
    refresh(fixture)
    assert suggested(fixture) == []


def test_a_target_never_gets_a_second_suggestion(fixture: Fixture, clock: Clock) -> None:
    """The one that comes back stands for its target.

    Another made after its night was missed goes.
    """
    judged(fixture, worth_it("M 81"))
    offered = refresh(fixture).schedule
    missed = fixture.planning.schedules.update(offered, observations=offered.observations)
    clock.now = NOW + timedelta(days=1)
    refresh(fixture, night=current_night(clock.now))
    [newer] = suggested(fixture)

    fixture.planning.schedules.delete(fixture.planning.schedules.get(missed.night))

    assert [item.id for item in suggested(fixture)] == [missed.observations[0].id]
    assert current(fixture, newer) is None


# -- Your note ----------------------------------------------------------------


@pytest.mark.parametrize("verdict", [Verdict.ENOUGH, Verdict.NEVER, Verdict.NOT_UP])
def test_a_refresh_never_removes_your_note(fixture: Fixture, verdict: Verdict) -> None:
    """Also when the target gains nothing more, shown or dismissed."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    refresh(fixture)
    for target in ("M 81", "M 13"):
        [observation] = suggested(fixture, target)
        fixture.planning.observations.update(observation, notes="Try the other filter.")
    [hidden] = suggested(fixture, "M 13")
    fixture.planning.observations.update(hidden, status="dismissed")
    before = [suggested(fixture, target)[0].id for target in ("M 81", "M 13")]

    judged(
        fixture, Outlook("M 81", verdict, "Nothing to gain."), Outlook("M 13", verdict, "Nothing to gain.")
    )
    refresh(fixture)

    left = [suggested(fixture, target) for target in ("M 81", "M 13")]
    assert [item.id for [item] in left] == before
    assert [(item.status, item.notes) for [item] in left] == [
        ("suggested", "Try the other filter."),
        ("dismissed", "Try the other filter."),
    ]


def test_a_suggestion_with_your_note_is_still_brought_up_to_date(fixture: Fixture) -> None:
    """The note stays through an update.

    It also stays when you plan the target.
    """
    judged(fixture, worth_it("M 81"))
    [observation] = refresh(fixture).observations
    fixture.planning.observations.update(observation, notes="Mine.")
    judged(fixture, worth_it("M 81", count=30))
    refresh(fixture)
    [changed] = suggested(fixture)
    assert (changed.id, changed.notes, changed.plan.exposures[0].count) == (observation.id, "Mine.", 30)

    queue(fixture, tonight_schedule(fixture), fixture.planning.observations.create(target_named("M 81")))
    refresh(fixture)
    assert [(item.id, item.notes) for item in suggested(fixture)] == [(observation.id, "Mine.")]


def test_the_one_with_your_note_is_the_one_a_refresh_keeps(fixture: Fixture, clock: Clock) -> None:
    """It wins over one that came back from a missed night."""
    judged(fixture, worth_it("M 81"))
    offered = refresh(fixture).schedule
    missed = fixture.planning.schedules.update(offered, observations=offered.observations)
    clock.now = NOW + timedelta(days=1)
    refresh(fixture, night=current_night(clock.now))
    [noted] = suggested(fixture)
    fixture.planning.observations.update(noted, notes="Mine.")
    fixture.planning.schedules.delete(fixture.planning.schedules.get(missed.night))
    assert len(suggested(fixture)) == 2

    refresh(fixture, night=None)

    assert [item.id for item in suggested(fixture)] == [noted.id]


# -- Calibration and new frames ----------------------------------------------


def test_a_calibration_problem_becomes_one_checklist_item(fixture: Fixture) -> None:
    """Two targets with the same problem add it once."""
    tonight = tonight_schedule(fixture)
    fixture.calibration = {"M 81": [flats_noisy()], "M 13": [flats_noisy()]}
    refresh(fixture)
    refresh(fixture)
    [item] = fixture.planning.schedules.get(tonight.night).checklist
    assert (item.rule, item.label) == ("master_flat_noisy", "The master flat is noisy.")


def test_with_no_schedule_the_calibration_is_not_checked_and_a_note_says_so(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is no list to add the problems to, so none are looked for."""
    monkeypatch.setattr(suggestion_refresh, "CalibrationChecklist", None)
    assert any("no schedule" in note for note in refresh(fixture).notes)


def test_an_unreadable_target_does_not_stop_the_run(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The suggestions are written all the same."""
    tonight_schedule(fixture)

    def fail(_target: Target) -> None:
        """Fail like a target that cannot be read.

        Raises
        ------
        NotFoundError
            Always.
        """
        raise NotFoundError("no rows")

    monkeypatch.setattr(
        suggestion_refresh, "CalibrationChecklist", lambda _library: SimpleNamespace(items_for=fail)
    )
    judged(fixture, worth_it("M 81"))
    assert len(refresh(fixture).observations) == 1


def test_an_item_stored_without_a_label_reads_back_with_its_rules_purpose(fixture: Fixture) -> None:
    """An old item reads back with its rule's purpose, else the rule name."""
    from wayfindinglib.shared.calibration_checklist import CHECKLIST_PURPOSES

    tonight = tonight_schedule(fixture)
    fixture.planning.schedules.update(
        tonight, checklist=[ChecklistItem(rule="master_flat_noisy"), ChecklistItem(rule="no_such_rule")]
    )
    labels = [item.label for item in fixture.planning.schedules.get(tonight.night).checklist]
    assert labels == [CHECKLIST_PURPOSES["master_flat_noisy"], "no_such_rule"]


def test_a_night_that_ekos_ran_gets_its_observation(fixture: Fixture, clock: Clock) -> None:
    """It is recorded for that night, and a second run adds nothing."""
    fixture.library.frames_by_target["M 81"] = frames(2)
    clock.now = NOW + timedelta(hours=5)
    refresh(fixture, "M 81")
    [observation] = listed(fixture, night=NIGHT)
    assert (observation.night, observation.captured.frame_count) == (NIGHT, 2)
    refresh(fixture, "M 81")
    assert [item.id for item in listed(fixture, night=NIGHT)] == [observation.id]
