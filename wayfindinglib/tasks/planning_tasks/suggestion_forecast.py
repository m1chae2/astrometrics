"""Purpose: Work out what more pictures of a target would gain.

Description: `SuggestionForecast` answers, for one target, whether to suggest
it, with which exposures, and by how much one hour would lower the noise of
its stack. The science library makes the forecast (`stack_frames`). This
module adds what depends on the night:

* **When the target is clear.** `NightSky` finds the longest time a target is
  above the telescope's limits while the night is dark. A target that is not
  clear for an hour is not suggested for that night.
* **The sky.** The new frames get the sky rate that the user's own sky model
  predicts for the target at its highest point that night (`sky_model`). With
  no model, or no night, the sky of the target's past frames is used.
* **The clock.** An hour holds fewer than 3600 seconds of exposure, because
  downloads, dithers and refocusing take time (`capture_overheads`).

A target is judged by the stack made with the setup in use, because the new
frames go into that one. The exposures asked for are as much again as the
stack holds, or what fits into the clear time of the night if that is less.

Never suggested: stars and bodies of the solar system, comets, calibration
folders, asteroid searches, and a stack whose noise barely falls with more
time. A target that lacks data gets no answer, which leaves its suggestion as
it is.
"""

import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from itertools import groupby

import astropy.units as u
from astropy.coordinates import AltAz, SkyCoord
from astropy.time import Time

from astrometricslib import CaptureSetting, FilterType, Target, Telescope
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.analytics.result_quality.allowed_capture_values import (
    AllowedCaptureValues,
    allowed_capture_values_for_camera,
    usable_offset,
)
from wayfindinglib.analytics.result_quality.capture_overheads import (
    AUTOFOCUS_RUNS_PER_HOUR,
    DITHER_EVERY_FRAMES,
    CaptureOverheads,
    estimate_capture_overheads,
    imaging_clock_seconds,
)
from wayfindinglib.analytics.result_quality.frame_observations import FrameObservation, equipment_key
from wayfindinglib.analytics.result_quality.library_inputs import (
    LibraryInputs,
    build_target_observations,
    dominant_setting,
    target_direction,
)
from wayfindinglib.analytics.result_quality.sky_model import SkyModel, predict_sky_rate_at
from wayfindinglib.analytics.result_quality.stack_frames import (
    BEST_CASE_TEXT,
    CHECK_CALIBRATION_TEXT,
    StackFrames,
    forecast_exposures,
    read_stack_frames,
)
from wayfindinglib.astronomy.coordinate_transforms import earth_location
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.observation import ExposureRequest, FrameType
from wayfindinglib.models.planning.planning_config import PlanningConfig
from wayfindinglib.models.planning.stored_plan import SuggestionRecord
from wayfindinglib.tasks.planning_tasks.night_window import resolve_night_window
from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext
from wayfindinglib.tasks.planning_tasks.visibility_tasks import effective_altitude_floor

__all__ = ["ClearSpan", "NightSky", "Outlook", "SuggestionForecast", "Verdict", "why_never_suggested"]

HOUR = timedelta(hours=1)
"""The span the gain is worked out for, and the shortest useful clear time."""

_NEVER_SUGGESTED = {
    "solar_system": "It is a body of the solar system.",
    "comet": "It is a comet.",
    "calibration": "It is a calibration folder.",
}
"""The kinds of target (`TargetObjectType` values) that are left out."""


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


def _use_of(target: Target, setting: CaptureSetting | None, has_photometry: bool) -> str:
    """Name what a stack is used for.

    Parameters
    ----------
    target : `Target`
        The target.
    setting : `CaptureSetting` or `None`
        The setting most of the stack's frames were taken with. With `None`
        the frames of the target decide.
    has_photometry : `bool`
        Whether photometry has been run on the target.

    Returns
    -------
    use : `str`
        ``"imaging"``, ``"photometry"`` or ``"spectroscopy"``.
    """
    if setting is None:
        is_spectral = 2 * sum(frame.is_spectral for frame in target.frames) > len(target.frames)
    else:
        is_spectral = setting.filter_name is not None and setting.is_spectral
    if is_spectral:
        return "spectroscopy"
    return "photometry" if has_photometry else "imaging"


def _duration_text(seconds: float) -> str:
    """Write a duration for the reason of a suggestion.

    Parameters
    ----------
    seconds : `float`
        The duration, in seconds.

    Returns
    -------
    text : `str`
        Minutes below two hours (``"35 min"``), else hours (``"3.5 h"``).
    """
    return f"{seconds / 60.0:.0f} min" if seconds < 7200.0 else f"{seconds / 3600.0:.1f} h"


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

    Attributes
    ----------
    dusk, dawn : `datetime.datetime`
        When it gets dark and light.
    """

    def __init__(self, night: str, site: SiteProfile, telescope: Telescope | None) -> None:
        dusk, dawn = resolve_night_window(site, date.fromisoformat(night))
        self.dusk, self.dawn = dusk.replace(tzinfo=UTC), dawn.replace(tzinfo=UTC)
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
            self.sky = NightSky(night, self.inputs.site, telescope)
            # Listing the targets once spares the sky models a lookup of each.
            self.inputs.targets()
            self._models, _unavailable = self.inputs.all_sky_models()
        self._settings = {
            stored.id: stored.setting
            for stored in context.astrometrics.quality.records.get_capture_settings()
        }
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
                self._astrometrics, setting.camera, self._settings.values()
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
        records = self._astrometrics.quality.records
        frame_rows, stack_rows = (
            list(records.query(target=target, level=level, library_only=True)) for level in ("frame", "stack")
        )
        stacks = read_stack_frames(self._astrometrics, target, [*stack_rows, *frame_rows])
        if self.setup is not None:
            stacks = [stack for stack in stacks if stack.configuration_id == self.setup.id]
        if not stacks:
            return Outlook(target.id, Verdict.UNKNOWN, "They have no stack made with the setup in use.")
        observations = build_target_observations(target, frame_rows, self._settings)
        answers = [
            self._judge_stack(target, use, stack, own, span)
            for use, stack, own in self._stack_of_each_use(target, stacks, observations)
        ]
        suggested = [answer for answer in answers if answer.suggestion is not None]
        if suggested:
            return max(
                suggested, key=lambda answer: (answer.floor_known, answer.suggestion.noise_reduction_per_hour)
            )
        return next(
            (answer for answer in answers if answer.verdict == Verdict.UNKNOWN),
            answers[0] if answers else Outlook(target.id, Verdict.UNKNOWN, "Their frames are not measured."),
        )

    def _stack_of_each_use(
        self, target: Target, stacks: Sequence[StackFrames], observations: Sequence[FrameObservation]
    ) -> list[tuple[str, StackFrames, list[FrameObservation]]]:
        """Pick the longest stack for each thing a target is used for.

        A target with pictures and spectra has a stack of each.

        Parameters
        ----------
        target : `Target`
            The target.
        stacks : `~collections.abc.Sequence` [`StackFrames`]
            Its stacks.
        observations : `~collections.abc.Sequence` [`FrameObservation`]
            Its measured frames.

        Returns
        -------
        chosen : `list` [`tuple` [`str`, `StackFrames`, `list`]]
            The use, the stack and the stack's measured frames.
        """
        has_photometry = target.id in self.inputs.targets_with_photometry()
        by_use: dict[str, tuple[StackFrames, list[FrameObservation]]] = {}
        for stack in stacks:
            members = set(stack.frame_ids)
            own = [observation for observation in observations if observation.frame_id in members]
            use = _use_of(target, dominant_setting(own), has_photometry)
            if use not in by_use or by_use[use][0].exposure_s < stack.exposure_s:
                by_use[use] = (stack, own)
        return [(use, stack, own) for use, (stack, own) in by_use.items()]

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
        observations: Sequence[FrameObservation],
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
        observations : `~collections.abc.Sequence` [`FrameObservation`]
            Its measured frames.
        span : `ClearSpan` or `None`
            When the target is clear, or `None` with no night.

        Returns
        -------
        outlook : `Outlook`
            The answer for this stack.
        """
        if stack.more_time_helps is False:
            return Outlook(
                target.id,
                Verdict.ENOUGH,
                "More time barely helps: as much exposure again would lower the noise by only about "
                f"{stack.noise_cut_of_doubling * 100:.0f}%. {CHECK_CALIBRATION_TEXT}",
            )
        length = stack.usual_exposure_s
        setting = dominant_setting([
            item for item in observations if item.capture_setting.exposure_s == length
        ]) or dominant_setting(observations)
        if setting is None:
            return Outlook(target.id, Verdict.UNKNOWN, "Their frames are not measured.")
        overheads = self.overheads(length, setting.filter_name)
        per_frame_s = (
            length
            + overheads.download_seconds
            + overheads.dither_settle_seconds / resolve_parameter(DITHER_EVERY_FRAMES).value
        )
        refocus_s = resolve_parameter(AUTOFOCUS_RUNS_PER_HOUR).value * overheads.autofocus_seconds
        frames_in_hour = max(1, int((HOUR.total_seconds() - refocus_s) // per_frame_s))
        count = math.ceil(stack.exposure_s / length)
        if span is not None:
            available_s = (span.end - span.start).total_seconds()
            needed_s = imaging_clock_seconds(count, length, overheads)
            if needed_s > available_s:
                count = max(1, int(count * available_s / needed_s))
                while count > 1 and imaging_clock_seconds(count, length, overheads) > available_s:
                    count -= 1
        sky_rate = self._expected_sky(target, setting, span) if stack.usual_sky_e_per_s_per_px else None
        hour, planned = (
            forecast_exposures(
                self._astrometrics,
                target,
                frames,
                length,
                configuration_id=stack.configuration_id,
                filter_name=stack.filter,
                sky_rate_e_per_s_per_px=sky_rate,
            )
            for frames in (frames_in_hour, count)
        )
        if hour is None or planned is None:
            return Outlook(target.id, Verdict.UNKNOWN, "They have no stack made with the setup in use.")
        thing = "stacked spectrum" if use == "spectroscopy" else "image"
        more, now = (
            _duration_text(round(seconds / 60.0) * 60.0) for seconds in (count * length, stack.exposure_s)
        )
        reason = (
            f"Another {more} of exposure would make the {thing} about "
            f"{(1.0 - planned.noise_ratio) * 100:.0f}% less noisy. It has {now} now."
        )
        floor_known = stack.more_time_helps is not None
        if not floor_known:
            reason += f" {BEST_CASE_TEXT}"
        magnitude_now = next(
            (
                entry.quality.limiting_magnitude
                for entry in target.stacks
                if target._frame_subject_id(entry.stacked_image) == stack.stack_subject_id
            ),
            None,
        )
        return Outlook(
            target.id,
            Verdict.SUGGEST,
            exposures=ExposureRequest(
                frame_type=FrameType.LIGHT,
                filter=stack.filter or FilterType.NONE,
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
            configuration_id=stack.configuration_id,
            stacked_at=stack.made_at,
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
        stack.configuration_id,
        None if stack.filter is None else stack.filter.value,
        round(stack.usual_exposure_s),
        float(f"{stack.exposure_s:.2g}"),
    ]
    return hashlib.sha256(json.dumps(evidence).encode()).hexdigest()[:16]
