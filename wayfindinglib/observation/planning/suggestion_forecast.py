"""Purpose: Work out what more pictures of a target would gain.

Description: `SuggestionForecast` answers, for one target, whether to suggest
it, with which exposures, and how much one more hour would help its stack. The
science library makes the forecast and owns the rule for a stack's target
(`stack_frames`). This module adds what depends on the night:

* **When the target is clear.** `NightSky` finds the longest time a target is
  above the telescope's limits while the night is dark. A target that is not
  clear for an hour is not suggested for that night.
* **The sky.** The new frames get the sky rate that the user's own sky model
  predicts for the target at its highest point that night (`sky_model`). With
  no model, or no night, the sky of the target's past frames is used.
* **The clock.** An hour holds fewer than 3600 seconds of exposure, because
  downloads, dithers and refocusing take time (`capture_overheads`).

A target is judged by the stack made with the setup in use, because the new
frames go into that one. The exposure asked for is the smallest of three:

* up to the target: the frames after which one more hour makes faint stars
  less than 5% clearer (the library's ``more_time_helps``);
* the most one suggestion asks for (`MOST_SUGGESTED_HOURS`);
* what fits into the clear time of the night.

The reason states the time still to the target and what one more hour gives.

Never suggested: stars and bodies of the solar system, comets, calibration
folders, asteroid searches, and a stack that one more hour would not make 5%
clearer. A target that lacks data gets no answer, which leaves its suggestion
as it is.
"""

import hashlib
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from itertools import groupby
from typing import Any

import astropy.units as u
from astropy.coordinates import AltAz, SkyCoord
from astropy.time import Time

from astrometricslib import CaptureSetting, FilterType, Target, Telescope
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.astronomy.solar_position import solar_altitude_deg
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType
from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
from wayfindinglib.models.planning.planning_config import PlanningConfig
from wayfindinglib.models.planning.stored_plan import SuggestionRecord
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.night_window import resolve_night_window
from wayfindinglib.observation.planning.planning_context import PlanningContext, current_night
from wayfindinglib.observation.planning.schedule_reading import with_night_times
from wayfindinglib.observation.planning.stack_frames import (
    CHECK_CALIBRATION_TEXT,
    StackFrames,
    forecast_exposures,
    read_stack_frames,
)
from wayfindinglib.observation.planning.visibility_tasks import effective_altitude_floor
from wayfindinglib.observatory.performance.capture.allowed_capture_values import (
    AllowedCaptureValues,
    allowed_capture_values_for_camera,
    usable_offset,
)
from wayfindinglib.shared.capture_overheads import (
    AUTOFOCUS_RUNS_PER_HOUR,
    DITHER_EVERY_FRAMES,
    CaptureOverheads,
    estimate_capture_overheads,
    imaging_clock_seconds,
)
from wayfindinglib.shared.frame_observations import (
    equipment_key,
    target_direction,
    target_observations,
)
from wayfindinglib.shared.library_inputs import LibraryInputs, dominant_setting
from wayfindinglib.shared.sky_model import SkyModel, predict_sky_rate_at

__all__ = ["ClearSpan", "NightSky", "Outlook", "SuggestionForecast", "Verdict", "why_never_suggested"]

HOUR = timedelta(hours=1)
"""The span the gain is worked out for, and the shortest useful clear time."""

_NEVER_SUGGESTED = {
    "solar_system": "It is a body of the solar system.",
    "comet": "It is a comet.",
    "calibration": "It is a calibration folder.",
}
"""The kinds of target (`TargetObjectType` values) that are left out."""


MOST_SUGGESTED_HOURS = TunedParameter(
    name="wayfinding.most_suggested_exposure_hours",
    default=3.0,
    unit="hours",
    description="The most exposure one suggestion asks for.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
)
"""The most exposure one suggestion asks for. It is about the longest run on
one target in one night so far with the ZWO ASI533MM Pro: 3.1 hours, with a
median of 0.7 hours over 24 target-nights. Design estimate."""

_SEARCH_LIMIT_S = 1000 * HOUR.total_seconds()
"""A search for the target gives up here. With no leftover noise the target is
near 10 hours in total, so this is never reached."""


class Verdict(StrEnum):
    """What to do about a target's suggestion."""

    SUGGEST = "suggest"
    ENOUGH = "enough"
    NOT_UP = "not_up"
    NEVER = "never"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ClearSpan:
    """The longest time a target is clear in one night.

    Parameters
    ----------
    start, end : `datetime.datetime`
        When it begins and ends.
    highest : `datetime.datetime`
        When the target is highest in it.
    """

    start: datetime
    end: datetime
    highest: datetime


@dataclass(frozen=True)
class Outlook:
    """The answer for one target.

    Parameters
    ----------
    target_id : `str`
        The target.
    verdict : `Verdict`
        What to do about its suggestion.
    cause : `str`, optional
        Why it is not suggested. Empty for `Verdict.SUGGEST`.
    exposures : `ExposureRequest`, optional
        What to take. Only for `Verdict.SUGGEST`.
    suggestion : `SuggestionRecord`, optional
        The reason and the gain. Only for `Verdict.SUGGEST`.
    floor_known : `bool`, optional
        Whether the part of the noise that stays is known. Without it the
        gain is the best case.
    configuration_id : `str` or `None`, optional
        The equipment of the stack.
    stacked_at : `datetime.datetime`, optional
        When the stack was made.
    """

    target_id: str
    verdict: Verdict
    cause: str = ""
    exposures: ExposureRequest | None = None
    suggestion: SuggestionRecord | None = None
    floor_known: bool = False
    configuration_id: str | None = None
    stacked_at: datetime | None = None


def _tonights_dark(context: PlanningContext, night: str) -> tuple[datetime, datetime] | None:
    """Give tonight's dark hours as the cards show them.

    A night's name is a date by this computer's clock, which for part of each
    day is not the telescope's. The cards work tonight out from the Sun at the
    telescope, so tonight's hours come from them.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str`
        The observing night.

    Returns
    -------
    dark : `tuple` or `None`
        When it gets dark and light; `None` for another night, or one that
        never gets fully dark.
    """
    if night != current_night(planning_context.utc_now()):
        return None
    cards = with_night_times(
        context, ObservationSchedule(id="", night=night, configuration_id="", status="planned")
    )
    if cards.dark_start_at is None or cards.dark_end_at is None:
        return None
    return cards.dark_start_at, cards.dark_end_at


def why_never_suggested(target: Target) -> str:
    """Say why a kind of target is never suggested.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    cause : `str`
        One sentence. Empty for a target that may be suggested.
    """
    cause = _NEVER_SUGGESTED.get(target._designation.value, "")
    if cause:
        return cause
    if any(stack.asteroids for stack in target.stacks):
        return "It is an asteroid search."
    return "It is a star." if _is_star(target) else ""


_DEEP_SKY_NAME = re.compile(r"^(NGC|IC)[\s_]*\d", re.IGNORECASE)
"""An NGC or IC number at the start of a target id, such as "NGC 6888"."""


def _is_star(target: Target) -> bool:
    """Say whether a target is a star or a body of the solar system.

    An NGC or IC object is never one: SIMBAD lists NGC 6888, the Crescent
    Nebula, as the star inside it. A target whose kind no catalog gave counts
    as a star when its name is not that of a cataloged deep-sky object.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    is_star : `bool`
        `True` for a star, a planet, the Moon, the Sun or a comet.
    """
    category = target._category
    if category == "star":
        return not _DEEP_SKY_NAME.match(target.id.strip())
    return category == "solar_system" or (category is None and target._designation.value == "star")


def _minutes(seconds: float) -> int:
    """Round a duration to whole minutes, as the app does.

    Parameters
    ----------
    seconds : `float`
        The duration, in seconds.

    Returns
    -------
    minutes : `int`
        At least 1.
    """
    return max(1, math.floor(seconds / 60.0 + 0.5))


def _duration_text(minutes: int) -> str:
    """Write a duration as the app writes the length of a plan.

    Parameters
    ----------
    minutes : `int`
        The duration, in minutes.

    Returns
    -------
    text : `str`
        Such as ``"35 min"``, ``"3 h"`` or ``"1 h 44 min"``.
    """
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" if rest == 0 else f"{hours} h {rest} min"


def _frames_to_target(helps_after: Callable[[int], bool], frame_s: float) -> int | None:
    """Give the fewest more frames that reach the target.

    The rule itself is the science library's. The gain of an hour only gets
    smaller as exposure is added, so the search doubles its step and then
    halves the gap.

    Parameters
    ----------
    helps_after : `~collections.abc.Callable`
        Whether one more hour still helps after so many more frames.
    frame_s : `float`
        The length of one frame, in seconds.

    Returns
    -------
    frame_count : `int` or `None`
        At least 1. `None` when the target is not found.
    """
    low, high = 0, 1
    while helps_after(high):
        if high * frame_s > _SEARCH_LIMIT_S:
            return None
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if helps_after(middle) else (low, middle)
    return high


def _hour_sentence(hour_gain: float, *, subject: str, at_best: bool) -> str:
    """Write how much clearer one more hour makes a stack.

    Parameters
    ----------
    hour_gain : `float`
        0.07 is 7%.
    subject : `str`
        What becomes clearer, such as ``"faint stars"``.
    at_best : `bool`
        `True` when the noise that stays is not known.

    Returns
    -------
    sentence : `str`
        One sentence.
    """
    percent = math.floor(100.0 * hour_gain + 0.5)
    clearer = "less than 1%" if percent < 1 else f"{percent}%"
    lead = "At best, one" if at_best else "One"
    return f"{lead} more hour makes {subject} {clearer} clearer."


def _reason(
    hour_gain: float,
    *,
    subject: str,
    at_best: bool,
    more_s: float | None,
    asked_s: float,
    now_s: float,
) -> str:
    """Write the reason of a suggestion.

    Each duration is rounded to whole minutes first, and the target is written
    as the sum, so the stack's time plus the time still to take is always the
    target shown.

    Parameters
    ----------
    hour_gain : `float`
        How much clearer one more hour of exposure makes the stack.
    subject : `str`
        What becomes clearer.
    at_best : `bool`
        `True` when the noise that stays is not known.
    more_s : `float` or `None`
        The exposure from the stack to the target, in seconds.
    asked_s : `float`
        The exposure the suggestion asks for, in seconds.
    now_s : `float`
        The exposure the stack has, in seconds.

    Returns
    -------
    reason : `str`
        The time to the target, and what one more hour gives.
    """
    hour = _hour_sentence(hour_gain, subject=subject, at_best=at_best)
    if more_s is None:
        return hour
    more = _minutes(more_s)
    target = _duration_text(_minutes(now_s) + more)
    night = "" if asked_s >= more_s else f", {_duration_text(_minutes(asked_s))} of it in one night"
    return f"{_duration_text(more)} more reaches the target of {target}{night}. {hour}"


def _passed_cause(hour_gain: float, *, subject: str, at_best: bool, now_s: float) -> str:
    """Write why a stack past its target is not suggested.

    Parameters
    ----------
    hour_gain : `float`
        How much clearer one more hour of exposure makes the stack.
    subject : `str`
        What becomes clearer.
    at_best : `bool`
        `True` when the noise that stays is not known.
    now_s : `float`
        The exposure the stack has, in seconds.

    Returns
    -------
    cause : `str`
        The stack's time, and what one more hour gives.
    """
    hour = _hour_sentence(hour_gain, subject=subject, at_best=at_best)
    return f"{_duration_text(_minutes(now_s))} now, past the target. {hour}"


class NightSky:
    """When targets are clear in one night.

    Parameters
    ----------
    night : `str`
        The observing night, ``YYYY-MM-DD``.
    site : `SiteProfile`
        The observing site.
    telescope : `Telescope` or `None`
        The telescope, for its altitude limits.
    dark : `tuple` [`~datetime.datetime`, `~datetime.datetime`], optional
        When it gets dark and light, when the caller knows: tonight's as the
        cards show them. Else they are worked out from the night's date.

    Attributes
    ----------
    dusk, dawn : `datetime.datetime`
        When it gets dark and light.
    """

    def __init__(
        self,
        night: str,
        site: SiteProfile,
        telescope: Telescope | None,
        dark: tuple[datetime, datetime] | None = None,
    ) -> None:
        if dark is None:
            dusk, dawn = resolve_night_window(site, date.fromisoformat(night))
            dark = dusk.replace(tzinfo=UTC), dawn.replace(tzinfo=UTC)
        self.dusk, self.dawn = dark
        midpoint = self.dusk + (self.dawn - self.dusk) / 2
        self.is_fully_dark = (
            solar_altitude_deg(
                earth_location(site.latitude_deg, site.longitude_deg, site.elevation_m),
                Time(midpoint.replace(tzinfo=None)),
            )
            <= PlanningConfig().twilight_sun_altitude_deg
        )
        self._site = site
        self._lowest_deg, self._highest_deg = 0.0, 90.0
        if telescope is not None and telescope.altitude_limits_enabled:
            self._lowest_deg = max(0.0, effective_altitude_floor(telescope, None))
            self._highest_deg = telescope.max_altitude_deg
        step = timedelta(minutes=PlanningConfig().night_window_time_step_min)
        self._times = [self.dusk + step * index for index in range(int((self.dawn - self.dusk) / step) + 1)]
        self._frame = AltAz(
            obstime=Time(self._times),
            location=earth_location(site.latitude_deg, site.longitude_deg, site.elevation_m),
        )

    def clear_span(self, ra_deg: float, dec_deg: float) -> ClearSpan | None:
        """Find the longest time a position is clear.

        Parameters
        ----------
        ra_deg, dec_deg : `float`
            The position, in degrees.

        Returns
        -------
        span : `ClearSpan` or `None`
            The time, or `None` when it is never clear.
        """
        place = SkyCoord(ra=ra_deg * u.deg, dec=dec_deg * u.deg, frame="icrs").transform_to(self._frame)
        altitudes, azimuths = place.alt.deg, place.az.deg

        def is_clear(index: int) -> bool:
            """Check one moment against the limits and the blocked parts.

            Returns
            -------
            clear : `bool`
                Whether the telescope may point there.
            """
            altitude = float(altitudes[index])
            return self._lowest_deg <= altitude <= self._highest_deg and not any(
                zone.contains_azimuth(float(azimuths[index])) and altitude < zone.min_clear_altitude_deg
                for zone in self._site.avoidance_zones
            )

        runs = [list(run) for clear, run in groupby(range(len(self._times)), key=is_clear) if clear]
        if not runs:
            return None
        longest = max(runs, key=len)
        return ClearSpan(
            start=self._times[longest[0]],
            end=self._times[longest[-1]],
            highest=self._times[max(longest, key=lambda index: altitudes[index])],
        )


class SuggestionForecast:
    """Judge targets for one night, or for no night in particular.

    What the whole library shares (the site, the sky models, the overheads)
    is read once and kept, so make one for each refresh.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    night : `str` or `None`
        The observing night. With `None`, no target is left out because it is
        not up, and the sky is that of the past frames.
    """

    def __init__(self, context: PlanningContext, night: str | None) -> None:
        self._astrometrics = context.astrometrics
        # New frames are taken with the default setup, which follows the
        # equipment chosen in the app.
        self.setup = context.astrometrics.equipment.get_default()
        self.inputs = LibraryInputs(context.astrometrics, context.butler, context.config)
        self.sky: NightSky | None = None
        self._models: dict[str, SkyModel] = {}
        self._allowed: dict[str, AllowedCaptureValues] = {}
        if night is not None:
            from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog

            telescope = get_equipment_catalog(context.config).active_telescope()
            self.sky = NightSky(night, self.inputs.site, telescope, _tonights_dark(context, night))
            self._models = self.inputs.all_sky_models()
        self._sessions = context.butler.get_all("ekos_session_context")
        self._overheads: dict[tuple[float | None, str | None], CaptureOverheads] = {}

    def clear_span(self, target: Target) -> ClearSpan | None:
        """Find when a target is clear in the night.

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        span : `ClearSpan` or `None`
            The time, or `None` with no night, no position, or when it is
            never clear.
        """
        direction = target_direction(target)
        return None if self.sky is None or direction is None else self.sky.clear_span(*direction)

    def _offset_for(self, setting: CaptureSetting) -> int | None:
        """Give the offset to take more frames of a setting with.

        Parameters
        ----------
        setting : `CaptureSetting`
            The setting of the frames already taken.

        Returns
        -------
        offset : `int` or `None`
            An offset the camera may use (see `usable_offset`).
        """
        allowed = self._allowed.get(setting.camera)
        if allowed is None:
            allowed = self._allowed[setting.camera] = allowed_capture_values_for_camera(
                self._astrometrics, setting.camera, self.inputs.capture_settings
            )
        return usable_offset(allowed, setting)

    def overheads(self, exposure_s: float | None, filter_name: str | None = None) -> CaptureOverheads:
        """Give the time lost between exposures, reading the records once.

        Parameters
        ----------
        exposure_s : `float` or `None`
            The length of an exposure.
        filter_name : `str` or `None`, optional
            The filter.

        Returns
        -------
        overheads : `CaptureOverheads`
            Measured from the Ekos sessions when there are enough, else the
            design estimates.
        """
        key = (exposure_s, filter_name)
        if key not in self._overheads:
            self._overheads[key] = estimate_capture_overheads(
                self._sessions, exposure_s=exposure_s, filter_name=filter_name
            )
        return self._overheads[key]

    def clock_time(self, exposures: Sequence[ExposureRequest]) -> timedelta:
        """Say how long a plan takes by the clock.

        Parameters
        ----------
        exposures : `~collections.abc.Sequence` [`ExposureRequest`]
            The rows of the plan.

        Returns
        -------
        clock_time : `datetime.timedelta`
            The time, with downloads, dithers and refocusing.
        """
        return timedelta(
            seconds=sum(
                imaging_clock_seconds(row.count, row.exposure_s, self.overheads(row.exposure_s))
                for row in exposures
            )
        )

    def judge(self, target: Target) -> Outlook:
        """Say whether to suggest a target, and what it would gain.

        Parameters
        ----------
        target : `Target`
            The library target.

        Returns
        -------
        outlook : `Outlook`
            The answer. A target used in several ways gets the one an hour
            helps most.
        """
        cause = why_never_suggested(target)
        if cause:
            return Outlook(target.id, Verdict.NEVER, cause)
        span = None
        if self.sky is not None:
            if target_direction(target) is None:
                return Outlook(target.id, Verdict.UNKNOWN, "Their position is not known.")
            span = self.clear_span(target)
            if span is None or span.end - span.start < HOUR:
                return Outlook(target.id, Verdict.NOT_UP, "It is not clear for an hour that night.")
        stacks = read_stack_frames(
            self._astrometrics,
            target,
            target_observations(target, self.inputs.telescopes),
            None if self.setup is None else self.setup.id,
        )
        if not stacks:
            return Outlook(target.id, Verdict.UNKNOWN, "They have no stack made with the setup in use.")
        answers = [
            self._judge_stack(target, use, stack, span)
            for use, stack in self._stack_of_each_use(target, stacks).items()
        ]
        suggested = [answer for answer in answers if answer.suggestion is not None]
        if suggested:
            return max(
                suggested, key=lambda answer: (answer.floor_known, answer.suggestion.noise_reduction_per_hour)
            )
        return next((answer for answer in answers if answer.verdict == Verdict.UNKNOWN), answers[0])

    def _stack_of_each_use(self, target: Target, stacks: Sequence[StackFrames]) -> dict[str, StackFrames]:
        """Pick the longest stack for each thing a target is used for.

        A target with pictures and spectra has a stack of each.

        Parameters
        ----------
        target : `Target`
            The target.
        stacks : `~collections.abc.Sequence` [`StackFrames`]
            Its stacks.

        Returns
        -------
        chosen : `dict` [`str`, `StackFrames`]
            The stack, by its use: ``"imaging"``, ``"photometry"`` or
            ``"spectroscopy"``.
        """
        # Photometry gives a frame its sensitivity, and a star its light curve.
        has_photometry = (
            any(frame.quality.sensitivity_mag is not None for frame in target.frames)
            or self._astrometrics.stars.query(target=target, has_photometry=True, limit=1).items
        )
        use_of_images = "photometry" if has_photometry else "imaging"
        by_use: dict[str, StackFrames] = {}
        for stack in stacks:
            use = "spectroscopy" if dominant_setting(stack.frames).is_spectral else use_of_images
            if use not in by_use or by_use[use].exposure_s < stack.exposure_s:
                by_use[use] = stack
        return by_use

    def _expected_sky(self, target: Target, setting: CaptureSetting, span: ClearSpan | None) -> float | None:
        """Predict the sky of the new frames.

        Parameters
        ----------
        target : `Target`
            The target.
        setting : `CaptureSetting`
            The setting they are taken with.
        span : `ClearSpan` or `None`
            When the target is clear.

        Returns
        -------
        sky_rate : `float` or `None`
            Electrons per second per pixel, or `None` for the sky of the past
            frames.
        """
        model = self._models.get(equipment_key(setting))
        direction = target_direction(target)
        if model is None or span is None or direction is None:
            return None
        site = self.inputs.site
        return predict_sky_rate_at(
            model,
            span.highest.timestamp(),
            *direction,
            site.latitude_deg,
            site.longitude_deg,
            site.elevation_m,
        ).sky_rate_e_per_s_per_px

    def _judge_stack(
        self,
        target: Target,
        use: str,
        stack: StackFrames,
        span: ClearSpan | None,
    ) -> Outlook:
        """Work out what more exposure would do for one stack.

        Parameters
        ----------
        target : `Target`
            The target.
        use : `str`
            What the stack is used for.
        stack : `StackFrames`
            The stack.
        span : `ClearSpan` or `None`
            When the target is clear, or `None` with no night.

        Returns
        -------
        outlook : `Outlook`
            The answer for this stack.
        """
        configuration_id, filter_name = stack.stack.configuration_id, stack.stack.filter

        def forecast(count: int, exposure_s: float, sky_rate: float | None = None) -> Any:
            """Ask what more exposures would do for this stack.

            Returns
            -------
            forecast : `StackForecast`
                The forecast, under the sky of the stack's own frames unless
                another is given.
            """
            return forecast_exposures(
                self._astrometrics,
                target,
                count,
                exposure_s,
                configuration_id=configuration_id,
                filter_name=filter_name,
                sky_rate_e_per_s_per_px=sky_rate,
            )

        subject = "the spectrum" if use == "spectroscopy" else "faint stars"
        noise_ratio = stack.stack.quality.noise_over_predicted
        at_best = noise_ratio is None
        # The words speak of an hour of exposure under the stack's own sky, as
        # the app's chart does.
        hour_gain = 1.0 / forecast(1, HOUR.total_seconds()).noise_ratio - 1.0
        if stack.more_time_helps is False:
            cause = _passed_cause(hour_gain, subject=subject, at_best=at_best, now_s=stack.exposure_s)
            # Above this ratio, most of the noise is the part that stays.
            if noise_ratio is not None and noise_ratio**2 > 2.0:
                cause += f" {CHECK_CALIBRATION_TEXT}"
            return Outlook(target.id, Verdict.ENOUGH, cause)
        length = stack.usual_exposure_s
        setting = dominant_setting([
            frame for frame in stack.frames if frame.capture_setting.exposure_s == length
        ])
        overheads = self.overheads(length, setting.filter_name)
        per_frame_s = (
            length
            + overheads.download_seconds
            + overheads.dither_settle_seconds / resolve_parameter(DITHER_EVERY_FRAMES).value
        )
        refocus_s = resolve_parameter(AUTOFOCUS_RUNS_PER_HOUR).value * overheads.autofocus_seconds
        frames_in_hour = max(1, int((HOUR.total_seconds() - refocus_s) // per_frame_s))
        target_count = _frames_to_target(
            lambda more: forecast(more, length).more_time_helps is not False, length
        )
        most_s = resolve_parameter(MOST_SUGGESTED_HOURS).value * HOUR.total_seconds()
        count = max(1, int(most_s // length))
        if target_count is not None:
            count = min(count, target_count)
        if span is not None:
            available_s = (span.end - span.start).total_seconds()
            needed_s = imaging_clock_seconds(count, length, overheads)
            if needed_s > available_s:
                count = max(1, int(count * available_s / needed_s))
                while count > 1 and imaging_clock_seconds(count, length, overheads) > available_s:
                    count -= 1
        sky_rate = self._expected_sky(target, setting, span)
        hour, planned = (forecast(frames, length, sky_rate) for frames in (frames_in_hour, count))
        reason = _reason(
            hour_gain,
            subject=subject,
            at_best=at_best,
            more_s=None if target_count is None else target_count * length,
            asked_s=count * length,
            now_s=stack.exposure_s,
        )
        floor_known = not at_best
        magnitude_now = stack.stack.quality.limiting_magnitude
        return Outlook(
            target.id,
            Verdict.SUGGEST,
            exposures=ExposureRequest(
                frame_type=FrameType.LIGHT,
                filter=filter_name or FilterType.NONE,
                exposure_s=length,
                count=count,
                gain=setting.gain,
                offset=self._offset_for(setting),
                binning=setting.binning,
            ),
            suggestion=SuggestionRecord(
                reason=reason,
                confidence="partly_measured" if floor_known else "estimate",
                use=use,
                noise_reduction_per_hour=round(1.0 - hour.noise_ratio, 4),
                limiting_magnitude_now=None if magnitude_now is None else round(magnitude_now, 2),
                limiting_magnitude_after=(
                    None if planned.limiting_magnitude is None else round(planned.limiting_magnitude, 2)
                ),
                evidence_fingerprint=_fingerprint(use, stack),
            ),
            floor_known=floor_known,
            configuration_id=configuration_id,
            stacked_at=stack.stack.created_at,
        )


def _fingerprint(use: str, stack: StackFrames) -> str:
    """Make a short code for the stack behind a suggestion.

    It does not depend on the night. The exposure is rounded to two figures,
    so a few more frames are not new evidence.

    Parameters
    ----------
    use : `str`
        What the stack is used for.
    stack : `StackFrames`
        The stack.

    Returns
    -------
    fingerprint : `str`
        Sixteen hexadecimal characters.
    """
    evidence = [
        use,
        stack.stack.configuration_id,
        None if stack.stack.filter is None else stack.stack.filter.value,
        round(stack.usual_exposure_s),
        float(f"{stack.exposure_s:.2g}"),
    ]
    return hashlib.sha256(json.dumps(evidence).encode()).hexdigest()[:16]
