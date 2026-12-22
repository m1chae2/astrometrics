"""Purpose: Tests for the target dataset report built from stored measurements.

Description: Builds a small made-up library (a target with 32 frames over three
nights, two of them set aside, one stack, an empty calibration library) behind
fakes of the science library, and checks the report as a whole: the summary of
the capture setting, the plain-rule statement for the stack (which needs the
stack tied to its setting through the frame weights), the frames-lost warning
with its set-aside evidence, the cost of low altitude, the missing calibration
frames, how many more frames to take, the explicit missing-data statements, the
checklist return, the starting point for a target with no frames, and that
nothing is stored.
"""

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration, Astrometrics, CaptureSetting, Stack, Target
from astrometricslib._internal.frames import frame_subject_id
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, StoredCaptureSetting
from astrometricslib.arguments import Page
from astrometricslib.models.target import FrameCapture, FramePointing, FrameRecord, TargetCatalogValues
from astrometricslib.reports import (
    MeasurementStatus,
    QualityMeasurement,
    SetAsideFrame,
    SubjectLevel,
)
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.quality.efficiency import ScienceGoal
from wayfindinglib.models.quality.statements import ActionClass, Confidence, Severity, StatementKind
from wayfindinglib.models.session.observation_session import (
    ChecklistItem,
    ObservationSession,
    QueuedObservationPackage,
    StartTimeMode,
)
from wayfindinglib.tasks.planning_tasks import target_report_tasks
from wayfindinglib.tasks.planning_tasks.target_report_inputs import assign_stacks_to_settings
from wayfindinglib.tasks.planning_tasks.target_report_tasks import build_target_dataset_report
from wayfindinglib.test.camera_profile_support import NO_CAMERAS, no_camera_profiles_calibration

NOW = datetime(2026, 10, 20, 22, 0, tzinfo=UTC)
SETTING = CaptureSetting(
    camera="ASI533MM Pro",
    telescope="RC8",
    pixel_scale_arcsec=1.0,
    filter_name="L",
    exposure_s=60.0,
    gain=100,
    offset=50,
    binning=1,
)
NIGHT_STARTS = [datetime(2026, 10, day, 4, 0, tzinfo=UTC) for day in (1, 2, 3)]
STACK_ID = "T/T_stack.fits"
MOVED = "frame moved to _excluded/"


def _count_row(row: dict[str, Any]) -> SimpleNamespace:
    """Turn a counts row written with the table's keys into a library row.

    Parameters
    ----------
    row : `dict` [`str`, `Any`]
        A row with ``camera``, ``iso``, ``offset``, ``binning``,
        ``temperature_c``, ``exposure``, ``filter`` and ``count``.

    Returns
    -------
    row : `types.SimpleNamespace`
        The row with the fields of a ``calibration.query`` row.
    """
    return SimpleNamespace(
        camera=row.get("camera"),
        gain=row.get("gain"),
        offset=row.get("offset"),
        binning=row.get("binning"),
        temperature_c=row.get("temperature_c"),
        exposure_s=row.get("exposure_s"),
        filter_name=row.get("filter"),
        count=row.get("count", 0),
    )


class _FakeQuality:
    """Answers ``quality.records`` reads from a list of rows."""

    def __init__(self, rows: list[QualityMeasurement], settings: dict[int, CaptureSetting]) -> None:
        """Hold the rows and the settings.

        Parameters
        ----------
        rows : `list` [`QualityMeasurement`]
            Every stored row.
        settings : `dict` [`int`, `CaptureSetting`]
            The capture settings by id.
        """
        self._rows = rows
        self._settings = settings

    def set_aside_frames(self, target_id: str) -> list[Any]:
        """List the frames in the ``_excluded`` folders (none in this fake).

        Parameters
        ----------
        target_id : `str`
            The target.

        Returns
        -------
        frames : `list`
            Always empty.
        """
        return []

    def query(self, **filters: Any) -> Page:
        """Filter the rows the way the store does.

        Parameters
        ----------
        **filters
            The query arguments. ``metric``, ``level``, ``target`` and
            ``camera`` are applied; the others are accepted and ignored.

        Returns
        -------
        answer : `Page`
            The matching rows.
        """
        rows = self._rows
        if filters.get("metric"):
            rows = [row for row in rows if row.metric == filters["metric"]]
        if filters.get("level"):
            rows = [row for row in rows if row.subject.level.value == filters["level"]]
        if filters.get("target"):
            rows = [row for row in rows if row.subject.target_id == filters["target"].id]
        if filters.get("camera"):
            rows = [
                row
                for row in rows
                if self._settings.get(row.subject.capture_setting_id or -1, SETTING).camera
                == filters["camera"]
            ]
        return Page.of(list(rows))

    def get_metrics(self, checkpoint: str | None = None) -> list[Any]:
        """Give the registered metrics, from the real registry.

        Returns
        -------
        metrics : `list` [`MetricSpec`]
            The declarations.
        """
        return Astrometrics().quality.records.get_metrics(checkpoint)

    def get_capture_settings(self, ids: list[int] | None = None) -> list[StoredCaptureSetting]:
        """Give the settings, or the ones asked for.

        Parameters
        ----------
        ids : `list` [`int`], optional
            Only these ids.

        Returns
        -------
        settings : `list` [`StoredCaptureSetting`]
            The settings with their ids.
        """
        return [
            StoredCaptureSetting(id=key, setting=value)
            for key, value in sorted(self._settings.items())
            if ids is None or key in ids
        ]


class _Library:
    """A made-up library: one target, its rows and its calibration rows."""

    def __init__(
        self,
        darks: list[dict] | None = None,
        flats: list[dict] | None = None,
        noise_over_predicted: float | None = 1.1,
    ) -> None:
        """Build the library.

        Parameters
        ----------
        darks, flats : `list` [`dict`], optional
            The calibration library's rows. Empty by default.
        noise_over_predicted : `float` or `None`, optional
            The stack's measured noise over its predicted noise. No row with
            ``None``.
        """
        self.rows: list[QualityMeasurement] = []
        self.noise_over_predicted = noise_over_predicted
        self._next_id = 0
        self.target = self._build_target()
        self.set_aside = self._set_aside_frames()
        self.rows.extend(self._stack_rows())
        self.quality = SimpleNamespace(records=_FakeQuality(self.rows, {1: SETTING}))
        self.targets = SimpleNamespace(
            get=lambda target_id, required=False: self.target if target_id == "T" else None,
            frames=SimpleNamespace(
                get_set_aside=lambda target: self.quality.records.set_aside_frames(
                    getattr(target, "id", None)
                )
            ),
        )
        self.processing = SimpleNamespace()
        rows_by_kind = {"dark": darks or [], "flat": flats or []}
        self.calibration = SimpleNamespace(
            query=lambda kind=None, **_arguments: [_count_row(row) for row in rows_by_kind.get(kind, [])],
            get_profile=no_camera_profiles_calibration().get_profile,
        )
        self.config = NO_CAMERAS
        self.observatories = SimpleNamespace(
            configurations=SimpleNamespace(get_default=lambda: SimpleNamespace(id="setup", name="My rig"))
        )

    def _row(
        self,
        metric: str,
        value: float | None,
        subject_id: str,
        *,
        level: SubjectLevel = SubjectLevel.FRAME,
        version: int = 1,
        night: str | None = None,
        setting_id: int | None = 1,
        run_id: str = "frame-run",
        sample_count: int | None = None,
        at: datetime = NOW,
        action_taken: str | None = None,
    ) -> QualityMeasurement:
        """Build one stored row with a fresh row id.

        Returns
        -------
        row : `QualityMeasurement`
            The row.
        """
        self._next_id += 1
        return QualityMeasurement(
            metric=metric,
            definition_version=version,
            subject=QualitySubject(
                level=level,
                subject_id=subject_id,
                target_id="T",
                observing_night_id=night,
                capture_setting_id=setting_id,
            ),
            status=MeasurementStatus.MEASURED,
            value=value,
            sample_count=sample_count,
            action_taken=action_taken,
            origin=MeasurementOrigin.MEASURED,
            run_id=run_id,
            measured_at=at,
            row_id=self._next_id,
        )

    def _path(self, index: int) -> str:
        """Name the file of a frame.

        Parameters
        ----------
        index : `int`
            The frame's number.

        Returns
        -------
        path : `str`
            A path in the library's layout.
        """
        return f"/data/lights/T/RC8/ASI533MM Pro/f{index:03d}.fits"

    def _build_target(self) -> Target:
        """Make the target, its frame records and the frames' rows.

        Frames 0 to 9 are from the first night, taken low (25 degrees) with
        wide stars; the others are higher and sharper. Frames 30 and 31 are
        later set aside.

        Returns
        -------
        target : `Target`
            The target.
        """
        frames = []
        for index in range(32):
            night_index = 0 if index < 10 else 1 if index < 20 else 2
            start = NIGHT_STARTS[night_index] + timedelta(minutes=2 * index)
            if index >= 30:
                night_index = 2
            subject_id = frame_subject_id(self._path(index), "T")
            night = start.strftime("%Y-%m-%d")
            frames.append(
                FrameRecord(
                    path=self._path(index),
                    configuration_id="setup",
                    capture=FrameCapture(
                        exposure_s=60,
                        started_at=start.timestamp(),
                        camera="ASI533MM Pro",
                        sensor_temperature_c=-10.0,
                        binning=1,
                    ),
                    pointing=FramePointing(altitude_deg=25.0 if night_index == 0 else 55.0),
                )
            )
            width = 4.5 if night_index == 0 else 3.0
            for metric, value, version in (
                ("frame.star_width_effective_arcsec", width, 1),
                ("frame.star_width_moffat_arcsec", width - 0.1, 1),
                ("frame.sky_rate_e_per_s_per_px", 0.5, 3),
                ("frame.sky_noise_e", (0.5 * 60.0) ** 0.5, 3),
                ("frame.read_noise_e", 3.0, 2),
                ("frame.star_elongation", 1.05, 1),
            ):
                self.rows.append(self._row(metric, value, subject_id, version=version, night=night))
        return Target(
            id="T",
            sky=SkyCoord("09:55:33", "+69:03:55", unit=("hourangle", "deg")),
            catalog=TargetCatalogValues(object_type="G"),
            frames=frames,
            stacks=[Stack(configuration_id="setup", stacked_image="/data/stacks/lights/T/T_stack.fits")],
        )

    def _set_aside_frames(self) -> list[SetAsideFrame]:
        """Make the two set-aside frames and their set-aside rows.

        Returns
        -------
        frames : `list` [`SetAsideFrame`]
            The frames the stacker moved.
        """
        moved = []
        for index in (30, 31):
            subject_id = frame_subject_id(self._path(index), "T")
            for metric, value in (
                ("frame.set_aside_sky_median_adu", 900.0),
                ("frame.detected_region_count", 3.0),
            ):
                self.rows.append(
                    self._row(
                        metric,
                        value,
                        subject_id,
                        night="2026-10-03",
                        action_taken=MOVED if metric == "frame.set_aside_sky_median_adu" else None,
                    )
                )
            moved.append(
                SetAsideFrame(
                    file=f"f{index:03d}.fits",
                    originalPath=self._path(index),
                    kind="clouded",
                    reason="few stars",
                    starCount=3,
                    typicalStarCount=120.0,
                    skyMedianAdu=900.0,
                )
            )
        return moved

    def _stack_rows(self) -> list[QualityMeasurement]:
        """Make the rows of the one stack, which holds frames 0 to 29.

        Returns
        -------
        rows : `list` [`QualityMeasurement`]
            The stack-level rows and the 30 frame weights.
        """
        values: list[tuple[str, float | None, int]] = [
            ("stacking.frames_stacked_count", 30.0, 2),
            ("stacking.group_brightest_star_peak_fraction", 2.0, 1),
            ("stacking.effective_time_s", 1800.0, 1),
        ]
        if self.noise_over_predicted is not None:
            values.append(("stacking.measured_to_predicted_noise_ratio", self.noise_over_predicted, 1))
        return [
            self._row(
                metric,
                value,
                STACK_ID,
                level=SubjectLevel.STACK,
                version=version,
                setting_id=None,
                run_id="r1",
            )
            for metric, value, version in values
        ] + [
            self._row(
                "stacking.frame_weight",
                1.0,
                frame_subject_id(self._path(index), "T"),
                setting_id=None,
                run_id="r1",
            )
            for index in range(30)
        ]


@pytest.fixture
def isolated_butler(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> DiskButler:
    """Build a DiskButler backed by a fully isolated temporary database.

    Returns
    -------
    butler : `DiskButler`
        The butler.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return DiskButler(app_config=config)


def _report(library: _Library, butler: DiskButler) -> Any:
    """Build the report for the library's target.

    Returns
    -------
    report : `TargetDatasetReport`
        The report.
    """
    return build_target_dataset_report(
        library.target,
        astrometrics=attach_library_versions(library, butler.config),
        butler=butler,
        config=butler.config,
        at=NOW,
    )


def _of_rule(report: Any, rule: str) -> list[Any]:
    """Pick the statements of one rule.

    Returns
    -------
    statements : `list`
        The statements whose rule is `rule`.
    """
    return [statement for statement in report.statements if statement.rule == rule]


def test_the_report_summarizes_the_one_capture_setting(isolated_butler: DiskButler) -> None:
    """32 frames, 2 set aside, 3 nights, with a loss account."""
    report = _report(_Library(), isolated_butler)
    assert len(report.capture_settings) == 1
    summary = report.capture_settings[0]
    assert summary.capture_setting == SETTING
    assert summary.frames_taken == 32
    assert summary.frames_set_aside == 2
    assert summary.nights == 3
    assert summary.captured_s == pytest.approx(32 * 60.0)
    assert summary.weight_effective_s == pytest.approx(1800.0)
    assert summary.loss_account is not None
    assert summary.loss_account.reference_name.startswith("baseline:")
    assert report.starting_point is None
    assert report.target_id == "T"


def test_the_stack_is_tied_to_its_setting_through_its_frame_weights(isolated_butler: DiskButler) -> None:
    """The overexposure rule reads a stack row, so the map must work."""
    report = _report(_Library(), isolated_butler)
    overexposed = _of_rule(report, "overexposed_setting")
    assert len(overexposed) == 1
    assert overexposed[0].kind == StatementKind.WARNING
    assert overexposed[0].capture_setting == SETTING
    assert report.needs_attention.warning_count >= 1
    assert report.needs_attention.worst_severity == Severity.WARNING


def test_frames_lost_cites_the_set_aside_rows(isolated_butler: DiskButler) -> None:
    """Two of 32 frames is 6%: the warning cites the set-aside rows."""
    library = _Library()
    report = _report(library, isolated_butler)
    lost = _of_rule(report, "frames_lost")
    assert len(lost) == 1
    assert lost[0].message == "2 of 32 frames were set aside (frame moved to _excluded/ 2)."
    moved_ids = {frame_subject_id(library._path(index), "T") for index in (30, 31)}
    set_aside_ids = {
        row.row_id
        for row in library.rows
        if row.metric.startswith("frame.set_aside")
        or row.metric == "frame.detected_region_count"
        or (row.metric == "frame.star_elongation" and row.subject.subject_id in moved_ids)
    }
    assert {reference.row_id for reference in lost[0].evidence} == set_aside_ids


def test_low_frames_make_an_altitude_cost_statement(isolated_butler: DiskButler) -> None:
    """The first night was low and blurry; it lost more than 15%."""
    report = _report(_Library(), isolated_butler)
    cost = _of_rule(report, "altitude_cost")
    assert len(cost) == 1
    assert cost[0].action_class == ActionClass.SCHEDULING
    assert "Frames below 30 degrees" in cost[0].message


def test_an_empty_calibration_library_gives_a_dark_and_a_flat_gap(isolated_butler: DiskButler) -> None:
    """With no darks or flats, both are asked for."""
    report = _report(_Library(), isolated_butler)
    gaps = _of_rule(report, "calibration_gap")
    assert sorted(statement.proposed_action.calibration_frame_type for statement in gaps) == ["dark", "flat"]
    dark = next(s for s in gaps if s.proposed_action.calibration_frame_type == "dark")
    assert (
        dark.message == "Take darks at gain 100, offset 50, bin 1, 60 s, -10 C: none in the library matches."
    )


def test_a_matching_calibration_library_gives_no_gap(isolated_butler: DiskButler) -> None:
    """A dark and a flat that match leave no calibration statement."""
    dark = {
        "camera": "ASI533MM Pro",
        "gain": "100",
        "offset": 50.0,
        "binning": "1x1",
        "temperature_c": -10.0,
        "exposure_s": 60.0,
        "count": 20,
    }
    flat = {
        "camera": "ASI533MM Pro",
        "filter": "L",
        "gain": "100",
        "offset": 50.0,
        "binning": "1x1",
        "count": 30,
    }
    report = _report(_Library([dark], [flat]), isolated_butler)
    assert _of_rule(report, "calibration_gap") == []


def test_more_frames_proposes_as_much_exposure_again(isolated_butler: DiskButler) -> None:
    """The stack holds 1800 s, so 1800 s more is proposed, in longer frames."""
    (more,) = _of_rule(_report(_Library(), isolated_butler), "more_frames")

    assert more.kind == StatementKind.RECOMMENDATION
    assert more.confidence == Confidence.DESIGN_ESTIMATE
    assert more.capture_setting == SETTING
    assert "which cuts the noise by about 23%" in more.message
    assert "best case" not in more.message
    assert more.proposed_action.exposure_s == pytest.approx(170.0)
    assert "limited by read noise" in more.reason
    assert more.proposed_action.frame_count == 11
    assert more.expected_effect.wall_clock_s > 11 * 170.0
    assert [reference.row_id for reference in more.evidence]


def test_more_frames_says_when_it_is_the_best_case(isolated_butler: DiskButler) -> None:
    """A stack whose noise floor is not known says so beside the number."""
    (more,) = _of_rule(_report(_Library(noise_over_predicted=None), isolated_butler), "more_frames")

    assert more.kind == StatementKind.RECOMMENDATION
    assert "This is the best case" in more.message


def test_a_high_noise_floor_warns_in_place_of_a_count(isolated_butler: DiskButler) -> None:
    """More frames barely help a stack twice as noisy as predicted."""
    report = _report(_Library(noise_over_predicted=2.0), isolated_butler)

    assert _of_rule(report, "more_frames") == []
    (stop,) = _of_rule(report, "more_frames_will_not_help")
    assert stop.kind == StatementKind.WARNING
    assert stop.proposed_action is None and stop.evidence
    assert "Check the flats and darks" in stop.message


def test_a_stack_of_another_setup_is_not_forecast(isolated_butler: DiskButler) -> None:
    """The report says that nothing is known for the setup in use."""
    library = _Library()
    library.target.stacks[0].configuration_id = "old setup"
    for frame in library.target.frames:
        frame.configuration_id = "old setup"

    report = _report(library, isolated_butler)

    (more,) = _of_rule(report, "more_frames")
    assert more.kind == StatementKind.INSUFFICIENT_DATA
    assert "My rig" in more.reason
    assert any("another setup than the one in use: 1." in note for note in report.notes)


def test_a_star_is_not_asked_for_more_frames(isolated_butler: DiskButler) -> None:
    """More exposure gives a star no deeper picture."""
    library = _Library()
    library.target.catalog = TargetCatalogValues(object_type="dS*")

    report = _report(library, isolated_butler)

    assert _of_rule(report, "more_frames") == []
    assert _of_rule(report, "more_frames_will_not_help") == []


def test_each_setting_states_its_own_science_goal(isolated_butler: DiskButler) -> None:
    """Decision U2: a grating setting and an imaging setting have two goals."""
    library = _Library()
    grating = SETTING.model_copy(update={"filter_name": "Star Analyzer 200"})
    for row in library.rows:
        if row.subject.level == SubjectLevel.FRAME and row.subject.subject_id.endswith((
            "f020.fits",
            "f021.fits",
        )):
            row.subject.capture_setting_id = 2
    library.quality = SimpleNamespace(records=_FakeQuality(library.rows, {1: SETTING, 2: grating}))

    report = _report(library, isolated_butler)

    goals = {summary.capture_setting.filter_name: summary.science_goal for summary in report.capture_settings}
    assert goals["L"] == ScienceGoal.FAINT_POINT_SOURCE
    assert goals["Star Analyzer 200"] == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION
    stated = [s for s in report.statements if s.capture_setting == SETTING and "science_goal" in s.values]
    assert stated
    assert all(s.values["science_goal"] == "faint_point_source" for s in stated)


def _store_guide_samples(library: _Library, butler: DiskButler, error_arcsec: float) -> None:
    """Store a guide log that covers every night of the library's frames.

    Parameters
    ----------
    library : `_Library`
        The library whose frames set the nights.
    butler : `DiskButler`
        The storage; the samples go into its control records.
    error_arcsec : `float`
        The right-ascension error of every sample.
    """
    by_night: dict[str, list[float]] = {}
    for frame in library.target.frames:
        night = frame.capture.started_at.strftime("%Y-%m-%d")
        by_night.setdefault(night, []).append(frame.capture.started_at.timestamp())
    samples = []
    for night, starts in by_night.items():
        for second in range(int(min(starts)) - 10, int(max(starts)) + 70, 2):
            samples.append({
                "timestamp": float(second),
                "dra": error_arcsec,
                "ddec": 0.0,
                "session_id": night,
                "source": "ekos_guide_log",
            })
    butler.control_records.record_guiding_samples(samples)


def test_loose_guiding_makes_the_guiding_limits_exposure_statement(
    isolated_butler: DiskButler,
) -> None:
    """Decision U3: a guide error too big for the star width is reported."""
    library = _Library()
    _store_guide_samples(library, isolated_butler, error_arcsec=2.0)

    report = _report(library, isolated_butler)

    (statement,) = _of_rule(report, "guiding_limits_exposure")
    assert statement.kind == StatementKind.RECOMMENDATION
    assert statement.message.startswith("At 60 s only 0% of frames stay sharp")
    assert statement.values["allowed_guide_rms_arcsec"] > 0.0


def test_good_guiding_makes_no_guiding_statement(isolated_butler: DiskButler) -> None:
    """A quiet guide log keeps the rule silent."""
    library = _Library()
    _store_guide_samples(library, isolated_butler, error_arcsec=0.05)

    report = _report(library, isolated_butler)

    assert _of_rule(report, "guiding_limits_exposure") == []


def test_no_guide_log_says_what_is_missing(isolated_butler: DiskButler) -> None:
    """Without guide samples the rule is an insufficient-data statement."""
    report = _report(_Library(), isolated_butler)

    (statement,) = _of_rule(report, "guiding_limits_exposure")
    assert statement.kind == StatementKind.INSUFFICIENT_DATA
    assert "guide samples" in statement.reason


def test_missing_data_is_said_not_skipped(isolated_butler: DiskButler) -> None:
    """The flat rules have no rows here, so they say what is missing."""
    report = _report(_Library(), isolated_butler)
    missing = [s for s in report.statements if s.kind == StatementKind.INSUFFICIENT_DATA]
    assert missing
    assert all(statement.reason.strip() for statement in missing)
    assert any(statement.rule == "flat_noise_limits_stack" for statement in missing)


def test_statements_come_in_priority_order(isolated_butler: DiskButler) -> None:
    """Warnings first, then recommendations, then missing data."""
    report = _report(_Library(), isolated_butler)
    order = {StatementKind.WARNING: 0, StatementKind.RECOMMENDATION: 1, StatementKind.CONSTRAINT: 2}
    ranks = [order.get(statement.kind, 3) for statement in report.statements]
    assert ranks == sorted(ranks)


def _plan_with_ticked_item(ticked_at: datetime) -> ObservationSession:
    """Build a stored plan for the target with one ticked checklist item.

    Parameters
    ----------
    ticked_at : `datetime`
        When the item was ticked.

    Returns
    -------
    session : `ObservationSession`
        The plan.
    """
    return ObservationSession(
        id="plan-1",
        night_date=date(2026, 10, 20),
        site_profile_id="default",
        telescope_id="t",
        camera_id="c",
        queue=[
            QueuedObservationPackage(
                id="q1",
                observation_package_id="p1",
                target_id="T",
                start_time_mode=StartTimeMode.SOONEST,
            )
        ],
        checklist=[ChecklistItem(rule="overexposed_setting", capture_setting=SETTING, ticked_at=ticked_at)],
    )


def test_a_ticked_item_comes_back_when_newer_measurements_still_trip_the_rule(
    isolated_butler: DiskButler,
) -> None:
    """A row measured after the tick still trips the rule: it comes back."""
    isolated_butler.put(
        _plan_with_ticked_item(NOW - timedelta(days=2)), "observation_session", {"session_id": "plan-1"}
    )
    report = _report(_Library(), isolated_butler)
    returned = _of_rule(report, "overexposed_setting")[0]
    assert returned.checklist_return is not None
    assert returned.checklist_return.item_id
    assert "still fires" in returned.checklist_return.reason


def test_a_ticked_item_does_not_come_back_on_measurements_older_than_the_tick(
    isolated_butler: DiskButler,
) -> None:
    """A row measured before the tick says nothing about the fix."""
    isolated_butler.put(
        _plan_with_ticked_item(NOW + timedelta(days=1)), "observation_session", {"session_id": "plan-1"}
    )
    report = _report(_Library(), isolated_butler)
    assert _of_rule(report, "overexposed_setting")[0].checklist_return is None


def test_a_report_stores_nothing(isolated_butler: DiskButler) -> None:
    """Reading the report writes no session, package or site."""
    before = len(isolated_butler.get_all("observation_session"))
    _report(_Library(), isolated_butler)
    assert len(isolated_butler.get_all("observation_session")) == before
    assert isolated_butler.get("site_profile", {"id": "default"}) is None


def test_a_target_with_no_frames_gets_a_starting_point_that_says_why_it_is_empty(
    isolated_butler: DiskButler,
) -> None:
    """With no camera in the catalog, the starting point gives a reason."""
    library = _Library()
    library.rows.clear()
    library.set_aside = []
    library.target = Target(id="T", sky=SkyCoord("09:55:33", "+69:03:55", unit=("hourangle", "deg")))
    report = _report(library, isolated_butler)
    assert report.capture_settings == []
    assert report.starting_point is not None
    assert report.starting_point.exposure_s is None
    assert "camera" in report.starting_point.exposure_reason
    assert report.starting_point.confidence == Confidence.DESIGN_ESTIMATE


def test_a_stack_of_two_settings_goes_to_the_setting_with_most_frames() -> None:
    """The assignment follows the majority of member frames."""
    library = _Library()
    # Give the last 10 frames a second setting.
    second = SETTING.model_copy(update={"exposure_s": 120.0})
    for row in library.rows:
        if row.subject.level == SubjectLevel.FRAME and row.subject.subject_id.endswith(("f020.fits",)):
            row.subject.capture_setting_id = 2
    members = {STACK_ID: [frame_subject_id(library._path(index), "T") for index in range(30)]}
    assignment, notes = assign_stacks_to_settings(library.rows, {1: SETTING, 2: second}, members)
    assert assignment == {STACK_ID: 1}
    assert any("2 capture settings" in note for note in notes)


def test_the_starting_point_follows_the_equipments_own_sky_and_read_noise(
    isolated_butler: DiskButler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new target gets the sky-dominated exposure from the library's frames.

    The library frames have a sky of 0.5 e/s/px (Moon included, since five
    nights for a sky model do not exist) and a read noise of 3 e, so the
    exposure is ceil(9 * 3**2 / 0.5) = 162 s. The cap is not computed, and
    the reason names the missing zero point.
    """
    import wayfindinglib.data_access.equipment_catalog_reader as reader

    monkeypatch.setattr(
        reader,
        "get_equipment_catalog",
        lambda config: SimpleNamespace(active_camera=lambda: SimpleNamespace(name="ASI533MM Pro")),
    )
    library = _Library()
    library.set_aside = []
    new_target = Target(id="NEW", sky=SkyCoord("09:55:33", "+69:03:55", unit=("hourangle", "deg")))
    report = build_target_dataset_report(
        new_target,
        astrometrics=attach_library_versions(library, isolated_butler.config),
        butler=isolated_butler,
        config=isolated_butler.config,
        at=NOW,
    )
    point = report.starting_point
    assert point is not None
    assert point.exposure_s == pytest.approx(162.0)
    assert point.capture_setting == SETTING
    assert point.clipping_cap_s is None
    assert "zero point" in point.clipping_cap_reason
    assert "Moon included" in point.exposure_reason
    assert point.confidence == Confidence.DESIGN_ESTIMATE


def _framed_target(target_id: str, filters: list[str]) -> Target:
    """Build a target whose light frames use the given filters.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    filters : `list` [`str`]
        One filter name for each light frame.

    Returns
    -------
    target : `Target`
        The target.
    """
    frames = [
        FrameRecord(
            path=f"/data/lights/{target_id}/RC8/Cam/f{index}.fits",
            capture=FrameCapture(filter=name, exposure_s=30),
        )
        for index, name in enumerate(filters)
    ]
    return Target(id=target_id, frames=frames)


def test_the_science_goal_follows_the_filters_and_the_catalog_type() -> None:
    """Spectral frames, a Messier id and a plain star give three goals."""
    from wayfindinglib.analytics.result_quality.science_goal import science_goal_for_target
    from wayfindinglib.models.quality.efficiency import ScienceGoal

    spectral = science_goal_for_target(_framed_target("Vega", ["SPEC", "SPEC", "Luminance"]))
    extended = science_goal_for_target(_framed_target("M 81", ["Luminance", "Luminance"]))
    star = science_goal_for_target(_framed_target("Vega", ["Luminance", "Luminance"]))
    assert spectral == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION
    assert extended == ScienceGoal.EXTENDED_OBJECT
    assert star == ScienceGoal.FAINT_POINT_SOURCE


def test_the_natural_goals_say_what_is_missing_when_no_calibration_exists() -> None:
    """Spectroscopy and photometry give insufficient_data with the reason."""
    from wayfindinglib.models.quality.efficiency import ScienceGoal
    from wayfindinglib.tasks.planning_tasks.target_report_tasks import _natural_goal_statements

    spectral = _natural_goal_statements(ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION, [], False)
    assert [statement.rule for statement in spectral] == ["spectrum_snr"]
    assert spectral[0].kind == StatementKind.INSUFFICIENT_DATA
    assert "class gap" in spectral[0].reason
    photometry = _natural_goal_statements(ScienceGoal.FAINT_POINT_SOURCE, [], True)
    assert [statement.rule for statement in photometry] == ["photometry_precision"]
    assert "catalog amplitude" in photometry[0].reason
    assert _natural_goal_statements(ScienceGoal.FAINT_POINT_SOURCE, [], False) == []


def _busy_library() -> _Library:
    """Build a library with 3 capture settings, 500 frames and every metric.

    The made-up target has 500 frames over three exposures. Each frame has a
    row of every registered frame-level metric, and the stack has a row of
    every registered metric of the other levels, so the context section has
    its largest possible size.

    Returns
    -------
    library : `_Library`
        The busy library.
    """
    library = _Library()
    settings = {
        1: SETTING,
        2: SETTING.model_copy(update={"exposure_s": 30.0}),
        3: SETTING.model_copy(update={"exposure_s": 120.0}),
    }
    library.quality = SimpleNamespace(records=_FakeQuality(library.rows, settings))
    registered = Astrometrics().quality.records.get_metrics()
    frames = []
    for index in range(32, 532):
        setting_id = 1 + index % 3
        start = NIGHT_STARTS[index % 3] + timedelta(minutes=index)
        path = library._path(index)
        subject_id = frame_subject_id(path, "T")
        frames.append(
            FrameRecord(
                path=path,
                capture=FrameCapture(
                    exposure_s=str(int(settings[setting_id].exposure_s)),
                    started_at=start.timestamp(),
                    camera="ASI533MM Pro",
                    sensor_temperature_c=-10.0,
                    binning=1,
                ),
                pointing=FramePointing(altitude_deg=45.0),
            )
        )
        for summary in registered:
            if summary.levels[0] != SubjectLevel.FRAME:
                continue
            library.rows.append(
                library._row(
                    summary.name,
                    1.5,
                    subject_id,
                    version=summary.definition_version,
                    night=start.strftime("%Y-%m-%d"),
                    setting_id=setting_id,
                )
            )
    for summary in registered:
        if summary.levels[0] != SubjectLevel.FRAME:
            library.rows.append(
                library._row(
                    summary.name,
                    2.5,
                    STACK_ID,
                    level=summary.levels[0],
                    version=summary.definition_version,
                    setting_id=None,
                )
            )
    library.target = Target(
        id="T",
        sky=SkyCoord("09:55:33", "+69:03:55", unit=("hourangle", "deg")),
        frames=[*library.target.frames, *frames],
    )
    return library


MCP_REPLY_LIMIT = 40_000
"""The reply limit of the MCP tools, which cut a longer reply."""


def test_a_busy_target_gives_a_full_report_longer_than_the_mcp_reply_limit(
    isolated_butler: DiskButler,
) -> None:
    """The library keeps everything, even when the MCP reply would be cut."""
    full = _report(_busy_library(), isolated_butler)
    assert full.context_omitted_reason is None
    assert all(statement.evidence_omitted_count == 0 for statement in full.statements)
    text = json.dumps(full.model_dump(), separators=(",", ":"), default=str)
    assert len(text) > MCP_REPLY_LIMIT
    assert len(full.capture_settings) == 3
    for reading in full.context:
        assert reading.capture_setting_id is None or reading.capture_setting_id in {1, 2, 3}


def test_the_report_states_both_references_and_never_stores_the_site(isolated_butler: DiskButler) -> None:
    """Notes name the reference in use and the unstored site."""
    report = _report(_Library(), isolated_butler)

    assert any("measured against the baseline" in note for note in report.notes)
    assert any(
        "physical reference is not available" in note or "physical reference" in note for note in report.notes
    )
    assert any("No observing site is stored" in note for note in report.notes)
    assert isolated_butler.get("site_profile", {"id": "default"}) is None


def test_set_aside_frames_come_from_stored_rows_not_the_frames_folder(isolated_butler: DiskButler) -> None:
    """The report never calls the folder-walking restore listing."""
    library = _Library()

    def forbidden(*_arguments: Any, **_keywords: Any) -> None:
        """Fail if the report walks the frames tree.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("restore_excluded_frames must not be called")

    library.processing.restore_excluded_frames = forbidden
    report = _report(library, isolated_butler)
    assert report.capture_settings[0].frames_set_aside == 2
    assert any("not why" in note for note in report.notes)


def _provenanced(value: float, kind: str, source: str) -> SimpleNamespace:
    """Build a stand-in profile value with its provenance.

    Parameters
    ----------
    value : `float`
        The value in ADU.
    kind : `str`
        Where it came from, such as ``"measured"``.
    source : `str`
        The source text.

    Returns
    -------
    provenanced : `SimpleNamespace`
        An object shaped like a `ProvenancedValue`.
    """
    return SimpleNamespace(value=value, provenance=SimpleNamespace(kind=kind, source=source))


def test_the_clipping_note_uses_the_ceiling_when_the_threshold_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A threshold above the clip ceiling reports the ceiling instead."""
    ceiling = _provenanced(16383, "measured", "raw maximum")
    profile = SimpleNamespace(
        clip_ceiling_adu=ceiling,
        pixel_saturation_level_adu=ceiling,
        saturation_threshold_can_be_reached=False,
        photometric_linearity_limit_adu=None,
    )
    library = SimpleNamespace(
        calibration=SimpleNamespace(get_profile=lambda camera=None: profile), config=NO_CAMERAS
    )
    note = target_report_tasks._clipping_note(library, "Nikon D5300", ScienceGoal.FAINT_POINT_SOURCE)
    assert "at or above 16383 ADU (measured: raw maximum)" in note
    assert "the ceiling is used instead" in note
    assert "proportional" not in note


def test_the_clipping_note_names_the_linearity_limit_when_there_is_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ZWO-like profile keeps its threshold and adds the linearity limit."""
    profile = SimpleNamespace(
        clip_ceiling_adu=_provenanced(65532, "measured", "raw maximum"),
        pixel_saturation_level_adu=_provenanced(65000, "assumed", "default"),
        saturation_threshold_can_be_reached=True,
        photometric_linearity_limit_adu=_provenanced(60000, "measured", "Antonov 2026"),
    )
    library = SimpleNamespace(
        calibration=SimpleNamespace(get_profile=lambda camera=None: profile), config=NO_CAMERAS
    )
    note = target_report_tasks._clipping_note(library, "ZWO ASI 533MM Pro", ScienceGoal.FAINT_POINT_SOURCE)
    assert "at or above 65000 ADU (assumed: default)" in note
    assert "the ceiling is used instead" not in note
    assert "above 60000 ADU (measured: Antonov 2026)" in note


def test_the_moffat_widths_by_frame_equal_the_newest_row_of_each_frame() -> None:
    """One pass gives what a search of the rows for each frame gave."""
    from wayfindinglib.tasks.planning_tasks.target_report_tasks import _moffat_widths_by_frame, _newest

    def width_row(frame: str, value: float | None, minutes: int) -> QualityMeasurement:
        """Build one width row.

        Returns
        -------
        row : `QualityMeasurement`
            The row.
        """
        return QualityMeasurement(
            metric="frame.star_width_moffat_arcsec",
            definition_version=1,
            subject=QualitySubject(level=SubjectLevel.FRAME, subject_id=frame, target_id="T"),
            status=MeasurementStatus.MEASURED if value is not None else MeasurementStatus.NOT_MEASURED,
            value=value,
            reason="" if value is not None else "no stars",
            origin=MeasurementOrigin.MEASURED,
            run_id=f"run-{minutes}",
            measured_at=NOW + timedelta(minutes=minutes),
        )

    rows = [
        width_row("a", 2.0, 0),
        width_row("a", 3.0, 5),
        width_row("b", 1.5, 1),
        width_row("b", None, 9),
        width_row("c", 0.0, 2),
        width_row("d", 2.5, 3),
        width_row("d", 2.6, 3),
    ]
    other = rows[0].model_copy(update={"metric": "frame.sky_noise_e", "value": 9.0})
    widths = _moffat_widths_by_frame([*rows, other])
    for frame in ("a", "b", "c", "d"):
        newest = _newest(
            [row for row in rows if row.subject.subject_id == frame], "frame.star_width_moffat_arcsec"
        )
        expected = float(newest.value) if newest.value is not None and newest.value > 0.0 else None
        assert widths[frame] == expected
    assert "e" not in widths


def test_rows_of_metrics_no_longer_registered_do_not_break_the_report(isolated_butler: DiskButler) -> None:
    """Old rows of removed metrics are read and left out of the report."""
    library = _Library()
    removed = ("stacking.background_tilt_fraction", "stacking.registration_drift_extent_px")
    library.rows += [library._row(metric, 1.0, STACK_ID, level=SubjectLevel.STACK) for metric in removed]

    report = _report(library, isolated_butler)

    assert report.capture_settings
    assert not {reading.metric for reading in report.context} & set(removed)
