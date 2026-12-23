"""Purpose: Tests for tonight's ranking of candidate targets.

Description: Builds a made-up science library (targets, frame measurements and
stack runs) and checks the ranking: gain per clock hour with overheads, the
tonight sky model, separate lists per use, targets with no data marked new, a
target that more time barely helps ranked at zero, best cases ranked last, a
note when a thin dataset leads, and targets that are never ranked (stars, other
setups) or are not visible. The library is a small stand-in
with the same ``targets`` and ``quality`` calls the real one has.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import CaptureSetting, FrameRecord, Stack, Target
from astrometricslib._internal.frames import frame_is_spectral, frame_subject_id
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, StoredCaptureSetting
from astrometricslib._internal.stacking import noise_ratio_after
from astrometricslib.arguments import Page
from astrometricslib.exceptions import ConfigurationError
from astrometricslib.models.target import FrameCapture, TargetCatalogValues
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.capture_overheads import CaptureOverheads
from wayfindinglib.analytics.result_quality.efficiency import (
    PINNED_METRIC_VERSIONS,
    READ_NOISE_METRIC,
    SKY_NOISE_METRIC,
    SKY_RATE_METRIC,
    STAR_WIDTH_ARCSEC_METRIC,
    baseline_key,
    frame_observations_from_measurements,
)
from wayfindinglib.analytics.result_quality.sky_model import SkyModel
from wayfindinglib.analytics.result_quality.stack_frames import (
    BEST_CASE_TEXT,
    FRAME_WEIGHT_METRIC,
    FRAMES_STACKED_METRIC,
    NOISE_RATIO_METRIC,
)
from wayfindinglib.analytics.test.library_version_helpers import attach_library_versions
from wayfindinglib.analytics.test.stack_forecast_helpers import forecasts_from, made_up_stack
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.tonight_ranking import CandidateStatus, RankedUse
from wayfindinglib.tasks.planning_tasks import tonight_ranking_tasks as tr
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
TONIGHT = datetime(2026, 10, 10, 6, 0, tzinfo=UTC)
FIRST_NIGHT = datetime(2026, 9, 28, 6, 0, tzinfo=UTC)
M81 = ("M 81", "09h 55m 33s", "+69° 03′ 55″")
NGC_7331 = ("NGC 7331", "22h 37m 04s", "+34° 24′ 56″")
NGC_104 = ("NGC 104", "00h 24m 05s", "-72° 04′ 52″")
SETUP = SimpleNamespace(id="setup", name="CamA on Scope")
"""The setup in use, which every frame was taken with."""
OVERHEADS = CaptureOverheads(
    download_seconds=5.0,
    dither_settle_seconds=20.0,
    autofocus_seconds=120.0,
    download_from_records=False,
    dither_from_records=False,
    autofocus_from_records=False,
    gaps_used=0,
)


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


def _frame_rows(target: Target, sky: float = 0.5, width: float = 3.0) -> list[QualityMeasurement]:
    """Build the four measurements of every frame of a target.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        The rows.
    """
    rows = []
    for frame in target.frames:
        subject = QualitySubject(
            level=SubjectLevel.FRAME,
            subject_id=frame_subject_id(frame.path, target.id),
            target_id=target.id,
            observing_night_id=frame.capture.started_at.date().isoformat(),
            capture_setting_id=2 if frame_is_spectral(frame) else 1,
        )
        for metric, version, value in (
            (STAR_WIDTH_ARCSEC_METRIC, 1, width),
            (SKY_RATE_METRIC, PINNED_METRIC_VERSIONS[SKY_RATE_METRIC], sky),
            (SKY_NOISE_METRIC, PINNED_METRIC_VERSIONS[SKY_NOISE_METRIC], (sky * 60.0) ** 0.5),
            (READ_NOISE_METRIC, PINNED_METRIC_VERSIONS[READ_NOISE_METRIC], 3.0),
        ):
            rows.append(
                QualityMeasurement(
                    metric=metric,
                    definition_version=version,
                    subject=subject,
                    status=MeasurementStatus.MEASURED,
                    value=value,
                    origin=MeasurementOrigin.MEASURED,
                    run_id="frames",
                    measured_at=FIRST_NIGHT,
                )
            )
    return rows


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


def _rank(library: FakeLibrary, **extra: Any) -> Any:
    """Rank tonight's candidates at the test site.

    Returns
    -------
    ranking : `TonightRanking`
        The ranking.
    """
    return tr.rank_tonight(TONIGHT, astrometrics=library, site_profile=SITE, ekos_contexts=[], **extra)


def _library() -> FakeLibrary:
    """Build a library with several kinds of target.

    Returns
    -------
    library : `FakeLibrary`
        M 81 with 8 hours of frames, NGC 7331 with 20 minutes, a target with no
        frames, a planet, and a target that never rises at the site.
    """
    deep = _target(M81, 30, nights=16)
    thin = _target(NGC_7331, 20)
    new = Target(id="NGC 6946", sky=SkyCoord("20h 34m 52s", "+60° 09′ 14″", unit=("hourangle", "deg")))
    planet = Target(id="Jupiter", sky=SkyCoord("05h 00m 00s", "+22° 00′ 00″", unit=("hourangle", "deg")))
    south = _target(NGC_104, 5)
    rows = _frame_rows(deep) + _frame_rows(thin) + _frame_rows(south) + _stack_rows(deep) + _stack_rows(thin)
    return FakeLibrary([deep, thin, new, planet, south], rows)


def test_targets_are_ranked_by_gain_with_new_ones_unranked() -> None:
    """Ranked targets come first; the new one has no rank."""
    ranking = _rank(_library())

    (imaging,) = ranking.lists
    assert imaging.use == RankedUse.IMAGING
    by_id = {c.target_id: c for c in imaging.candidates}
    assert set(by_id) == {"M 81", "NGC 7331", "NGC 6946"}
    assert by_id["NGC 6946"].status == CandidateStatus.NEW
    assert by_id["NGC 6946"].rank is None
    assert by_id["M 81"].rank == 2
    assert by_id["NGC 7331"].rank == 1
    assert (by_id["NGC 7331"].gain_per_hour_fraction or 0.0) > (by_id["M 81"].gain_per_hour_fraction or 0.0)
    assert imaging.candidates[-1].target_id == "NGC 6946"
    assert any("solar-system" in note for note in ranking.notes)
    assert any("not visible" in note for note in ranking.notes)


def test_a_thin_dataset_that_leads_is_called_out() -> None:
    """The short history of NGC 7331 leads, and a note says why."""
    ranking = _rank(_library())

    leader = ranking.lists[0].candidates[0]
    assert leader.target_id == "NGC 7331"
    assert leader.thin_dataset
    assert not next(c for c in ranking.lists[0].candidates if c.target_id == "M 81").thin_dataset
    assert any("NGC 7331 leads" in note and "thin" in note for note in ranking.notes)


def test_an_hour_is_counted_in_clock_time_with_overheads() -> None:
    """Downloads, dithers and one autofocus run shorten the hour's frames."""
    ranking = _rank(_library())

    candidate = ranking.lists[0].candidates[0]
    # (3600 - 120 s autofocus) / (60 s + 5 s download + 20 s / 3 dither) = 48.
    assert candidate.frames_in_hour == 48
    assert candidate.exposure_s == pytest.approx(60.0)
    assert candidate.overhead_fraction is not None and candidate.overhead_fraction > 0.2


def test_the_sky_comes_from_the_history_without_a_model_and_says_so() -> None:
    """With too few nights no sky model is made, and the sky label says so."""
    target = _target(NGC_7331, 20, nights=2)
    ranking = _rank(FakeLibrary([target], _frame_rows(target) + _stack_rows(target)))

    candidate = ranking.lists[0].candidates[0]
    assert candidate.sky_source == "history"
    assert "sky of its past frames" in candidate.reason
    assert ranking.sky.model_derived
    assert ranking.sky.confidence.value == "design_estimate"
    assert ranking.sky.unavailable


def test_a_fitted_sky_model_is_used_for_tonight() -> None:
    """With enough nights the sky model sets the sky rate of the new frames."""
    library = _library()
    deep = next(t for t in library.targets.query().items if t.id == "M 81")

    ranking = _rank(library)
    candidate = {c.target_id: c for c in ranking.lists[0].candidates}["M 81"]

    assert candidate.sky_source == "model"
    assert candidate.sky_rate_e_per_s_per_px == pytest.approx(0.5, rel=0.05)
    assert ranking.sky.settings[0].nights_used == 16
    assert ranking.sky.moon_illumination_fraction is not None
    assert deep.frames


def test_a_brighter_sky_lowers_the_gain() -> None:
    """A brighter modeled sky gives the same target less gain per hour."""
    target = _target(M81, 30, nights=2)
    observations_rows = _frame_rows(target)
    observations = frame_observations_from_measurements(observations_rows, {1: SETTING, 2: SPECTRAL_SETTING})
    stack = made_up_stack(
        None,
        stack_subject_id="M 81/stack.fits",
        usual_sky_e_per_s_per_px=0.5,
        frame_ids=tuple(o.frame_id for o in observations),
    )
    key = baseline_key(SETTING)

    def gain(constant: float) -> float:
        """Score the target under a sky model with a constant sky rate.

        Returns
        -------
        gain : `float`
            The gain per hour.
        """
        model = SkyModel(
            setting_key=key,
            constant=constant,
            airmass_coefficient=0.0,
            moon_coefficient=0.0,
            moon_fitted=True,
            nights_used=6,
            frames_used=60,
            in_sample_relative_error=0.05,
            held_out_relative_error=0.1,
        )
        candidate = tr.score_candidate(
            "M 81",
            RankedUse.IMAGING,
            observations,
            stack,
            epoch_seconds=TONIGHT.timestamp(),
            direction=(148.89, 69.07),
            altitude_deg=50.0,
            site=SITE,
            sky_models={key: model},
            overheads_for=lambda setting: OVERHEADS,
            forecast_for=lambda stack, count, sky: SimpleNamespace(
                noise_ratio=noise_ratio_after(
                    stack.exposure_s, count * 60.0, usual_over_planned_sky=0.5 / (sky or 0.5)
                )
            ),
        )
        assert candidate.sky_source == "model"
        return candidate.gain_per_hour_fraction or 0.0

    assert gain(0.5) > gain(5.0)


def test_a_target_that_more_time_barely_helps_is_ranked_at_zero() -> None:
    """Twice the predicted noise: the floor is most of it, so it is last."""
    stopped, healthy = _target(M81, 10), _target(NGC_7331, 10)
    rows = _frame_rows(stopped) + _frame_rows(healthy) + _stack_rows(stopped, 2.0) + _stack_rows(healthy)

    first, second = _rank(FakeLibrary([stopped, healthy], rows)).lists[0].candidates

    assert (first.target_id, first.status) == ("NGC 7331", CandidateStatus.RANKED)
    assert (second.target_id, second.status) == ("M 81", CandidateStatus.STOPPED)
    assert second.gain_per_hour_fraction == pytest.approx(0.0)
    assert second.rank == 2
    assert "only about 6%. Check the flats and darks." in second.reason


def test_a_best_case_ranks_below_a_known_gain_and_says_so() -> None:
    """A larger gain that rests on an unknown floor does not lead."""
    known, unknown = _target(M81, 30, nights=4), _target(NGC_7331, 10)
    rows = _frame_rows(known) + _frame_rows(unknown) + _stack_rows(known) + _stack_rows(unknown, None)

    first, second = _rank(FakeLibrary([known, unknown], rows)).lists[0].candidates

    assert (first.target_id, first.best_case) == ("M 81", False)
    assert (second.target_id, second.best_case) == ("NGC 7331", True)
    assert (second.gain_per_hour_fraction or 0.0) > (first.gain_per_hour_fraction or 0.0)
    assert BEST_CASE_TEXT in second.reason and BEST_CASE_TEXT not in first.reason


def test_only_the_setup_in_use_is_ranked() -> None:
    """A target with frames of another setup only has no rank and says why."""
    target = _target(M81, 10)
    for item in (*target.frames, *target.stacks):
        item.configuration_id = "old setup"
    library = FakeLibrary([target], _frame_rows(target) + _stack_rows(target))

    ranking = _rank(library)

    (candidate,) = ranking.lists[0].candidates
    assert (candidate.status, candidate.rank) == (CandidateStatus.NO_FORECAST, None)
    assert "CamA on Scope" in candidate.reason
    assert any("CamA on Scope, the setup in use" in note for note in ranking.notes)

    library.equipment.get_default = lambda: None
    assert _rank(library).lists[0].candidates[0].status == CandidateStatus.RANKED


@pytest.mark.parametrize(("name", "object_type"), [("Vega", "dS*"), ("Navi", None)])
def test_stars_are_not_ranked(name: str, object_type: str | None) -> None:
    """A star is left out by its kind, or by its name when that is unknown."""
    star = _target((name, *M81[1:]), 10, catalog=TargetCatalogValues(object_type=object_type))

    ranking = _rank(FakeLibrary([star], _frame_rows(star) + _stack_rows(star)))

    assert ranking.lists == []
    assert "1 stars not ranked." in ranking.notes


def test_a_target_with_frames_but_no_stack_has_no_forecast() -> None:
    """A target never stacked has nothing to add an hour to, and says so."""
    target = _target(M81, 10)

    ranking = _rank(FakeLibrary([target], _frame_rows(target)))

    (candidate,) = ranking.lists[0].candidates
    assert candidate.status == CandidateStatus.NO_FORECAST
    assert "no stack yet" in candidate.reason


def test_a_frame_without_an_exposure_gives_no_forecast_with_a_reason() -> None:
    """Missing exposures make a candidate with no forecast, not a guess."""
    target = _target(M81, 10)
    library = FakeLibrary([target], _frame_rows(target))
    no_exposure = SETTING.model_copy(update={"exposure_s": None})
    library.quality.records.get_capture_settings = lambda ids=None: [
        StoredCaptureSetting(id=1, setting=no_exposure)
    ]
    for frame in target.frames:
        frame.capture.exposure_s = None

    (candidate,) = _rank(library).lists[0].candidates

    assert candidate.status == CandidateStatus.NO_FORECAST
    assert candidate.rank is None
    assert candidate.reason


def test_lists_are_kept_apart_by_use() -> None:
    """Spectroscopy and photometry targets have lists of their own."""
    spectral = _target(M81, 5)
    for frame in spectral.frames:
        frame.capture.filter = "Star Analyzer 200"
    imaging = _target(NGC_7331, 5)
    rows = _frame_rows(spectral) + _frame_rows(imaging)

    ranking = _rank(FakeLibrary([spectral, imaging], rows))

    assert [ranked.use for ranked in ranking.lists] == [RankedUse.IMAGING, RankedUse.SPECTROSCOPY]
    assert ranking.lists[1].candidates[0].target_id == "M 81"
    assert "spectral" in ranking.lists[1].gain_description


def test_a_target_is_listed_for_every_use_its_settings_belong_to() -> None:
    """Decision U2: a grating setting and an imaging setting give two lists."""
    mixed = _target(M81, 6)
    for frame in mixed.frames[:3]:
        frame.capture.filter = "Star Analyzer 200"
    rows = _frame_rows(mixed)

    ranking = _rank(FakeLibrary([mixed], rows))

    assert [ranked.use for ranked in ranking.lists] == [RankedUse.IMAGING, RankedUse.SPECTROSCOPY]
    assert all(ranked.candidates[0].target_id == "M 81" for ranked in ranking.lists)


def test_asteroid_searches_are_never_ranked() -> None:
    """A target with asteroid-search results is left out."""
    target = _target(M81, 5)
    candidates: list[Any] = [SimpleNamespace(cascade_stage=SimpleNamespace(value="x"))]
    target.stacks[0].asteroids = candidates

    assert tr.classify_use(target) is None


def test_asking_again_with_a_later_time_reranks() -> None:
    """The ranking is recomputed for the new time: altitude changes."""
    library = _library()

    early = tr.rank_tonight(TONIGHT, astrometrics=library, site_profile=SITE, ekos_contexts=[])
    late = tr.rank_tonight(
        TONIGHT + timedelta(hours=4), astrometrics=library, site_profile=SITE, ekos_contexts=[]
    )

    altitude_early = {c.target_id: c.altitude_deg for c in early.lists[0].candidates}
    altitude_late = {c.target_id: c.altitude_deg for c in late.lists[0].candidates}
    assert altitude_early["M 81"] != altitude_late["M 81"]
    assert late.at - early.at == timedelta(hours=4)


def test_a_missing_site_without_a_butler_is_refused() -> None:
    """Ranking needs a site, and says so when it has none."""
    with pytest.raises(ConfigurationError):
        tr.rank_tonight(TONIGHT, astrometrics=_library())


def test_ranking_never_stores_a_site_and_says_where_its_site_came_from(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no stored site the ranking stores nothing."""
    from astrometricslib import AppConfiguration
    from wayfindinglib.drivers.butler import DiskButler

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    butler = DiskButler(app_config=config)

    library = attach_library_versions(_library(), config)
    ranking = tr.rank_tonight(TONIGHT, astrometrics=library, butler=butler, config=config)

    assert butler.get_all("site_profile") == []
    assert any("No observing site is stored" in note for note in ranking.notes)


def test_the_hour_uses_the_cadence_of_the_capture_overheads_module() -> None:
    """The ranking and the report share one dither and focus cadence."""
    from wayfindinglib.analytics.result_quality import capture_overheads

    assert tr.DITHER_EVERY_FRAMES.default == capture_overheads.DITHER_EVERY_FRAMES.default
    assert tr.AUTOFOCUS_RUNS_PER_HOUR.default == capture_overheads.AUTOFOCUS_RUNS_PER_HOUR.default
