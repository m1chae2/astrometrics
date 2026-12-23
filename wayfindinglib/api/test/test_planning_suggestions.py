"""Purpose: Unit tests for `wayfinder.planner.suggest`.

Description: Verifies what `suggest` stores: one suggestion for each target,
added, changed and removed with the forecast, never removed for missing data;
dismissals that hold until the evidence changes; targets that are planned
already; the suggested package of a night; calibration items in the checklist
of tonight's package; and nights that Ekos ran. The forecast itself is replaced
by answers the tests set (it has its own tests). Uses a temporary database, a
fixed clock and an in-memory science library, never real data.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration, CaptureSetting, FilterType, JobSummary, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType, Observation
from wayfindinglib.models.planning.observation_package import ObservationPackage
from wayfindinglib.models.planning.stored_plan import SuggestionRecord
from wayfindinglib.models.quality.statements import (
    ActionClass,
    Confidence,
    Severity,
    StatementKind,
    TargetStatement,
)
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.tasks.planning_tasks import suggestion_refresh, target_report_tasks
from wayfindinglib.tasks.planning_tasks.suggestion_forecast import ClearSpan, Outlook, Verdict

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
    monkeypatch.setattr("wayfindinglib.tasks.planning_tasks.planning_context.utc_now", fake)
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


def flats_noisy() -> TargetStatement:
    """Build the warning of a rule that makes a checklist item.

    Returns
    -------
    statement : `TargetStatement`
        The statement.
    """
    return TargetStatement(
        rule="master_flat_noisy",
        kind=StatementKind.WARNING,
        severity=Severity.ADVICE,
        action_class=ActionClass.CALIBRATION,
        capture_setting=CaptureSetting(camera="Test Camera", filter_name="L"),
        message="The master flat is noisy.",
        confidence=Confidence.DESIGN_ESTIMATE,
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
        self.statements: dict[str, list[TargetStatement]] = {}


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
    """Build a planner whose forecast and reports the test sets.

    Returns
    -------
    fixture : `Fixture`
        The planner and its stand-ins.
    """
    library = FakeLibrary({"M 81": [], "M 13": [], "M 57": []})
    library = attach_library_versions(library, isolated_butler.config)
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
        target_report_tasks,
        "build_target_dataset_report",
        lambda target, **_options: SimpleNamespace(statements=made.statements.get(target.id, [])),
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


def refresh(fixture: Fixture, *names: str, night: str | None = NIGHT) -> ObservationRunResult:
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
    result : `ObservationRunResult`
        What the run did.
    """
    targets = [target_named(name) for name in names] or None
    return fixture.planning.suggest(night, targets=targets)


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


def queue(fixture: Fixture, package: ObservationPackage, observation: Observation) -> ObservationPackage:
    """Add an observation to the stored package of a night.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    package : `ObservationPackage`
        The package, as once read.
    observation : `Observation`
        The observation to add.

    Returns
    -------
    package : `ObservationPackage`
        The stored package.
    """
    stored = fixture.planning.packages.get(package.id)
    return fixture.planning.packages.update(stored, observations=[*stored.observations, observation])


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


def tonight_package(fixture: Fixture) -> ObservationPackage:
    """Make the package of tonight.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.

    Returns
    -------
    package : `ObservationPackage`
        The package.
    """
    return fixture.planning.packages.create(current_night(NOW))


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
    assert (result.outcome, result.job.target_id) == ("ran", "suggestions")
    assert observation.job_id == result.job.id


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
    assert second.observations == []
    assert second.package == first.package
    assert suggested(fixture)[0].revision == 0


def test_a_new_answer_changes_the_suggestion(fixture: Fixture) -> None:
    """The same record gets the new exposures."""
    judged(fixture, worth_it("M 81"))
    [before] = refresh(fixture).observations
    judged(fixture, worth_it("M 81", count=120))
    [after] = refresh(fixture).observations
    assert (after.id, after.revision) == (before.id, 1)
    assert after.plan.exposures[0].count == 120


def test_missing_data_changes_nothing_and_is_named(fixture: Fixture) -> None:
    """The suggestion stays, and a note names the target."""
    judged(fixture, worth_it("M 81"))
    refresh(fixture)
    judged(fixture)
    result = refresh(fixture)
    assert result.observations == [] and len(suggested(fixture)) == 1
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
    queue(fixture, tonight_package(fixture), fixture.planning.observations.create(target_named("M 81")))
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
    queue(fixture, tonight_package(fixture), observation)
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


# -- The suggested package ---------------------------------------------------


def test_the_suggestions_that_fit_become_a_package(fixture: Fixture) -> None:
    """The most useful go in first, then in the order they set."""
    judged(
        fixture,
        worth_it("M 81", 0.1, count=300),
        worth_it("M 13", 0.3, count=360),
        worth_it("M 57", 0.2, count=120),
    )
    fixture.spans["M 57"] = ClearSpan(DUSK, DUSK + timedelta(hours=3), DUSK)
    package = refresh(fixture).package
    assert (package.status, package.night) == ("suggested", NIGHT)
    # Ten dark hours: M 13 takes 6 and M 57 2, so the 5 of M 81 do not fit.
    assert [item.target_id for item in package.observations] == ["M 57", "M 13"]
    assert all(item.status == "suggested" and item.night is None for item in package.observations)
    assert len(listed(fixture, status="suggested")) == 3


def test_no_night_makes_no_package(fixture: Fixture) -> None:
    """The suggestions alone are written."""
    judged(fixture, worth_it("M 81"))
    result = refresh(fixture, night=None)
    assert result.package is None and len(result.observations) == 1
    assert fixture.planning.packages.query().total == 0


def test_a_night_you_planned_gets_no_suggested_package(fixture: Fixture) -> None:
    """The result holds your own package."""
    tonight = tonight_package(fixture)
    judged(fixture, worth_it("M 81"))
    assert refresh(fixture).package.id == tonight.id
    assert fixture.planning.packages.query(status="suggested").total == 0


def test_making_the_package_of_the_night_accepts_the_suggestions(fixture: Fixture) -> None:
    """The suggested package does not hold the night, and goes."""
    judged(fixture, worth_it("M 81"))
    offered = refresh(fixture).package
    own = fixture.planning.packages.create(NIGHT, offered.observations)
    assert [item.status for item in own.observations] == ["planned"]
    assert [package.id for package in fixture.planning.packages.query()] == [own.id]


def test_changing_a_suggested_package_accepts_it(fixture: Fixture) -> None:
    """The package and what is left in it become planned."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    offered = refresh(fixture).package
    kept = fixture.planning.packages.update(offered, observations=offered.observations[:1])
    assert (kept.id, kept.status) == (offered.id, "planned")
    assert kept.observations[0].status == "planned"
    assert len(listed(fixture, status="suggested")) == 1


def test_deleting_a_suggested_package_keeps_the_suggestions(fixture: Fixture) -> None:
    """Only the group goes."""
    judged(fixture, worth_it("M 81"))
    fixture.planning.packages.delete(refresh(fixture).package)
    [observation] = suggested(fixture)
    assert (observation.status, observation.revision) == ("suggested", 0)


def test_a_dismissed_suggestion_leaves_the_suggested_package(fixture: Fixture) -> None:
    """The package lists only what is still suggested."""
    judged(fixture, worth_it("M 81"), worth_it("M 13"))
    offered = refresh(fixture).package
    fixture.planning.observations.update(offered.observations[0], status="dismissed")
    assert len(fixture.planning.packages.get(offered.id).observations) == 1


# -- Calibration and new frames ----------------------------------------------


def test_a_calibration_problem_becomes_one_checklist_item(fixture: Fixture) -> None:
    """Two targets with the same problem add it once."""
    tonight = tonight_package(fixture)
    fixture.statements = {"M 81": [flats_noisy()], "M 13": [flats_noisy()]}
    refresh(fixture)
    refresh(fixture)
    [item] = fixture.planning.packages.get(tonight.id).checklist
    assert (item.rule, item.label) == ("master_flat_noisy", "The master flat is noisy.")


def test_a_calibration_problem_without_a_package_leaves_a_note(fixture: Fixture) -> None:
    """Nothing is added, and the note says why."""
    fixture.statements["M 81"] = [flats_noisy()]
    assert any("no package" in note for note in refresh(fixture).notes)


def test_a_missing_report_does_not_stop_the_run(fixture: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    """The suggestions are written all the same."""

    def fail(*_arguments: object, **_options: object) -> None:
        """Fail like a target that cannot be read.

        Raises
        ------
        NotFoundError
            Always.
        """
        raise NotFoundError("no report")

    monkeypatch.setattr(target_report_tasks, "build_target_dataset_report", fail)
    judged(fixture, worth_it("M 81"))
    assert len(refresh(fixture).observations) == 1


def test_an_item_stored_without_a_label_reads_back_with_its_rules_purpose(fixture: Fixture) -> None:
    """An old item reads back with its rule's purpose, else the rule name."""
    from wayfindinglib.analytics.result_quality.all_rules import ALL_RULES
    from wayfindinglib.models.planning.observation_package import ChecklistItem

    tonight = tonight_package(fixture)
    fixture.planning.packages.update(
        tonight, checklist=[ChecklistItem(rule="master_flat_noisy"), ChecklistItem(rule="no_such_rule")]
    )
    labels = [item.label for item in fixture.planning.packages.get(tonight.id).checklist]
    purpose = next(rule.purpose for rule in ALL_RULES if rule.name == "master_flat_noisy")
    assert labels == [purpose, "no_such_rule"]


def test_a_night_that_ekos_ran_gets_its_observation(fixture: Fixture, clock: Clock) -> None:
    """The result names it, and a second run adds nothing."""
    fixture.library.frames_by_target["M 81"] = frames(2)
    clock.now = NOW + timedelta(hours=5)
    [observation] = refresh(fixture, "M 81").observations
    assert (observation.night, observation.captured.frame_count) == (NIGHT, 2)
    assert refresh(fixture, "M 81").observations == []
