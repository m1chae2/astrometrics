"""Purpose: Rank the candidate targets for tonight by the gain from one hour.

Description: `rank_tonight` is the work behind
``planner.sky.get_tonight_advice(time=...)``. For each
library target that is above the horizon at the planning time, it asks: if the
user spent the next clock hour on this target, by how much would the noise of
its stack fall? The science library gives the answer (`stack_frames`), with
two inputs that are specific to tonight.

* The sky. The new frames are given the sky rate that the user's own sky model
  predicts for this target, this time and this Moon (`sky_model`). The model
  is fitted to the sky rates of the user's own frames, never to a catalog
  value. When there is no model for an equipment setting, the sky of the
  target's past frames is used and the ranking says so.
* The clock. An hour holds fewer exposures than 3600 seconds of exposure,
  because each frame costs a download, a dither costs settling time and an
  autofocus run costs minutes (`capture_overheads`). The overheads come from
  the user's recorded Ekos sessions when there are enough, and from design
  estimates otherwise.

A target is judged by the stack made with the setup in use, because tonight's
frames go into that one. A stack of another setup is not ranked. A target
whose noise barely falls with more time is ranked at zero with the reason. A
gain that is the best case (the noise floor is not known) is ranked below
every gain that is known. Stars and bodies of the solar system are not ranked.

Targets are ranked in separate lists for imaging, photometry and spectroscopy,
because their gains are not comparable. Asteroid searches and calibration
folders are never ranked. A target with no frame measurements yet is marked
"new" and is not ranked, because it has no stack to rank from. When a target
with little data leads a list, the ranking says that this is partly because one
hour matters more to a short history.

The gain is the fall in the noise of the whole stack. The sharpness of the
stack is not part of it. The gains are design estimates.

Planning code: this module reads only through the public root of the science
library and never imports Control.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from astropy.time import Time

from astrometricslib import CaptureSetting, Target, Telescope
from astrometricslib.parameters import (
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import MeasurementReference
from wayfindinglib.analytics.result_quality.capture_overheads import (
    AUTOFOCUS_RUNS_PER_HOUR,
    DITHER_EVERY_FRAMES,
    CaptureOverheads,
    estimate_capture_overheads,
    wall_clock_estimate,
)
from wayfindinglib.analytics.result_quality.efficiency import (
    FrameObservation,
    baseline_key,
)
from wayfindinglib.analytics.result_quality.library_inputs import (
    LibraryInputs,
    build_target_observations,
    dominant_setting,
    target_direction,
)
from wayfindinglib.analytics.result_quality.observing_values import sky_geometry
from wayfindinglib.analytics.result_quality.science_goal import (
    science_goal_for_setting,
    science_goal_for_target,
)
from wayfindinglib.analytics.result_quality.sky_model import SkyModel, predict_sky_rate_at
from wayfindinglib.analytics.result_quality.stack_frames import (
    BEST_CASE_TEXT,
    CHECK_CALIBRATION_TEXT,
    StackFrames,
    forecast_exposures,
    read_stack_frames,
)
from wayfindinglib.astronomy.coordinate_transforms import compute_altaz, earth_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.tonight_ranking import (
    CandidateStatus,
    RankedCandidate,
    RankedList,
    RankedUse,
    SkySettingSummary,
    TonightRanking,
    TonightSkyModel,
)
from wayfindinglib.models.quality.efficiency import ScienceGoal
from wayfindinglib.tasks.planning_tasks.target_report_inputs import is_star_target, setup_in_use
from wayfindinglib.tasks.planning_tasks.visibility_tasks import effective_altitude_floor, visibility_state_at

TONIGHT_SKY_ENTRY = "WAY-71"
"""Register entry behind the tonight sky model."""

TONIGHT_RANKING_ENTRY = "WAY-72"
"""Register entry behind the ranking and its design-estimate row."""

CLOCK_HOUR_SECONDS = 3600.0
"""The span the gain is worked out for: one hour of real clock time."""

THIN_DATASET_SECONDS = TunedParameter(
    name="wayfinding.thin_dataset_seconds",
    default=7200.0,
    unit="s of exposure on a target",
    description='A target with less exposure than this is "thin".',
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.PROCESSING_SETTING,
    register_entry="WAY-D71",
    config_key=("Wayfinding.Planning", "thin_dataset_seconds"),
)
"""A target with less exposure than this is "thin". One more hour then adds at
least half as much again as it has, so its gain per hour is large because its
history is short, not because it is a better target tonight. Design
estimate."""

GAIN_DESCRIPTIONS = {
    RankedUse.IMAGING: (
        "How much one clock hour of exposures cuts the noise of the stack, as a fraction of today's noise."
    ),
    RankedUse.PHOTOMETRY: (
        "How much one clock hour of exposures cuts the noise of the stack, as a fraction of today's noise. "
        "It is not a measure of the light-curve precision."
    ),
    RankedUse.SPECTROSCOPY: (
        "How much one clock hour of exposures cuts the noise of the stack, as a fraction of today's noise. "
        "It is not a measure of the spectral signal-to-noise ratio."
    ),
}
"""What the gain of each list means. The units differ, so the lists are never
merged."""

_NEVER_RANKED_TYPES = {
    "solar_system": "solar-system targets",
    "comet": "comets",
    "calibration": "calibration folders",
}
"""The kinds of target (`TargetObjectType` values) that are never ranked."""


def classify_use(target: Target, *, has_photometry: bool = False) -> RankedUse | None:
    """Say which ranked list a target belongs to.

    The list follows the target's science goal (`science_goal_for_target`):
    a spectroscopy goal is the spectroscopy list, a photometry goal the
    photometry list, and all others the imaging list. This is the rule for
    a target with no frames; `classify_uses` gives every list a target with
    frames belongs to (one for each kind of capture setting). Solar-system
    targets, comets, calibration folders and targets with moving objects from
    an asteroid search are never ranked (``None``).

    Parameters
    ----------
    target : `Target`
        The library target.
    has_photometry : `bool`, optional
        Whether photometry has been run on the target.

    Returns
    -------
    use : `RankedUse` or `None`
        The list, or ``None`` for a target that is never ranked.
    """
    if target._designation.value in _NEVER_RANKED_TYPES:
        return None
    if any(stack.asteroids for stack in target.stacks):
        return None
    goal = science_goal_for_target(target, has_photometry=has_photometry)
    if goal == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION:
        return RankedUse.SPECTROSCOPY
    if goal in (ScienceGoal.BRIGHT_STAR_PHOTOMETRY, ScienceGoal.PERIOD_DETECTION):
        return RankedUse.PHOTOMETRY
    return RankedUse.IMAGING


def _use_of_goal(goal: ScienceGoal) -> RankedUse:
    """Give the ranked list that a science goal belongs to.

    Parameters
    ----------
    goal : `ScienceGoal`
        The goal.

    Returns
    -------
    use : `RankedUse`
        Spectroscopy for a slitless goal, photometry for bright-star
        photometry or period detection, imaging for all others.
    """
    if goal == ScienceGoal.SLITLESS_SPECTRAL_RESOLUTION:
        return RankedUse.SPECTROSCOPY
    if goal in (ScienceGoal.BRIGHT_STAR_PHOTOMETRY, ScienceGoal.PERIOD_DETECTION):
        return RankedUse.PHOTOMETRY
    return RankedUse.IMAGING


def classify_uses(
    target: Target, settings: Iterable[CaptureSetting], *, has_photometry: bool = False
) -> list[RankedUse] | None:
    """Say every ranked list a target belongs to, one for each kind of setting.

    The user decided on 2026-10-24 (issue #95) that the goal is
    chosen for each capture setting, and that a target is listed in every use
    list its settings belong to. A target with a grating setting and an
    imaging setting is in the spectroscopy list and the imaging list. A
    target with no known setting follows the target-level rule of
    `classify_use`.

    Parameters
    ----------
    target : `Target`
        The library target.
    settings : `Iterable` [`CaptureSetting`]
        The capture settings its frames were taken with.
    has_photometry : `bool`, optional
        Whether photometry has been run on the target.

    Returns
    -------
    uses : `list` [`RankedUse`] or `None`
        The lists in `RankedUse` order, or ``None`` for a target that is
        never ranked.
    """
    first = classify_use(target, has_photometry=has_photometry)
    if first is None:
        return None
    found = {
        _use_of_goal(science_goal_for_setting(target, setting, has_photometry=has_photometry))
        for setting in settings
    }
    if not found:
        return [first]
    return [use for use in RankedUse if use in found]


def _new_candidate(
    target_id: str, use: RankedUse, altitude_deg: float | None, reason: str
) -> RankedCandidate:
    """Build the entry of a target that has no data yet.

    Returns
    -------
    candidate : `RankedCandidate`
        A candidate with status ``new`` and no rank.
    """
    return RankedCandidate(
        target_id=target_id,
        use=use,
        status=CandidateStatus.NEW,
        altitude_deg=altitude_deg,
        reason=reason,
    )


def _no_forecast(
    target_id: str, use: RankedUse, altitude_deg: float | None, reason: str, **extra: Any
) -> RankedCandidate:
    """Build the entry of a target whose forecast could not be made.

    Returns
    -------
    candidate : `RankedCandidate`
        A candidate with status ``no_forecast`` and no rank.
    """
    return RankedCandidate(
        target_id=target_id,
        use=use,
        status=CandidateStatus.NO_FORECAST,
        altitude_deg=altitude_deg,
        reason=reason,
        **extra,
    )


def score_candidate(
    target_id: str,
    use: RankedUse,
    observations: Sequence[FrameObservation],
    stack: StackFrames | None,
    *,
    epoch_seconds: float,
    direction: tuple[float, float],
    altitude_deg: float,
    site: SiteProfile,
    sky_models: Mapping[str, SkyModel],
    overheads_for: Callable[[CaptureSetting], CaptureOverheads],
    forecast_for: Callable[[StackFrames, int, float | None], Any],
) -> RankedCandidate:
    """Find the gain from one clock hour on one target.

    The gain is one minus the stack's noise after one more clock hour of
    frames, over its noise now.

    Parameters
    ----------
    target_id : `str`
        The target.
    use : `RankedUse`
        Its list.
    observations : `Sequence` [`FrameObservation`]
        The measured frames taken with the setup in use, for this list.
    stack : `StackFrames` or `None`
        The stack of those frames. ``None`` when they are not stacked yet;
        there is then nothing to add an hour to.
    epoch_seconds : `float`
        The planning time, in seconds since the Unix epoch.
    direction : `tuple` [`float`, `float`]
        Right ascension and declination, in degrees.
    altitude_deg : `float`
        The target's altitude at the planning time.
    site : `SiteProfile`
        The observing site.
    sky_models : `Mapping` [`str`, `SkyModel`]
        The fitted sky models by equipment key.
    overheads_for : `Callable`
        Gives the capture overheads for a capture setting.
    forecast_for : `Callable`
        Gives the science library's forecast for a stack, a number of frames
        of its usual length and a sky rate (``None`` for the sky of its own
        frames).

    Returns
    -------
    candidate : `RankedCandidate`
        The target with its gain, or the reason it has none. The rank is set
        later, when the lists are made.
    """
    remarks: list[str] = []
    if stack is None:
        return _no_forecast(
            target_id, use, altitude_deg, "This target has no stack yet. Stack its frames first."
        )
    members = set(stack.frame_ids)
    setting = dominant_setting([o for o in observations if o.frame_id in members])
    if setting is None:
        return _no_forecast(
            target_id, use, altitude_deg, "No measured frame of this target has an exposure time."
        )
    exposure_s = stack.usual_exposure_s
    sky_rate = stack.usual_sky_e_per_s_per_px
    sky_source = "history" if sky_rate else "none"
    planned_sky = None
    model = sky_models.get(baseline_key(setting))
    if model is not None and sky_rate:
        prediction = predict_sky_rate_at(
            model,
            epoch_seconds,
            direction[0],
            direction[1],
            site.latitude_deg,
            site.longitude_deg,
            site.elevation_m,
        )
        if prediction.sky_rate_e_per_s_per_px is None:
            return _no_forecast(
                target_id, use, altitude_deg, "The sky model puts the target below the horizon."
            )
        planned_sky = sky_rate = prediction.sky_rate_e_per_s_per_px
        sky_source = "model"
        if not prediction.reliable:
            remarks.append(
                "The Moon is up but the sky model has no Moon term, so the real sky may be "
                "brighter than assumed."
            )
    else:
        remarks.append("Tonight's sky is not known for this target, so the sky of its past frames is used.")

    overheads = overheads_for(setting)
    per_frame_seconds = (
        exposure_s
        + overheads.download_seconds
        + overheads.dither_settle_seconds / resolve_parameter(DITHER_EVERY_FRAMES).value
    )
    hour_for_frames = (
        CLOCK_HOUR_SECONDS - resolve_parameter(AUTOFOCUS_RUNS_PER_HOUR).value * overheads.autofocus_seconds
    )
    frames_in_hour = int(hour_for_frames // per_frame_seconds) if hour_for_frames > 0.0 else 0
    if frames_in_hour < 1:
        return _no_forecast(
            target_id,
            use,
            altitude_deg,
            "One frame and its overheads do not fit in an hour.",
            capture_setting=setting,
            exposure_s=exposure_s,
        )
    wall = wall_clock_estimate(
        frames_in_hour,
        exposure_s,
        overheads,
        dither_every_frames=resolve_parameter(DITHER_EVERY_FRAMES).value,
        autofocus_runs=resolve_parameter(AUTOFOCUS_RUNS_PER_HOUR).value,
    )
    best_case = stack.more_time_helps is None
    if best_case:
        remarks.append(BEST_CASE_TEXT)
    common: dict[str, Any] = {
        "altitude_deg": altitude_deg,
        "capture_setting": setting,
        "frames_in_hour": frames_in_hour,
        "exposure_s": exposure_s,
        "overhead_fraction": wall.overhead_fraction,
        "effective_hours_so_far": stack.exposure_s / 3600.0,
        "sky_rate_e_per_s_per_px": sky_rate,
        "sky_source": sky_source,
        "thin_dataset": stack.exposure_s < resolve_parameter(THIN_DATASET_SECONDS).value,
        "best_case": best_case,
        "evidence": [MeasurementReference(row_id=stack.evidence_row_id)] if stack.evidence_row_id else [],
    }
    if stack.more_time_helps is False:
        return RankedCandidate(
            target_id=target_id,
            use=use,
            status=CandidateStatus.STOPPED,
            gain_per_hour_fraction=0.0,
            reason=(
                "More time barely helps: as much exposure again would cut the noise by only about "
                f"{stack.noise_cut_of_doubling * 100:.0f}%. {CHECK_CALIBRATION_TEXT}"
            ),
            **common,
        )
    forecast = forecast_for(stack, frames_in_hour, planned_sky)
    if forecast is None:
        return _no_forecast(target_id, use, altitude_deg, "This target's stack is not in the library.")
    return RankedCandidate(
        target_id=target_id,
        use=use,
        status=CandidateStatus.RANKED,
        gain_per_hour_fraction=1.0 - forecast.noise_ratio,
        reason=" ".join(remarks),
        **common,
    )


def build_lists(candidates: Iterable[RankedCandidate]) -> tuple[list[RankedList], list[str]]:
    """Order the candidates into one ranked list for each use.

    Parameters
    ----------
    candidates : `Iterable` [`RankedCandidate`]
        All the scored candidates, in any order.

    Returns
    -------
    lists, notes : `tuple`
        The lists (imaging, photometry, spectroscopy, those with candidates),
        and a note for each list that a thin dataset leads. In a list the
        ranked targets come first, best gain first and those whose gain is
        only a best case after the others, then the stopped targets
        at zero, then the new ones and those with no forecast, which have no
        rank.
    """
    by_use: dict[RankedUse, list[RankedCandidate]] = defaultdict(list)
    for candidate in candidates:
        by_use[candidate.use].append(candidate)
    lists: list[RankedList] = []
    notes: list[str] = []
    for use in RankedUse:
        group = by_use.get(use)
        if not group:
            continue
        ranked = sorted(
            (c for c in group if c.status == CandidateStatus.RANKED),
            key=lambda c: (c.best_case, -(c.gain_per_hour_fraction or 0.0), c.target_id),
        )
        stopped = sorted((c for c in group if c.status == CandidateStatus.STOPPED), key=lambda c: c.target_id)
        unranked = sorted(
            (c for c in group if c.status in (CandidateStatus.NEW, CandidateStatus.NO_FORECAST)),
            key=lambda c: (c.status.value, c.target_id),
        )
        ordered = []
        for place, candidate in enumerate([*ranked, *stopped], start=1):
            ordered.append(candidate.model_copy(update={"rank": place}))
        ordered.extend(unranked)
        lists.append(RankedList(use=use, gain_description=GAIN_DESCRIPTIONS[use], candidates=ordered))
        if ranked and ranked[0].thin_dataset:
            lead = ranked[0]
            notes.append(
                f"{lead.target_id} leads the {use.value} list with a thin dataset "
                f"({lead.effective_hours_so_far or 0.0:.1f} h so far). One more hour cuts a short history "
                "more than a long one, so check that it is also the target you want."
            )
    return lists, notes


def summarize_sky(
    epoch_seconds: float,
    site: SiteProfile,
    models: Mapping[str, SkyModel],
    unavailable: Sequence[str],
) -> TonightSkyModel:
    """Describe the sky the ranking assumed.

    Parameters
    ----------
    epoch_seconds : `float`
        The planning time, in seconds since the Unix epoch.
    site : `SiteProfile`
        The observing site.
    models : `Mapping` [`str`, `SkyModel`]
        The fitted models by key.
    unavailable : `Sequence` [`str`]
        The settings that have no model, with reasons.

    Returns
    -------
    sky : `TonightSkyModel`
        The Moon at the planning time, the models' quality and the labels
        that mark it as a tentative model.
    """
    geometry = sky_geometry(
        [epoch_seconds], [0.0], [0.0], site.latitude_deg, site.longitude_deg, site.elevation_m
    )
    moon = geometry[0] if geometry else None
    return TonightSkyModel(
        at=datetime.fromtimestamp(epoch_seconds, tz=UTC),
        moon_altitude_deg=moon.moon_altitude_deg if moon else None,
        moon_illumination_fraction=moon.moon_illumination_fraction if moon else None,
        settings=[
            SkySettingSummary(
                setting_key=key,
                nights_used=model.nights_used,
                frames_used=model.frames_used,
                held_out_relative_error=model.held_out_relative_error,
                moon_fitted=model.moon_fitted,
            )
            for key, model in sorted(models.items())
        ],
        unavailable=list(unavailable),
    )


def _aware_utc(moment: datetime | None, now: datetime | None) -> datetime:
    """Make the planning time a time zone aware UTC time.

    Parameters
    ----------
    moment : `datetime` or `None`
        The requested time. A time with no zone counts as UTC.
    now : `datetime` or `None`
        The current time, for the caller to fix in tests.

    Returns
    -------
    moment : `datetime`
        The requested time, or now.
    """
    chosen = moment if moment is not None else (now or datetime.now(UTC))
    return chosen.replace(tzinfo=UTC) if chosen.tzinfo is None else chosen.astimezone(UTC)


def rank_tonight(
    at: datetime | None = None,
    *,
    astrometrics: Any,
    site_profile: SiteProfile | None = None,
    telescope: Telescope | None = None,
    butler: Any | None = None,
    config: Any | None = None,
    ekos_contexts: Sequence[Any] | None = None,
    candidate_target_ids: Sequence[str] | None = None,
    minimum_altitude_deg: float = 0.0,
    now: datetime | None = None,
) -> TonightRanking:
    """Rank the library targets that are up at a time by the gain from an hour.

    Nothing is stored. The ranking is worked out again on each call, so asking
    again later in the night with a new `at` re-ranks the targets.

    Parameters
    ----------
    at : `datetime`, optional
        The planning time. A time with no zone counts as UTC. The current time
        when omitted.
    astrometrics : `Astrometrics`
        The science library handle (keyword only). Its ``targets`` and
        ``quality`` are read.
    site_profile : `SiteProfile`, optional
        The observing site. When omitted it is read from `butler` (the
        stored default site, else the configured one, in memory). It is never
        stored, and a note says when no site is stored.
    telescope : `Telescope`, optional
        The imaging telescope, for its altitude limits. When omitted, the
        active telescope of `config` is used if `config` is given.
    butler : `DiskButler`, optional
        Supplies the recorded Ekos sessions (for the overheads) and, when no
        site is given, the default site.
    config : `AppConfiguration`, optional
        Supplies the active telescope and the default site.
    ekos_contexts : `Sequence`, optional
        Recorded Ekos session records for the overheads. Read from `butler`
        when omitted; with neither, the overheads are the design estimates.
    candidate_target_ids : `Sequence` [`str`], optional
        Rank only these targets. Every library target when omitted.
    minimum_altitude_deg : `float`, optional
        The lowest altitude that counts as visible when no telescope limit is
        known. The telescope's own limits override it.
    now : `datetime`, optional
        The current time, used only when `at` is omitted.

    Returns
    -------
    ranking : `TonightRanking`
        One list for each use, the sky model's description, and notes.

    Raises
    ------
    ConfigurationError
        If no site is given and none can be read.
    """
    from astrometricslib.exceptions import ConfigurationError

    when = _aware_utc(at, now)
    epoch_seconds = when.timestamp()
    if site_profile is None and butler is None:
        raise ConfigurationError(
            "rank_tonight needs a site_profile, or a butler to read the default site from."
        )
    if telescope is None and config is not None:
        from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog

        telescope = get_equipment_catalog(config).active_telescope()
    if ekos_contexts is None:
        ekos_contexts = butler.get_all("ekos_session_context") if butler is not None else []

    # The site is only read here: a ranking never stores anything.
    inputs = LibraryInputs(astrometrics, butler, config, known_site=site_profile)
    site_profile = inputs.site
    targets = list(inputs.targets().values())
    capture_settings = {
        stored.id: stored.setting for stored in astrometrics.quality.records.get_capture_settings()
    }
    models, unavailable = inputs.all_sky_models()

    location = earth_location(site_profile.latitude_deg, site_profile.longitude_deg, site_profile.elevation_m)
    floor = (
        effective_altitude_floor(telescope, None) if telescope is not None else float(minimum_altitude_deg)
    )
    overhead_cache: dict[tuple[float | None, str | None], CaptureOverheads] = {}

    def overheads_for(setting: CaptureSetting) -> CaptureOverheads:
        """Give the overheads for a capture setting, reading the records once.

        Parameters
        ----------
        setting : `CaptureSetting`
            The setting.

        Returns
        -------
        overheads : `CaptureOverheads`
            Measured from the records when there are enough, else the
            design estimates.
        """
        key = (setting.exposure_s, setting.filter_name)
        if key not in overhead_cache:
            overhead_cache[key] = estimate_capture_overheads(
                list(ekos_contexts or []),
                exposure_s=setting.exposure_s,
                filter_name=setting.filter_name,
            )
        return overhead_cache[key]

    setup = setup_in_use(astrometrics)
    wanted = set(candidate_target_ids) if candidate_target_ids is not None else None
    photometry_target_ids = inputs.targets_with_photometry()
    skipped: dict[str, int] = defaultdict(int)
    candidates: list[RankedCandidate] = []
    for target in targets:
        if wanted is not None and target.id not in wanted:
            continue
        has_photometry = target.id in photometry_target_ids
        if classify_use(target) is None:
            skipped[_NEVER_RANKED_TYPES.get(target._designation.value, "asteroid searches")] += 1
            continue
        if is_star_target(target):
            skipped["stars"] += 1
            continue
        direction = target_direction(target)
        if direction is None:
            skipped["targets with no verified position"] += 1
            continue
        altitude_deg, _azimuth_deg = compute_altaz(direction[0], direction[1], location, Time(when))
        if telescope is not None:
            visible, _zone = visibility_state_at(
                direction[0], direction[1], site_profile, telescope, when, floor
            )
        else:
            visible = altitude_deg >= floor
        if not visible:
            skipped["targets not visible at that time"] += 1
            continue
        frame_rows, stack_rows = (
            list(astrometrics.quality.records.query(target=target, level=level, library_only=True))
            for level in ("frame", "stack")
        )
        measured = build_target_observations(target, frame_rows, capture_settings)
        stacks = read_stack_frames(astrometrics, target, [*stack_rows, *frame_rows])
        if setup is not None:
            in_use = {
                target._frame_subject_id(frame)
                for frame in target.frames
                if frame.configuration_id == setup.id
            }
            stacks = [stack for stack in stacks if stack.configuration_id == setup.id]
        else:
            in_use = {o.frame_id for o in measured}
        observations = [o for o in measured if o.frame_id in in_use]
        if not observations:
            use = classify_use(target, has_photometry=has_photometry) or RankedUse.IMAGING
            candidates.append(
                _no_forecast(
                    target.id,
                    use,
                    float(altitude_deg),
                    f"No frame was measured with {setup.name}, the setup now in use.",
                )
                if measured and setup is not None
                else _new_candidate(
                    target.id, use, float(altitude_deg), "No frame of this target has been measured yet."
                )
            )
            continue
        # A target in several lists is scored once for each, on the frames of
        # that use's settings (user decision 2026-10-24, issue #95).
        uses = classify_uses(target, {o.capture_setting for o in observations}, has_photometry=has_photometry)
        for use in uses or []:
            of_use = [
                o
                for o in observations
                if _use_of_goal(
                    science_goal_for_setting(target, o.capture_setting, has_photometry=has_photometry)
                )
                == use
            ]
            frame_ids = {o.frame_id for o in of_use}
            candidates.append(
                score_candidate(
                    target.id,
                    use,
                    of_use,
                    max(
                        (stack for stack in stacks if frame_ids & set(stack.frame_ids)),
                        key=lambda stack: stack.exposure_s,
                        default=None,
                    ),
                    epoch_seconds=epoch_seconds,
                    direction=direction,
                    altitude_deg=float(altitude_deg),
                    site=site_profile,
                    sky_models=models,
                    overheads_for=overheads_for,
                    forecast_for=lambda stack, count, sky_rate, target=target: forecast_exposures(
                        astrometrics,
                        target,
                        count,
                        stack.usual_exposure_s,
                        configuration_id=stack.configuration_id,
                        filter_name=stack.filter,
                        sky_rate_e_per_s_per_px=sky_rate,
                    ),
                )
            )
    lists, notes = build_lists(candidates)
    if setup is not None:
        notes.append(f"Only stacks made with {setup.name}, the setup in use, are ranked.")
    for kind, count in sorted(skipped.items()):
        notes.append(f"{count} {kind} not ranked.")
    return TonightRanking(
        at=when,
        lists=lists,
        sky=summarize_sky(epoch_seconds, site_profile, models, unavailable),
        notes=[*inputs.notes, *notes],
    )


__all__ = [
    "AUTOFOCUS_RUNS_PER_HOUR",
    "CLOCK_HOUR_SECONDS",
    "DITHER_EVERY_FRAMES",
    "THIN_DATASET_SECONDS",
    "TONIGHT_RANKING_ENTRY",
    "TONIGHT_SKY_ENTRY",
    "build_lists",
    "classify_use",
    "classify_uses",
    "rank_tonight",
    "score_candidate",
    "summarize_sky",
]
