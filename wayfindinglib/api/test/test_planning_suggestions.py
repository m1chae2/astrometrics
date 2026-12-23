"""Purpose: Unit tests for the suggestion refresh.

Description: Verifies `record_suggestions`: rule suggestions created, updated
and deleted by source key and the noise goal, skipped when a planned
observation holds the key, never deleted for missing data; dismissals that
hold until the evidence changes; ranking suggestions that expire; calibration
items merged into the checklist of tonight's package; nights that Ekos ran;
and the suggestion log. Uses a temporary database, a fixed clock and an
in-memory science library, never real data.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from astrometricslib import AppConfiguration, CaptureSetting, Target
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
from astrometricslib.exceptions import ConflictError, InvalidArgumentError, NotFoundError
from astrometricslib.reports import (
    MeasurementReference,
    MeasurementStatus,
    QualityMeasurement,
    SubjectLevel,
)
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.analytics.package_suggestions import DEFAULT_NOISE_GOAL
from wayfindinglib.analytics.test.frame_library_helpers import FakeLibrary, make_frame
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.api.planner import Planner
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.planning.observation import FrameType, Observation
from wayfindinglib.models.planning.observation_package import ObservationPackage
from wayfindinglib.models.planning.suggestion_log import ObservationChange, SuggestionEvent
from wayfindinglib.models.planning.tonight_ranking import (
    CandidateStatus,
    RankedCandidate,
    RankedList,
    RankedUse,
    TonightRanking,
    TonightSkyModel,
)
from wayfindinglib.models.quality.statements import (
    ActionClass,
    Confidence,
    ProposedAction,
    Severity,
    StatementKind,
    TargetStatement,
)
from wayfindinglib.tasks.planning_tasks import advisory_tasks, suggestion_tasks, tonight_ranking_tasks

NOW = datetime(2026, 10, 24, 20, 0, tzinfo=UTC)
"""The fixed clock: two hours before the first test frame (22:00)."""

NOISE_METRIC = "stacking.empty_aperture_noise_normalized"
DEPTH_METRIC = "stacking.surface_brightness_limit_3sigma_10arcsec_mag_per_arcsec2"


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


def noise_row(value: float, *, measured_at: datetime = NOW, row_id: int = 900) -> QualityMeasurement:
    """Build the stack noise row of M 81.

    Parameters
    ----------
    value : `float`
        The normalized noise.
    measured_at : `datetime`, optional
        When it was measured.
    row_id : `int`, optional
        The row id.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return QualityMeasurement(
        metric=NOISE_METRIC,
        definition_version=3,
        subject=QualitySubject(level=SubjectLevel.STACK, subject_id="M 81/stack", target_id="M 81"),
        status=MeasurementStatus.MEASURED,
        value=value,
        origin=MeasurementOrigin.MEASURED,
        run_id="stack-run",
        measured_at=measured_at,
        row_id=row_id,
    )


def more_frames(frame_count: int = 40, *, filter_name: str = "L", exposure: float = 60.0) -> TargetStatement:
    """Build the "take more frames" recommendation.

    Parameters
    ----------
    frame_count : `int`, optional
        The frames asked for.
    filter_name : `str`, optional
        The capture setting's filter.
    exposure : `float`, optional
        The exposure in seconds.

    Returns
    -------
    statement : `TargetStatement`
        The statement.
    """
    return TargetStatement(
        rule="more_frames",
        kind=StatementKind.RECOMMENDATION,
        action_class=ActionClass.CAPTURE_SETTINGS,
        capture_setting=CaptureSetting(
            camera="Test Camera", telescope="Test Scope", filter_name=filter_name, exposure_s=exposure
        ),
        message=f"Take {frame_count} more frames.",
        plain_message=f"Take {frame_count} more frames: we expect less noise.",
        proposed_action=ProposedAction(exposure_s=exposure, frame_count=frame_count),
        evidence=[MeasurementReference(row_id=5)],
        confidence=Confidence.PARTLY_MEASURED,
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


def stop_warning() -> TargetStatement:
    """Build the warning that more frames will not help.

    Returns
    -------
    statement : `TargetStatement`
        The statement.
    """
    return TargetStatement(
        rule="more_frames_will_not_help",
        kind=StatementKind.WARNING,
        severity=Severity.ADVICE,
        action_class=ActionClass.CAPTURE_SETTINGS,
        message="More frames will not help.",
        confidence=Confidence.PARTLY_MEASURED,
    )


def missing_data() -> TargetStatement:
    """Build the note that the "more frames" rule had no data.

    Returns
    -------
    statement : `TargetStatement`
        The statement.
    """
    return TargetStatement(
        rule="more_frames",
        kind=StatementKind.INSUFFICIENT_DATA,
        message="No forecast yet.",
        reason="Measure the frames first.",
        confidence=Confidence.PARTLY_MEASURED,
    )


class Report:
    """A stand-in for the target dataset report: only the statements."""

    def __init__(self, statements: list[TargetStatement]) -> None:
        """Hold the statements.

        Parameters
        ----------
        statements : `list` [`TargetStatement`]
            The statements.
        """
        self.statements = statements


def ranking(*targets: str, use: RankedUse = RankedUse.IMAGING) -> TonightRanking:
    """Build a ranking in which each target is ranked, in the order given.

    Parameters
    ----------
    *targets : `str`
        The targets, best first.
    use : `RankedUse`, optional
        The list.

    Returns
    -------
    ranking : `TonightRanking`
        The ranking.
    """
    return TonightRanking(
        at=NOW,
        lists=[
            RankedList(
                use=use,
                gain_description="noise cut in one hour",
                candidates=[
                    RankedCandidate(
                        target_id=target,
                        use=use,
                        status=CandidateStatus.RANKED,
                        rank=index + 1,
                        gain_per_hour_fraction=0.2 - index * 0.01,
                    )
                    for index, target in enumerate(targets)
                ],
            )
        ],
        sky=TonightSkyModel(at=NOW),
    )


class Fixture:
    """The planning object under test with the stand-ins the tests change."""

    def __init__(self, planning: Planner, library: FakeLibrary) -> None:
        """Hold the planning object and the library.

        Parameters
        ----------
        planning : `Planner`
            The object under test.
        library : `FakeLibrary`
            Its science library stand-in.
        """
        self.planning = planning
        self.library = library
        self.statements: dict[str, list[TargetStatement]] = {}
        self.ranking: TonightRanking | None = ranking()
        self.report_errors: set[str] = set()


@pytest.fixture
def fixture(isolated_butler: DiskButler, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> Fixture:
    """Build a planning object whose reports and ranking the test sets.

    Returns
    -------
    fixture : `Fixture`
        The planning object and its stand-ins. M 81 starts with a noise of
        3e-4, above the goal.
    """
    library = FakeLibrary({"M 81": [], "M 13": []}, [noise_row(3e-4)], {"M 81": "Sy2", "M 13": "GlC"})
    library = attach_library_versions(library, isolated_butler.config)
    planning = Planner(isolated_butler.config, isolated_butler, astrometrics=library)
    made = Fixture(planning, library)

    def fake_advisory(
        kind: str, target: str | None = None, *_arguments: object, **_keywords: object
    ) -> object:
        """Answer the quality report the refresh reads.

        Parameters
        ----------
        kind : `str`
            ``"quality"``.
        target : `str`, optional
            The target of the report.
        *_args : `object`
            Ignored.
        **_kwargs : `object`
            Ignored.

        Returns
        -------
        advice : `object`
            A `Report`.

        Raises
        ------
        NotFoundError
            For a target in `report_errors`.
        """
        if target in made.report_errors:
            raise NotFoundError(f"no report for {target}")
        return Report(made.statements.get(target, []))

    def fake_tonight_advice(at: object = None, **_keywords: object) -> object:
        """Answer the ranking the refresh reads.

        Parameters
        ----------
        at : `object`, optional
            Ignored.
        **_keywords : `object`
            Ignored.

        Returns
        -------
        ranking : `object`
            The ranking the test set.

        Raises
        ------
        NotFoundError
            When no ranking is set.
        """
        if made.ranking is None:
            raise NotFoundError("no ranking")
        return made.ranking

    monkeypatch.setattr(advisory_tasks, "build_advisory", fake_advisory)
    monkeypatch.setattr(tonight_ranking_tasks, "rank_tonight", fake_tonight_advice)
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


def refresh(fixture: Fixture, *names: str) -> ObservationChange:
    """Run the suggestion refresh for some targets, or for all.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.
    *names : `str`
        The targets, which then count as the ones that gain most tonight; none
        refreshes every target and the ranking.

    Returns
    -------
    change : `ObservationChange`
        What the refresh changed.
    """
    if not names:
        return fixture.planning.packages.record_suggestions(None)
    with patch.object(suggestion_tasks, "top_target_ids", return_value=set(names)):
        return fixture.planning.packages.record_suggestions([target_named(name) for name in names])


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


def log_events(fixture: Fixture) -> list[tuple[str, str]]:
    """Read the suggestion log as event and cause pairs.

    Lines written at the same fake instant have no fixed order, so tests
    check membership, not position.

    Parameters
    ----------
    fixture : `Fixture`
        The fixture.

    Returns
    -------
    events : `list` [`tuple`]
        The event and cause of each line.
    """
    entries = list(fixture.planning.packages.query_suggestion_log())
    return [(entry.event.value, entry.cause) for entry in reversed(entries)]


# -- Rule suggestions -------------------------------------------------------


def test_one_target_can_be_given_as_a_single_id(fixture: Fixture) -> None:
    """`target` takes one id or a list of ids."""
    fixture.statements["M 81"] = [more_frames(40)]
    change = refresh(fixture, "M 81")
    [package] = suggested(fixture)
    assert change.added == [package.id]


def test_a_rule_suggestion_becomes_a_suggested_package_with_a_keyed_row(fixture: Fixture) -> None:
    """A recommendation above the noise goal makes a suggested package."""
    fixture.statements["M 81"] = [more_frames(40)]
    change = refresh(fixture, "M 81")
    [package] = suggested(fixture)
    assert change.added == [package.id]
    assert package.status == "suggested"
    [row] = package.plan.exposures
    assert (row.frame_type, row.count, row.exposure_s) == (FrameType.LIGHT, 40, 60.0)
    assert row.source_key.startswith("more_frames|M 81|")
    assert row.reason == "Take 40 more frames: we expect less noise."
    assert row.evidence_fingerprint
    assert package.suggestion.confidence == "partly_measured"
    entry = fixture.planning.packages.query_suggestion_log()[0]
    assert entry.event == SuggestionEvent.CREATED
    assert sorted(entry.evidence_row_ids) == [5, 900]
    assert entry.values["noise"] == pytest.approx(3e-4)
    assert entry.values["noise_goal"] == pytest.approx(DEFAULT_NOISE_GOAL.default)


def test_a_second_refresh_with_the_same_evidence_changes_nothing(fixture: Fixture) -> None:
    """Nothing is written when the evidence is the same."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    revision = suggested(fixture)[0].revision
    change = refresh(fixture, "M 81")
    assert change.is_empty
    assert suggested(fixture)[0].revision == revision


def test_a_changed_proposal_updates_the_row_and_the_package(fixture: Fixture) -> None:
    """A new frame count updates the row (and the log says so)."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    fixture.statements["M 81"] = [more_frames(120)]
    change = refresh(fixture, "M 81")
    [package] = suggested(fixture)
    assert change.updated == [package.id]
    assert package.plan.exposures[0].count == 120
    assert package.revision == 1
    assert "updated" in [event for event, _cause in log_events(fixture)]


def test_a_target_below_the_noise_goal_gets_no_suggestion_and_loses_its_old_one(fixture: Fixture) -> None:
    """A noise at or below the goal deletes the suggestion."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    fixture.library.rows = [noise_row(DEFAULT_NOISE_GOAL.default * 0.9)]
    change = refresh(fixture, "M 81")
    assert len(change.deleted) == 1 and suggested(fixture) == []
    assert ("deleted", "the noise goal is met") in log_events(fixture)
    assert refresh(fixture, "M 81").added == []


def depth_row(value: float) -> QualityMeasurement:
    """Build the surface-brightness depth row of the M 81 stack.

    Parameters
    ----------
    value : `float`
        The depth in magnitudes per square arcsecond.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return noise_row(value).model_copy(update={"metric": DEPTH_METRIC, "definition_version": 1})


def test_a_reached_depth_goal_deletes_the_suggestion_even_above_the_noise_goal(fixture: Fixture) -> None:
    """The depth level replaces the noise goal of a galaxy with a depth."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    assert len(suggested(fixture)) == 1
    # The noise stays above the old goal; the depth now reaches Good.
    fixture.library.rows = [noise_row(3e-4), depth_row(24.8)]
    change = refresh(fixture, "M 81")
    assert len(change.deleted) == 1 and suggested(fixture) == []
    assert ("deleted", "the depth goal is met") in log_events(fixture)


def test_a_depth_below_the_goal_keeps_a_suggestion_the_noise_goal_would_end(fixture: Fixture) -> None:
    """A noise at the old goal does not end a suggestion if depth is short."""
    fixture.library.rows = [noise_row(DEFAULT_NOISE_GOAL.default * 0.9), depth_row(24.2)]
    fixture.statements["M 81"] = [more_frames(40)]
    change = refresh(fixture, "M 81")
    assert len(change.added) == 1


def test_the_chosen_level_sets_the_depth_goal(fixture: Fixture) -> None:
    """Choosing Deep makes the same depth fall short of the goal."""
    fixture.library.rows = [noise_row(3e-4), depth_row(24.8)]
    fixture.statements["M 81"] = [more_frames(40)]
    assert refresh(fixture, "M 81").added == []
    fixture.planning.packages.set_depth_goal(target_named("M 81"), "deep")
    assert len(refresh(fixture, "M 81").added) == 1


def test_the_depth_goal_is_set_and_read_through_the_planning_object(fixture: Fixture) -> None:
    """Setting a level keeps it, validates it and returns the new status."""
    fixture.library.rows = [depth_row(24.2)]
    assert fixture.planning.packages.get_depth_goal(target_named("M 81")).level.value == "good"
    status = fixture.planning.packages.set_depth_goal(target_named("M 81"), "deep")
    assert status.level.value == "deep" and status.goal_depth == pytest.approx(25.5)
    assert fixture.planning.packages.get_depth_goal(target_named("M 81")).level.value == "deep"
    with pytest.raises(InvalidArgumentError):
        fixture.planning.packages.set_depth_goal(target_named("M 81"), "excellent")
    assert fixture.planning.packages.get_depth_goal(target_named("M 81")).level.value == "deep"


def test_a_stop_rule_deletes_the_suggestion(fixture: Fixture) -> None:
    """A rule that says more frames will not help removes the suggestion."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    fixture.statements["M 81"] = [more_frames(40), stop_warning()]
    change = refresh(fixture, "M 81")
    assert len(change.deleted) == 1
    assert ("deleted", "a rule says more frames will not help") in log_events(fixture)


def test_missing_data_never_deletes_a_suggestion(fixture: Fixture) -> None:
    """Missing data leaves the suggestion alone."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    [package] = suggested(fixture)
    # The rules had no data this time.
    fixture.statements["M 81"] = [missing_data()]
    assert refresh(fixture, "M 81").is_empty
    # The report could not be built.
    fixture.report_errors.add("M 81")
    change = refresh(fixture, "M 81")
    assert change.is_empty and any("no report" in note for note in change.notes)
    fixture.report_errors.clear()
    # The noise is unknown.
    fixture.statements["M 81"] = [more_frames(40)]
    fixture.library.rows = []
    assert refresh(fixture, "M 81").is_empty
    assert [item.id for item in suggested(fixture)] == [package.id]


def test_no_noise_reading_creates_no_suggestion(fixture: Fixture) -> None:
    """Without a noise reading nothing is suggested."""
    fixture.library.rows = []
    fixture.statements["M 81"] = [more_frames(40)]
    assert refresh(fixture, "M 81").added == []


def test_a_key_held_by_a_planned_package_is_not_suggested(fixture: Fixture) -> None:
    """A planned package holding the source key blocks a suggestion."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    [package] = suggested(fixture)
    queue(fixture, tonight_package(fixture), package)
    assert listed(fixture, status="planned")[0].id == package.id
    change = refresh(fixture, "M 81")
    assert change.added == [] and suggested(fixture) == []
    assert ("promoted", "added to a package") in log_events(fixture)


def test_a_complete_package_holds_its_key_until_a_newer_stack(fixture: Fixture, clock: Clock) -> None:
    """A complete package blocks its key only until the stack is made again."""
    fixture.statements["M 81"] = [more_frames(2)]
    refresh(fixture, "M 81")
    [package] = suggested(fixture)
    queue(fixture, tonight_package(fixture), package)
    fixture.library.frames_by_target["M 81"] = frames(2)
    clock.now = NOW + timedelta(hours=5)
    assert current(fixture, package).status == "complete"
    fixture.library.rows.append(noise_row(3e-4, measured_at=NOW))
    assert refresh(fixture, "M 81").added == []
    fixture.library.rows = [row for row in fixture.library.rows if row.subject.level != SubjectLevel.STACK]
    fixture.library.rows.append(noise_row(2.5e-4, measured_at=NOW + timedelta(days=1)))
    assert len(refresh(fixture, "M 81").added) == 1


# -- Dismissal ---------------------------------------------------------------


def test_a_dismissed_suggestion_stays_hidden_until_the_evidence_changes(fixture: Fixture) -> None:
    """A dismissal holds until the evidence changes."""
    fixture.statements["M 81"] = [more_frames(118)]
    refresh(fixture, "M 81")
    [package] = suggested(fixture)
    fixture.planning.observations.update(current(fixture, package), status="dismissed")
    assert listed(fixture, status="suggested") == []
    # The same evidence: still dismissed, nothing changes.
    assert refresh(fixture, "M 81").is_empty
    assert listed(fixture, status="suggested") == []
    # A small change in the count (118 to 121) rounds to the same evidence.
    fixture.statements["M 81"] = [more_frames(121)]
    refresh(fixture, "M 81")
    assert listed(fixture, status="suggested") == []
    # A different proposal is new evidence: the suggestion comes back.
    fixture.statements["M 81"] = [more_frames(200)]
    change = refresh(fixture, "M 81")
    assert change.updated == [package.id]
    [shown] = listed(fixture, status="suggested")
    assert shown.plan.exposures[0].count == 200


def test_undismiss_brings_a_suggestion_back(fixture: Fixture) -> None:
    """Undismiss shows the package again with no new evidence."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    [package] = suggested(fixture)
    fixture.planning.observations.update(current(fixture, package), status="dismissed")
    fixture.planning.observations.update(current(fixture, package), status="suggested")
    assert [item.id for item in listed(fixture, status="suggested")] == [package.id]
    events = [event for event, _cause in log_events(fixture)]
    assert "dismissed" in events and "undismissed" in events


# -- Ranking suggestions -----------------------------------------------------


def test_the_top_three_of_each_use_become_tentative_packages_for_tonight(fixture: Fixture) -> None:
    """Tonight's top three become Tentative packages with no rows."""
    fixture.ranking = ranking("M 81", "M 13", "NGC 1", "NGC 2")
    change = refresh(fixture)
    packages = listed(fixture, status="suggested")
    assert sorted(package.target_id for package in packages) == ["M 13", "M 81", "NGC 1"]
    assert len(change.added) == 3
    for package in packages:
        assert package.plan.exposures == []
        assert (package.suggestion.use, package.suggestion.confidence) == ("imaging", "estimate")
        assert "roughly" in package.suggestion.reason
    assert [item.target_id for item in listed(fixture, order_by="gain")] == ["M 81", "M 13", "NGC 1"]
    night = current_night(NOW)
    keys = {item.suggestion.source_key for item in fixture.planning._context.butler.get_all("observation")}
    assert f"ranking|M 81|imaging|{night}" in keys
    assert refresh(fixture).added == []
    assert len(listed(fixture, status="suggested")) == 3


def test_a_best_case_is_said_in_the_ranking_suggestion(fixture: Fixture) -> None:
    """A gain that rests on an unknown floor says that it is the best case."""
    made = ranking("M 81", "M 13")
    candidates = made.lists[0].candidates
    candidates[1] = candidates[1].model_copy(update={"best_case": True})
    fixture.ranking = made
    refresh(fixture)
    reasons = {
        package.target_id: package.suggestion.reason for package in listed(fixture, status="suggested")
    }
    assert "best case" not in reasons["M 81"]
    assert "best case" in reasons["M 13"]


def test_only_a_target_near_the_top_of_the_ranking_gets_a_new_row_package(fixture: Fixture) -> None:
    """The first three may get one, later also when only they are refreshed."""

    def row_packages() -> list[str]:
        """List the targets that have a suggested package with rows.

        Returns
        -------
        target_ids : `list` [`str`]
            The targets.
        """
        return [p.target_id for p in listed(fixture, status="suggested") if p.plan.exposures]

    fixture.statements = {"M 81": [more_frames()]}
    fixture.ranking = ranking("NGC 1", "NGC 2", "NGC 3", "M 81")
    refresh(fixture)
    fixture.planning.packages.record_suggestions([target_named("M 81")])
    assert row_packages() == []

    fixture.statements = {}
    fixture.ranking = ranking("M 81")
    refresh(fixture)
    fixture.statements = {"M 81": [more_frames()]}
    fixture.planning.packages.record_suggestions([target_named("M 81")])
    assert row_packages() == ["M 81"]


def test_a_ranking_suggestion_is_removed_when_it_falls_out_of_the_top(fixture: Fixture) -> None:
    """A target that drops out of tonight's top three loses its suggestion."""
    fixture.ranking = ranking("M 81", "M 13", "NGC 1")
    refresh(fixture)
    fixture.ranking = ranking("M 81", "M 13", "NGC 2")
    change = refresh(fixture)
    remaining = {package.target_id for package in listed(fixture, status="suggested")}
    assert remaining == {"M 81", "M 13", "NGC 2"} and len(change.deleted) == 1


def test_ranking_suggestions_expire_after_their_night(fixture: Fixture, clock: Clock) -> None:
    """A ranking suggestion is deleted once its night has ended."""
    fixture.ranking = ranking("M 81")
    refresh(fixture)
    clock.now = NOW + timedelta(days=1)
    change = refresh(fixture, "M 81")
    assert len(change.deleted) == 1
    assert listed(fixture, status="suggested") == []
    assert ("deleted", "the night ended") in log_events(fixture)


def test_a_failed_ranking_leaves_ranking_suggestions_alone(fixture: Fixture) -> None:
    """A failed ranking deletes nothing (missing data)."""
    fixture.ranking = ranking("M 81")
    refresh(fixture)
    fixture.ranking = None
    change = refresh(fixture)
    assert change.deleted == [] and any("No ranking" in note for note in change.notes)
    assert len(listed(fixture, status="suggested")) == 1


def test_ranking_skips_a_target_already_queued_tonight_and_a_held_key(fixture: Fixture) -> None:
    """A queued target or a held key is not suggested."""
    held = fixture.planning.observations.create(target_named("M 81"))
    tonight = tonight_package(fixture)
    queue(fixture, tonight, held)
    fixture.ranking = ranking("M 81", "M 13")
    refresh(fixture)
    targets = {package.target_id for package in listed(fixture, status="suggested")}
    assert targets == {"M 13"}


# -- Calibration suggestions -------------------------------------------------


def test_a_calibration_statement_adds_a_checklist_item_merged_by_key(fixture: Fixture) -> None:
    """A rule that makes a checklist item adds it to tonight's session once."""
    tonight = tonight_package(fixture)
    fixture.statements["M 81"] = [flats_noisy()]
    fixture.statements["M 13"] = [flats_noisy()]
    change = refresh(fixture)
    stored = fixture.planning.packages.get(tonight.id)
    assert [item.rule for item in stored.checklist] == ["master_flat_noisy"]
    assert stored.checklist[0].label == "The master flat is noisy."
    assert change.checklist_item_ids == [stored.checklist[0].item_id]
    again = refresh(fixture)
    assert again.checklist_item_ids == []
    assert len(fixture.planning.packages.get(tonight.id).checklist) == 1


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


def test_a_calibration_statement_without_a_session_leaves_a_note(fixture: Fixture) -> None:
    """With no session tonight, nothing is added and the note says why."""
    fixture.statements["M 81"] = [flats_noisy()]
    change = refresh(fixture, "M 81")
    assert change.checklist_item_ids == []
    assert any("no package" in note for note in change.notes)


# -- The log ----------------------------------------------------------------


def test_the_suggestion_log_can_be_read_for_one_target(fixture: Fixture) -> None:
    """The log lists lines newest first and can be narrowed to a target."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    assert len(list(fixture.planning.packages.query_suggestion_log(target=target_named("M 81")))) == 1
    assert list(fixture.planning.packages.query_suggestion_log(target=target_named("M 13"))) == []


def test_a_write_over_a_changed_suggestion_is_refused(fixture: Fixture) -> None:
    """A refresh never overwrites or deletes what the user just changed."""
    fixture.statements["M 81"] = [more_frames(40)]
    refresh(fixture, "M 81")
    [shown] = suggested(fixture)
    butler = fixture.planning._context.butler
    [as_read] = butler.get_all("observation")
    fixture.planning.observations.update(shown, status="planned")
    writer = suggestion_tasks.ObservationWriter(butler, NOW, ObservationChange())
    with pytest.raises(ConflictError):
        writer.delete(as_read, "the test asks")
    with pytest.raises(ConflictError):
        writer.update(as_read, as_read.revision)
    assert current(fixture, shown).status == "planned"


def test_a_refresh_records_the_nights_that_ekos_ran(fixture: Fixture, clock: Clock) -> None:
    """Frames with no observation get one, and the result names it."""
    fixture.library.frames_by_target["M 81"] = frames(2)
    clock.now = NOW + timedelta(hours=5)
    change = refresh(fixture, "M 81")
    [observation] = listed(fixture)
    assert change.recorded == [observation.id]
    assert observation.captured.frame_count == 2
    assert refresh(fixture, "M 81").is_empty
