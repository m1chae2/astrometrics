"""Purpose: Tests for the forecast behind the suggestions.

Description: Builds a made-up science library (targets with measured frames and
stacks) and checks what is suggested: the exposures up to the target and the
reason that states them, the gain of one clock hour, the sky of the
night, and the targets that are left out (enough time, stars, other setups, no
stack, not clear that night).
"""

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import AppConfiguration, CaptureSetting, FilterType, FrameRecord, Stack, Target
from astrometricslib.models.target import FrameCapture, StackNoise, TargetCatalogValues
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.models.equipment_and_site.site_profile import AvoidanceZone, SiteProfile
from wayfindinglib.models.planning.observation import FrameType
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.planning_context import PlanningContext, current_night
from wayfindinglib.observation.planning.schedule_reading import with_night_times
from wayfindinglib.observation.planning.suggestion_forecast import (
    ClearSpan,
    NightSky,
    SuggestionForecast,
    Verdict,
    _reason,
    why_never_suggested,
)
from wayfindinglib.shared.frame_observations import (
    equipment_key,
)
from wayfindinglib.shared.library_inputs import DEFAULT_SITE_PROFILE_ID
from wayfindinglib.shared.sky_model import SkyModel
from wayfindinglib.shared.test.stack_forecast_helpers import forecasts_from
from wayfindinglib.test.camera_profile_support import NO_CAMERAS

SITE = SiteProfile(id="site", name="Home", latitude_deg=40.0, longitude_deg=-105.0, elevation_m=1500.0)
SETTING = CaptureSetting(
    camera="CamA",
    telescope="Scope",
    filter_name=FilterType.L.value,
    exposure_s=60.0,
    gain=100,
    offset=10,
    binning=1,
)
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
                    capture=FrameCapture(
                        started_at=moment,
                        exposure_s=60,
                        camera="CamA",
                        filter=FilterType.L,
                        gain=100,
                        offset=10,
                        binning=1,
                    ),
                    quality={"sky_glow": 0.5},
                )
            )
    return Target(
        id=target_id,
        sky=SkyCoord(ra, dec, unit=("hourangle", "deg")),
        frames=frames,
        stacks=[
            Stack(
                configuration_id=SETUP.id,
                filter=FilterType.L,
                stacked_image=f"/lib/stacks/lights/{target_id}/stack.fits",
            )
        ],
        **extra,
    )


class FakeLibrary:
    """A stand-in for the science library.

    Parameters
    ----------
    targets : `list` [`Target`]
        The library targets.
    noise_over_predicted : `float` or `None`, optional
        The noise of their stacks over the noise their frames predict.
    """

    def __init__(self, targets: list[Target], noise_over_predicted: float | None = 1.2) -> None:
        for stack in (stack for target in targets for stack in target.stacks):
            stack._runs.noise = StackNoise(noise_over_predicted=noise_over_predicted)
        self.targets = SimpleNamespace(query=lambda **_k: SimpleNamespace(items=tuple(targets)))
        self.stars = SimpleNamespace(query=lambda **_k: SimpleNamespace(items=()))
        self.equipment = SimpleNamespace(
            get_default=lambda: SETUP,
            query=lambda: [SimpleNamespace(id=SETUP.id, telescope=SimpleNamespace(name="Scope"))],
        )
        self.config = NO_CAMERAS
        self.processing = forecasts_from(noise_over_predicted)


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
    context._astrometrics = library
    return SuggestionForecast(context, night)


def _stacked(spec: tuple[str, str, str], frame_count: int, ratio: float | None = 1.2) -> FakeLibrary:
    """Build a library with one stacked target.

    Returns
    -------
    library : `FakeLibrary`
        The library.
    """
    target = _target(spec, frame_count)
    return FakeLibrary([target], ratio)


def _only(library: FakeLibrary) -> Target:
    """Give the one target of a library.

    Returns
    -------
    target : `Target`
        The target.
    """
    return library.targets.query().items[0]


def test_the_exposures_reach_the_target(context: PlanningContext) -> None:
    """The row copies the stack's camera values, and the reason matches it."""
    library = _stacked(NGC_7331, 20)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.verdict == Verdict.SUGGEST
    row, suggestion = outlook.exposures, outlook.suggestion
    # After 99 more frames of 60 s one more hour gains less than 5 %.
    assert (row.frame_type, row.filter, row.exposure_s, row.count) == (
        FrameType.LIGHT,
        FilterType.L,
        60.0,
        99,
    )
    assert (row.gain, row.offset, row.binning) == (100, 10, 1)
    assert suggestion.reason == (
        "1 h 39 min more reaches the target of 1 h 59 min. One more hour makes faint stars 44% clearer."
    )
    assert (suggestion.use, suggestion.confidence) == ("imaging", "partly_measured")
    assert outlook.configuration_id == SETUP.id


def test_one_suggestion_asks_for_at_most_three_hours(context: PlanningContext) -> None:
    """With no known floor, the target is more than one night away."""
    library = _stacked(NGC_7331, 10, None)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.exposures.count == 180
    assert outlook.suggestion.confidence == "estimate"
    assert outlook.suggestion.reason == (
        "9 h 36 min more reaches the target of 9 h 46 min, 3 h of it in one night. "
        "At best, one more hour makes faint stars 165% clearer."
    )


def test_a_short_clear_time_cuts_the_row_and_the_reason_says_so(
    context: PlanningContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What does not fit the night is left for another one."""
    library = _stacked(NGC_7331, 20)
    target = _only(library)
    forecast = _forecast(context, library)
    begin = datetime(2026, 10, 11, 3, 0, tzinfo=UTC)
    span = ClearSpan(start=begin, end=begin + timedelta(hours=1, minutes=15), highest=begin)
    monkeypatch.setattr(forecast, "clear_span", lambda _target: span)

    outlook = forecast.judge(target)

    row = outlook.exposures
    assert row.count < 99
    assert forecast.clock_time([row]) <= span.end - span.start
    asked = f"{row.count} min" if row.count < 60 else f"1 h {row.count - 60} min"
    assert f", {asked} of it in one night. " in outlook.suggestion.reason


def test_the_time_now_and_the_time_to_add_make_the_target_shown() -> None:
    """Each is rounded to minutes first: 11 min and 170 min are 3 h 1 min."""
    reason = _reason(1.11, subject="faint stars", at_best=False, more_s=10170.0, asked_s=10170.0, now_s=630.0)

    assert reason == (
        "2 h 50 min more reaches the target of 3 h 1 min. One more hour makes faint stars 111% clearer."
    )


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
        "wayfindinglib.observatory.performance.capture.allowed_capture_values.profile_for_name",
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


def test_a_stack_whose_noise_mostly_stays_is_enough(context: PlanningContext) -> None:
    """Four times the predicted noise: an hour hardly helps."""
    library = _stacked(NGC_7331, 10, 4.0)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.verdict == Verdict.ENOUGH
    assert outlook.cause == (
        "10 min now, past the target. One more hour makes faint stars 3% clearer. Check the flats and darks."
    )


def test_a_stack_with_a_lot_of_exposure_is_enough_too(context: PlanningContext) -> None:
    """Twenty hours in: the target is passed, and the calibration is fine."""
    library = _stacked(NGC_7331, 1200)
    outlook = _forecast(context, library).judge(_only(library))

    assert outlook.verdict == Verdict.ENOUGH
    assert outlook.cause == "20 h now, past the target. One more hour makes faint stars 2% clearer."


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
    target.stacks.clear()
    outlook = _forecast(context, FakeLibrary([target])).judge(target)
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


@pytest.mark.parametrize("zone", ["UTC", "Pacific/Auckland"])
def test_tonights_hours_are_those_the_cards_show(
    context: PlanningContext, monkeypatch: pytest.MonkeyPatch, zone: str
) -> None:
    """Also on a computer whose date is ahead of the telescope's."""
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    # Early evening of the 9th in the Americas, the 10th in New Zealand.
    now = datetime(2026, 10, 10, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(planning_context, "utc_now", lambda: now)
    # The cards work from the configured place.
    context.config.update_config({
        "Observatory.Location": {
            "latitude": str(SITE.latitude_deg),
            "longitude": str(SITE.longitude_deg),
            "elevation": str(SITE.elevation_m),
        }
    })
    context._astrometrics = FakeLibrary([])
    try:
        night = current_night(now)
        forecast = _forecast(context, FakeLibrary([]), night)
        cards = with_night_times(
            context, ObservationSchedule(id="", night=night, configuration_id="", status="planned")
        )
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()

    assert forecast.sky is not None
    assert (forecast.sky.dusk, forecast.sky.dawn) == (cards.dark_start_at, cards.dark_end_at)
