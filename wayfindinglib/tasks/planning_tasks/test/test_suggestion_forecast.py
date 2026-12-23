"""Purpose: Tests for the forecast behind the suggestions.

Description: Builds a made-up science library (targets, frame measurements and
stack runs) and checks what is suggested: the gain of one clock hour, the
exposures, the sky of the night, and the targets that are left out (stars,
other setups, no stack, not clear that night). The library is a small stand-in
with the same ``targets`` and ``quality`` calls the real one has.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration, CaptureSetting, FilterType, FrameRecord, Stack, Target
from astrometricslib._internal.frames import frame_is_spectral, frame_subject_id
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, StoredCaptureSetting
from astrometricslib.arguments import Page
from astrometricslib.models.target import FrameCapture, TargetCatalogValues
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.frame_observations import (
    SKY_RATE_METRIC,
    SKY_RATE_VERSION,
    equipment_key,
)
from wayfindinglib.analytics.result_quality.library_inputs import DEFAULT_SITE_PROFILE_ID
from wayfindinglib.analytics.result_quality.sky_model import SkyModel
from wayfindinglib.analytics.result_quality.stack_frames import (
    BEST_CASE_TEXT,
    FRAME_WEIGHT_METRIC,
    FRAMES_STACKED_METRIC,
)
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.analytics.test.stack_forecast_helpers import NOISE_RATIO_METRIC, forecasts_from
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.equipment_and_site.site_profile import AvoidanceZone, SiteProfile
from wayfindinglib.models.planning.observation import FrameType
from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext
from wayfindinglib.tasks.planning_tasks.suggestion_forecast import (
    NightSky,
    SuggestionForecast,
    Verdict,
    why_never_suggested,
)
from wayfindinglib.test.camera_profile_support import NO_CAMERAS

SITE = SiteProfile(id="site", name="Home", latitude_deg=45.76, longitude_deg=-110.74, elevation_m=1400.0)
SETTING = CaptureSetting(
    camera="CamA",
    telescope="Scope",
    filter_name="L",
    exposure_s=60.0,
    gain=100,
    offset=10,
    binning=1,
)
SPECTRAL_SETTING = SETTING.model_copy(update={"filter_name": "Star Analyzer 200"})
"""The same camera behind the grating: a spectroscopy setting (id 2)."""
NIGHT = "2026-10-10"
FIRST_NIGHT = datetime(2026, 9, 28, 6, 0, tzinfo=UTC)
M81 = ("M 81", "09h 55m 33s", "+69° 03′ 55″")
NGC_7331 = ("NGC 7331", "22h 37m 04s", "+34° 24′ 56″")
NGC_104 = ("NGC 104", "00h 24m 05s", "-72° 04′ 52″")
SETUP = SimpleNamespace(id="setup", name="CamA on Scope")
"""The setup in use, which every frame was taken with."""


def _target(spec: tuple[str, str, str], frame_count: int, nights: int = 1, **extra: Any) -> Target:
    """Build a library target with light frames.

    Parameters
    ----------
    spec : `tuple` [`str`, `str`, `str`]
        The target id, right ascension and declination.
    frame_count : `int`
        Frames on each night.
    nights : `int`, optional
        How many nights.
    **extra
        Other fields of the target.

    Returns
    -------
    target : `Target`
        The target.
    """
    target_id, ra, dec = spec
    frames = []
    for night in range(nights):
        for index in range(frame_count):
            moment = FIRST_NIGHT + timedelta(days=night, minutes=2 * index)
            frames.append(
                FrameRecord(
                    path=f"/lib/lights/{target_id}/Scope/CamA/n{night}_{index:03d}.fits",
                    configuration_id=SETUP.id,
                    capture=FrameCapture(started_at=moment.timestamp(), exposure_s=60),
                )
            )
    return Target(
        id=target_id,
        sky=SkyCoord(ra, dec, unit=("hourangle", "deg")),
        frames=frames,
        stacks=[Stack(configuration_id=SETUP.id, stacked_image=f"/lib/stacks/lights/{target_id}/stack.fits")],
        **extra,
    )


def _frame_rows(target: Target, sky: float = 0.5) -> list[QualityMeasurement]:
    """Build the sky rate of every frame of a target.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        The rows.
    """
    return [
        QualityMeasurement(
            metric=SKY_RATE_METRIC,
            definition_version=SKY_RATE_VERSION,
            subject=QualitySubject(
                level=SubjectLevel.FRAME,
                subject_id=frame_subject_id(frame.path, target.id),
                target_id=target.id,
                observing_night_id=frame.capture.started_at.date().isoformat(),
                capture_setting_id=2 if frame_is_spectral(frame) else 1,
            ),
            status=MeasurementStatus.MEASURED,
            value=sky,
            origin=MeasurementOrigin.MEASURED,
            run_id="frames",
            measured_at=FIRST_NIGHT,
        )
        for frame in target.frames
    ]


def _stack_rows(target: Target, noise_over_predicted: float | None = 1.2) -> list[QualityMeasurement]:
    """Build the rows of one stack that holds every frame of a target.

    Parameters
    ----------
    target : `Target`
        The target.
    noise_over_predicted : `float` or `None`, optional
        The measured noise over the predicted noise. No row with ``None``.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        The stack and weight rows.
    """
    stack_id = target._frame_subject_id(target.stacks[0].stacked_image)
    values = [(FRAMES_STACKED_METRIC, SubjectLevel.STACK, stack_id, float(len(target.frames)))]
    if noise_over_predicted is not None:
        values.append((NOISE_RATIO_METRIC, SubjectLevel.STACK, stack_id, noise_over_predicted))
    values += [
        (FRAME_WEIGHT_METRIC, SubjectLevel.FRAME, frame_subject_id(frame.path, target.id), 1.0)
        for frame in target.frames
    ]
    return [
        QualityMeasurement(
            metric=metric,
            definition_version=1,
            subject=QualitySubject(level=level, subject_id=subject_id, target_id=target.id),
            status=MeasurementStatus.MEASURED,
            value=value,
            origin=MeasurementOrigin.MEASURED,
            run_id="stack-run",
            measured_at=FIRST_NIGHT,
            row_id=100,
        )
        for metric, level, subject_id, value in values
    ]


class FakeLibrary:
    """A stand-in for the science library's ``targets`` and ``quality``."""

    def __init__(self, targets: list[Target], rows: list[QualityMeasurement]) -> None:
        """Keep the targets and the stored rows.

        Parameters
        ----------
        targets : `list` [`Target`]
            The library targets.
        rows : `list` [`QualityMeasurement`]
            Every stored measurement.
        """
        self.rows = rows
        self.targets = SimpleNamespace(query=lambda **_k: SimpleNamespace(items=tuple(targets)))
        self.equipment = SimpleNamespace(get_default=lambda: SETUP)
        self.config = NO_CAMERAS
        self.processing = forecasts_from(lambda: self.rows)
        settings = {1: SETTING, 2: SPECTRAL_SETTING}
        self.quality = SimpleNamespace(
            records=SimpleNamespace(
                query=self._query,
                get_capture_settings=lambda ids=None: [
                    StoredCaptureSetting(id=key, setting=value) for key, value in settings.items()
                ],
            )
        )

    def _query(
        self,
        metric: str | None = None,
        level: str | None = None,
        target: Target | None = None,
        **_: Any,
    ) -> Page:
        """Answer ``quality.records.query`` from the stored rows.

        Returns
        -------
        answer : `Page`
            The rows that match the metric, level and target.
        """
        return Page.of([
            row
            for row in self.rows
            if (metric is None or row.metric == metric)
            and (level is None or row.subject.level.value == level)
            and (target is None or row.subject.target_id == target.id)
        ])


@pytest.fixture
def context(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> PlanningContext:
    """Build the planning state over an empty database.

    Returns
    -------
    context : `PlanningContext`
        The state. A test sets its library with `_forecast`.
    """
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: tmp_path / "config.toml")
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    butler = DiskButler(app_config=config)
    butler.put(SITE.model_copy(update={"id": DEFAULT_SITE_PROFILE_ID}), "site_profile", {})
    return PlanningContext(config, butler)


def _forecast(
    context: PlanningContext, library: FakeLibrary, night: str | None = NIGHT
) -> SuggestionForecast:
    """Make a forecast over a library.

    Returns
    -------
    forecast : `SuggestionForecast`
        The forecast.
    """
    context._astrometrics = attach_library_versions(library, context.config)
    return SuggestionForecast(context, night)


def _stacked(spec: tuple[str, str, str], frame_count: int, ratio: float | None = 1.2) -> FakeLibrary:
    """Build a library with one stacked target.

    Returns
    -------
    library : `FakeLibrary`
        The library.
    """
    target = _target(spec, frame_count)
    return FakeLibrary([target], _frame_rows(target) + _stack_rows(target, ratio))


def _only(library: FakeLibrary) -> Target:
    """Give the one target of a library.

    Returns
    -------
    target : `Target`
        The target.
    """
    return library.targets.query().items[0]


def test_the_exposures_are_as_much_again_as_the_stack_holds(context: PlanningContext) -> None:
    """The row copies the stack's camera values, and the reason is plain."""
    library = _stacked(NGC_7331, 20)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.verdict == Verdict.SUGGEST
    row, suggestion = outlook.exposures, outlook.suggestion
    assert (row.frame_type, row.filter, row.exposure_s, row.count) == (
        FrameType.LIGHT,
        FilterType.NONE,
        60.0,
        20,
    )
    assert (row.gain, row.offset, row.binning) == (100, 10, 1)
    assert suggestion.reason.startswith("Another 20 min of exposure would make the image about ")
    assert suggestion.reason.endswith("It has 20 min now.")
    assert (suggestion.use, suggestion.confidence) == ("imaging", "partly_measured")
    assert outlook.configuration_id == SETUP.id


def test_an_offset_no_longer_in_use_is_replaced(
    context: PlanningContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A suggestion asks for the offset the camera is measured at."""
    library = _stacked(NGC_7331, 20)
    profile = SimpleNamespace(
        camera_name=SETTING.camera,
        record_name=SETTING.camera,
        name_aliases=[],
        is_generic_fallback=False,
        sensor_noise=[SimpleNamespace(gain="100", offset="25", binning="1x1")],
    )
    monkeypatch.setattr(
        "wayfindinglib.analytics.result_quality.allowed_capture_values.profile_for_name",
        lambda *_: profile,
    )
    row = _forecast(context, library).judge(_only(library)).exposures
    assert row is not None
    assert (row.gain, row.offset, row.binning) == (100, 25, 1)


def test_the_gain_is_for_an_hour_by_the_clock(context: PlanningContext) -> None:
    """Downloads, dithers and one refocus leave 48 frames in an hour."""
    from astrometricslib._internal.stacking import noise_ratio_after

    library = _stacked(NGC_7331, 20)
    outlook = _forecast(context, library, None).judge(_only(library))

    # (3600 - 120 s autofocus) / (60 s + 5 s download + 20 s / 3 dither) = 48.
    expected = 1.0 - noise_ratio_after(20 * 60.0, 48 * 60.0, noise_over_predicted=1.2)
    assert outlook.suggestion.noise_reduction_per_hour == pytest.approx(expected, abs=1e-4)


def test_a_long_history_is_cut_to_the_clear_time_of_the_night(context: PlanningContext) -> None:
    """Twenty hours more do not fit into one night."""
    library = _stacked(NGC_7331, 1200)
    target = _only(library)
    forecast = _forecast(context, library)
    row = forecast.judge(target).exposures
    span = forecast.clear_span(target)

    assert row.count < 1200
    assert forecast.clock_time([row]) <= span.end - span.start
    assert _forecast(context, library, None).judge(target).exposures.count == 1200


def test_the_evidence_is_the_stack_and_not_the_night(context: PlanningContext) -> None:
    """The code stays from night to night and changes with the stack."""
    library = _stacked(NGC_7331, 20)
    codes = {
        _forecast(context, library, night).judge(_only(library)).suggestion.evidence_fingerprint
        for night in (NIGHT, "2026-10-20", None)
    }
    more = _stacked(NGC_7331, 40)
    assert len(codes) == 1
    assert _forecast(context, more).judge(_only(more)).suggestion.evidence_fingerprint not in codes


def test_a_brighter_sky_lowers_the_gain(context: PlanningContext) -> None:
    """The night's modeled sky counts, not only that of the past frames."""
    library = _stacked(NGC_7331, 20)

    def gain(sky_rate: float) -> float:
        """Judge the target under a sky model with one constant sky.

        Returns
        -------
        gain : `float`
            The gain of an hour.
        """
        forecast = _forecast(context, library)
        forecast._models = {
            equipment_key(SETTING): SkyModel(
                setting_key=equipment_key(SETTING),
                constant=sky_rate,
                airmass_coefficient=0.0,
                moon_coefficient=0.0,
                moon_fitted=True,
                nights_used=6,
                frames_used=60,
                in_sample_relative_error=0.05,
                held_out_relative_error=0.1,
            )
        }
        return forecast.judge(_only(library)).suggestion.noise_reduction_per_hour

    assert gain(0.5) > gain(5.0)


def test_a_stack_that_more_time_barely_helps_is_enough(context: PlanningContext) -> None:
    """Twice the predicted noise: most of it stays."""
    library = _stacked(NGC_7331, 10, 2.0)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.verdict == Verdict.ENOUGH
    assert "only about 6%. Check the flats and darks." in outlook.cause


def test_a_best_case_says_so(context: PlanningContext) -> None:
    """With no known noise floor the gain is an estimate."""
    library = _stacked(NGC_7331, 10, None)
    suggestion = _forecast(context, library).judge(_only(library)).suggestion

    assert suggestion.confidence == "estimate"
    assert BEST_CASE_TEXT in suggestion.reason


def test_only_the_setup_in_use_counts(context: PlanningContext) -> None:
    """A stack of another setup gives no answer, unless no setup is chosen."""
    library = _stacked(NGC_7331, 10)
    target = _only(library)
    for item in (*target.frames, *target.stacks):
        item.configuration_id = "old setup"
    assert _forecast(context, library).judge(target).verdict == Verdict.UNKNOWN

    library.equipment.get_default = lambda: None
    assert _forecast(context, library).judge(target).verdict == Verdict.SUGGEST


def test_a_target_with_no_stack_gives_no_answer(context: PlanningContext) -> None:
    """There is nothing to add an hour to."""
    target = _target(NGC_7331, 10)
    outlook = _forecast(context, FakeLibrary([target], _frame_rows(target))).judge(target)
    assert outlook.verdict == Verdict.UNKNOWN
    assert "no stack" in outlook.cause


def test_a_target_that_is_not_clear_is_left_out_only_for_a_night(context: PlanningContext) -> None:
    """NGC 104 never rises at the site."""
    library = _stacked(NGC_104, 10)
    assert _forecast(context, library).judge(_only(library)).verdict == Verdict.NOT_UP
    assert _forecast(context, library, None).judge(_only(library)).verdict == Verdict.SUGGEST


@pytest.mark.parametrize(
    ("name", "object_type", "is_left_out"),
    [("Vega", "dS*", True), ("Navi", None, True), ("Jupiter", None, True), ("NGC 6888", "WR*", False)],
)
def test_stars_and_planets_are_never_suggested(name: str, object_type: str | None, is_left_out: bool) -> None:
    """The Crescent Nebula stays, though SIMBAD lists the star inside it."""
    target = _target((name, *M81[1:]), 1, catalog=TargetCatalogValues(object_type=object_type))
    assert bool(why_never_suggested(target)) == is_left_out


def test_asteroid_searches_are_never_suggested() -> None:
    """A target with asteroid-search results is left out."""
    target = _target(M81, 1)
    candidates: list[Any] = [SimpleNamespace(cascade_stage=SimpleNamespace(value="x"))]
    target.stacks[0].asteroids = candidates
    assert why_never_suggested(target) == "It is an asteroid search."


def test_a_blocked_part_of_the_sky_ends_the_clear_time() -> None:
    """A wall in the south leaves the time before or after it."""
    position = (339.27, 34.42)
    free = NightSky(NIGHT, SITE, None).clear_span(*position)
    wall = AvoidanceZone(
        id="wall", name="Wall", azimuth_start_deg=90.0, azimuth_end_deg=270.0, min_clear_altitude_deg=89.0
    )
    blocked = NightSky(NIGHT, SITE.model_copy(update={"avoidance_zones": [wall]}), None).clear_span(*position)

    assert free.start <= free.highest <= free.end
    assert blocked is None or blocked.end - blocked.start < free.end - free.start
