"""Work out how the night of an observation schedule is expected to run.

The library's one answer for the cards of every app: the Sun and the Moon, each
observation's times and problems, and the events of the night in order.

The altitudes of a day do not change with the plan or the clock, so they are
kept for the night they belong to.
"""

import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from astropy.time import Time

from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.site_profile_reader import (
    configured_observer_location,
    note_missing_site,
    require_observer_location,
)
from wayfindinglib.models.equipment_and_site.site_profile import SiteProfile
from wayfindinglib.models.planning.observation import (
    ExpectedTimes,
    ExposureRequest,
    FrameType,
    Observation,
    ObservationTiming,
)
from wayfindinglib.models.planning.observation_schedule import (
    ObservationSchedule,
    ScheduleEvent,
    ScheduleMoon,
)
from wayfindinglib.observation.planning import planning_context
from wayfindinglib.observation.planning.night_window import resolve_night_window, sun_is_up
from wayfindinglib.observation.planning.planning_context import (
    PlanningContext,
)
from wayfindinglib.observation.planning.run_times import (
    Job,
    PastRun,
    RunTime,
    SkySample,
    night_events,
    run_times,
)
from wayfindinglib.observation.planning.sky_answers import get_visibility
from wayfindinglib.observation.planning.start_time import SET_START_RESERVE_S, measured_setup_s
from wayfindinglib.observation.planning.target_rise import lowest_altitude_deg
from wayfindinglib.observation.planning.target_sky import TargetSky, night_sky
from wayfindinglib.observation.planning.visibility_report import SIDEREAL_DAY_HOURS, SIDEREAL_RATE
from wayfindinglib.shared.calibration_matching import same_calibration
from wayfindinglib.shared.frame_sharing import TargetFrameReader
from wayfindinglib.shared.observation_reading import current_night, run_is_live
from wayfindinglib.shared.run_progress import RunProgress
from wayfindinglib.shared.sun_check import Visit, targets_near_sun

__all__ = ["ScheduleMemory", "with_night_times"]

logger = logging.getLogger(__name__)

_STEP_MINUTES = 10.0
"""The spacing of the Moon's distance and of the Sun's times over a day."""


@dataclass
class _Sky:
    """The altitudes of one night."""

    noon: datetime | None = None
    flip: tuple[bool, float] | None = None
    """Whether the mount flips, and how many minutes past the meridian."""
    samples: dict[str, list[SkySample]] = field(default_factory=dict)
    seen: dict[str, TargetSky] = field(default_factory=dict)


@dataclass
class ScheduleMemory:
    """What is kept between one reading of the schedule and the next."""

    noon: tuple[datetime, datetime, datetime] | None = None
    """When the noon was worked out, the noon, and until when it holds."""
    nights: dict[datetime, tuple[dict[str, datetime], Any]] = field(default_factory=dict)
    """The Sun's times and the Moon of the days looked at last, by noon."""
    sky: _Sky = field(default_factory=_Sky)
    sent_floors: dict[str, float] = field(default_factory=dict)
    """By observation id, the lowest altitudes of the night that runs."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    site: dict[str, float] | None = None
    """The observatory site the answers were worked out for."""

    def keep_for(self, site: dict[str, float]) -> None:
        """Drop everything kept when the observatory has moved."""
        if site != self.site:
            self.site, self.noon, self.nights, self.sky = site, None, {}, _Sky()
            self.sent_floors = {}


def _sun_events(
    context: PlanningContext, start: datetime, end: datetime, step_min: float
) -> tuple[list, Any]:
    """List when the Sun sets, rises and passes full dark, and the Moon.

    Returns
    -------
    events : `list` [`tuple` [`str`, `datetime`]]
        The name of each with its time. Empty when the site is not known.
    moon : `object` or `None`
        The account of the Moon over the span.
    """
    try:
        report = get_visibility(
            context,
            [{"id": "point", "ra_deg": 0.0, "dec_deg": 0.0}],
            time=start,
            until=end,
            step_min=step_min,
        )
    except (AstrometricsError, OSError, RuntimeError, ValueError) as error:
        logger.debug("The night's times could not be worked out: %s", error)
        return [], None
    names = {
        ("-0.833", "down"): "sunset",
        ("-18", "down"): "dark_start",
        ("-18", "up"): "dark_end",
        ("-0.833", "up"): "sunrise",
    }
    events = []
    for event in report.night.sun_events if report.night is not None else []:
        name = names.get((event.event.split()[2], event.going))
        if name is not None:
            events.append((name, datetime.fromisoformat(event.time)))
    return events, getattr(report.night, "moon", None)


def _shown_noon(context: PlanningContext, memory: ScheduleMemory, now: datetime) -> datetime:
    """Give the noon before the night in progress, or else the next one.

    It is the noon of the Sun at the telescope, 12 hours before the middle of
    the night. The clock of this computer may be in another time zone.

    Returns
    -------
    noon : `datetime`
        That of the night in progress; after its sunrise, the next one's.
    """
    kept = memory.noon
    if kept is not None and kept[0] <= now < kept[2]:
        return kept[1]
    # Half an hour, because one look gives at most 150 steps.
    events, _moon = _sun_events(context, now - timedelta(hours=24), now + timedelta(hours=48), 30)
    sunrise = min((moment for name, moment in events if name == "sunrise" and moment > now), default=None)
    sunsets = [moment for name, moment in events if name == "sunset"]
    sunset = None if sunrise is None else max((item for item in sunsets if item < sunrise), default=None)
    if sunrise is None or sunset is None:
        # The Sun does not cross the horizon, as beyond the polar circle.
        return _noon_without_sunsets(context, memory, now)
    middle = sunset + (sunrise - sunset) / 2
    noon = (middle - timedelta(hours=12)).replace(second=0, microsecond=0)
    memory.noon = (now, noon, sunrise)
    return noon


def _noon_without_sunsets(context: PlanningContext, memory: ScheduleMemory, now: datetime) -> datetime:
    """Give the noon of the night to show where the Sun does not set or rise.

    A window that started at the present hour would hold this night's dawn
    and the next night's dusk.

    Returns
    -------
    noon : `datetime`
        The Sun's last noon; after that night's dark, the next one.
    """
    day = timedelta(days=1)
    noon = _noon_of(context, current_night(now))
    noon += day * ((now - noon) // day)
    dark_end = _night(context, memory, noon)[0].get("dark_end")
    return noon + day if dark_end is not None and dark_end <= now else noon


def _noon_of(context: PlanningContext, night: str) -> datetime:
    """Give the noon before a named night.

    Returns
    -------
    noon : `datetime`
        That of the Sun at the telescope.
    """
    location = require_observer_location(context.config)
    site = SiteProfile(
        id="here",
        name="here",
        latitude_deg=location["latitude"],
        longitude_deg=location["longitude"],
        elevation_m=location["elevation"],
    )
    dusk, dawn = resolve_night_window(site, date.fromisoformat(night))
    noon = (dusk + (dawn - dusk) / 2 - timedelta(hours=12)).replace(second=0, microsecond=0)
    return noon.replace(tzinfo=UTC)


def _night(
    context: PlanningContext, memory: ScheduleMemory, noon: datetime
) -> tuple[dict[str, datetime], Any]:
    """Read the Sun's times and the Moon of the day that follows a noon, once.

    Returns
    -------
    times : `dict` [`str`, `datetime`]
        ``sunset``, ``dark_start``, ``dark_end`` and ``sunrise``; one the
        night does not have is left out.
    moon : `object` or `None`
        The account of the Moon.
    """
    if noon in memory.nights:
        return memory.nights[noon]
    events, moon = _sun_events(context, noon, noon + timedelta(hours=24), _STEP_MINUTES)
    found = (dict(events), moon)
    if events:
        memory.nights = {noon: found, **dict(list(memory.nights.items())[:1])}
    return found


def _crossings(
    noon: datetime, ra_deg: float, sidereal_hours: float, flip_delay_min: float
) -> list[tuple[datetime, datetime]]:
    """Say when a target crosses the meridian in the day after a noon.

    Parameters
    ----------
    noon : `datetime`
        The start of the day.
    ra_deg : `float`
        Its right ascension.
    sidereal_hours : `float`
        The sidereal time at `noon`.
    flip_delay_min : `float`
        How long after the crossing the mount changes sides.

    Returns
    -------
    crossings : `list` [`tuple` [`datetime`, `datetime`]]
        Each crossing with the time the mount changes sides.
    """
    hours = ((ra_deg / 15.0 - sidereal_hours) % 24.0) / SIDEREAL_RATE
    found = []
    while hours <= 24.0:
        crossing = noon + timedelta(hours=hours)
        found.append((crossing, crossing + timedelta(minutes=flip_delay_min)))
        hours += SIDEREAL_DAY_HOURS
    return found


def _sky_of(context: PlanningContext, memory: ScheduleMemory, noon: datetime, names: list[str]) -> _Sky:
    """Give the altitudes of the targets over a night.

    A target with no position is kept with none, so it is not read again.

    Returns
    -------
    sky : `_Sky`
        By target id, the altitudes a minute apart and what else the night
        holds for it.
    """
    engine = context.sky_engine
    flip = (engine.mount_flips, engine.meridian_flip_delay_min)
    if (memory.sky.noon, memory.sky.flip) != (noon, flip):
        memory.sky = _Sky(noon, flip)
    sky = memory.sky
    missing = sorted({name for name in names if name not in sky.samples})
    if not missing:
        return sky
    found = {name: context.astrometrics.targets.get(name) for name in missing}
    targets = [target for target in found.values() if target is not None and target.sky is not None]
    samples: dict[str, list[SkySample]] = {name: [] for name in missing}
    seen: dict[str, TargetSky] = {}
    try:
        if targets:
            positions = [(float(item.sky.ra.deg), float(item.sky.dec.deg)) for item in targets]
            site = require_observer_location(context.config)
            rows_of, moons = night_sky(positions, site, noon)
            sidereal_hours = engine.get_local_sidereal_time(Time(noon))
            for item, rows, moon_rows, (ra_deg, _dec) in zip(targets, rows_of, moons, positions, strict=True):
                samples[item.id] = rows
                crossings = _crossings(noon, ra_deg, sidereal_hours, flip[1]) if flip[0] else []
                seen[item.id] = TargetSky(moon_rows, crossings)
    except (AstrometricsError, OSError, RuntimeError, ValueError) as error:
        logger.debug("The sky over tonight could not be worked out: %s", error)
        return sky
    sky.samples.update(samples)
    sky.seen.update(seen)
    return sky


def _floors(
    context: PlanningContext, memory: ScheduleMemory, observations: list[Observation], is_running: bool
) -> dict[str, float]:
    """Give the altitude each observation must be above.

    While a night runs, each keeps the one it had when the night was started.

    Returns
    -------
    floors : `dict` [`str`, `float`]
        By observation id, in degrees.
    """
    try:
        telescope = get_equipment_catalog(context.config).active_telescope()
    except (AstrometricsError, OSError, ValueError) as error:
        logger.debug("The altitude limits are not known: %s", error)
        telescope = None
    floors = {
        item.id: lowest_altitude_deg(
            (other.plan.minimum_altitude_deg for other in observations if other.target_id == item.target_id),
            telescope,
        )
        for item in observations
    }
    if not is_running:
        memory.sent_floors = {}
        return floors
    return {key: memory.sent_floors.setdefault(key, value) for key, value in floors.items()}


def _darks_s(
    observations: list[Observation], own_darks: Sequence[tuple[ExposureRequest, int]] = ()
) -> tuple[float, float, int]:
    """Add up the calibration frames of a night, as the session takes them.

    Equal rows are taken once, with the largest count asked for. A row with no
    exposure (an automatic flat, or a bias) counts as taking no time.

    Parameters
    ----------
    observations : `list` [`Observation`]
        The night's observations, for their calibration rows.
    own_darks : `~collections.abc.Sequence` [`tuple`], optional
        The night's own calibration rows, each with the frames taken of it.

    Returns
    -------
    total_s, left_s : `float`
        The time of all of them and of those still to take.
    frames_left : `int`
        The frames still to take.
    """
    entries: list[tuple[ExposureRequest, int, int]] = []

    def add(row: ExposureRequest, taken: int) -> None:
        """Count one row in, once with the rows equal to it."""
        have = min(taken, row.count)
        place = next((index for index, entry in enumerate(entries) if same_calibration(entry[0], row)), None)
        if place is None:
            entries.append((row, row.count, have))
            return
        first, count, had = entries[place]
        entries[place] = (first, max(row.count, count), max(have, had))

    for observation in observations:
        remaining = observation.remaining
        for index, row in enumerate(observation.plan.exposures):
            if row.frame_type == FrameType.LIGHT:
                continue
            left = remaining.exposures[index] if remaining is not None else None
            # With nothing left to take, every frame of the row is there.
            add(row, left.frames_taken if left is not None else row.count)
    for row, taken in own_darks:
        add(row, taken)
    total_s = sum((row.exposure_s or 0.0) * count for row, count, _had in entries)
    left_s = sum((row.exposure_s or 0.0) * max(count - had, 0) for row, count, had in entries)
    frames_left = sum(max(count - had, 0) for _row, count, had in entries)
    return total_s, left_s, frames_left


def _progress(context: PlanningContext, observations: list[Observation]) -> RunProgress:
    """Say how far the night that runs has come.

    Returns
    -------
    progress : `RunProgress`
        What was seen of the telescope's night, or else of the app's own run.
    """
    seen = context.run_progress()
    # The app's own run is stored with its observation.
    running = [item for item in observations if item.status == "running"]
    if seen.is_running or not running:
        return seen if seen.is_running else RunProgress(taken_by_target=seen.taken_by_target)
    records = context.butler.read_plan().observations
    for item in running:
        stored = records.get(item.id)
        for run in [] if stored is None else stored.runs:
            if run.is_open and run_is_live(run):
                return RunProgress(
                    is_running=True,
                    target_id=item.target_id,
                    began=run.started_at,
                    taken_by_target=seen.taken_by_target,
                )
    return RunProgress(taken_by_target=seen.taken_by_target)


def _before(observations: list[Observation], item: Observation) -> Observation | None:
    """Give the observation in front of one in the schedule.

    Returns
    -------
    observation : `Observation` or `None`
        `None` for the first.
    """
    place = next(index for index, other in enumerate(observations) if other.id == item.id)
    return observations[place - 1] if place else None


def _times_of(
    context: PlanningContext,
    observations: list[Observation],
    unfinished: list[tuple[Observation, float]],
    progress: RunProgress,
    floors: dict[str, float],
    sky: _Sky,
    dark: dict[str, datetime],
    now: datetime,
) -> dict[str, RunTime]:
    """Work out when each unfinished observation runs.

    Returns
    -------
    times : `dict` [`str`, `RunTime`]
        By observation id.
    """
    ids = [item.target_id for item, _left_s in unfinished]
    logs = getattr(context.config, "get_logs_db_path", None)
    first_s, later_s = (
        (0.0, 0.0)
        if logs is None
        else (measured_setup_s(logs(), is_first=True), measured_setup_s(logs(), is_first=False))
    )
    # The long first setup calibrates the guider, once a night. A picture
    # taken tonight says that is done, also after a pause or a new start.
    if any(item.captured is not None and item.captured.started_at for item in observations):
        first_s = later_s
    setups = progress.setup_left_s(ids, first_s, later_s, time.monotonic())
    began, done_s = progress.began, progress.taken_s or 0.0
    # The first observation of the target the telescope is on.
    on = next((index for index, target in enumerate(ids) if target == progress.target_id), None)
    # Later observations of the job under way were set up with its first:
    # their pictures follow on the ones already taken.
    earlier = None if on is None else _before(observations, unfinished[on][0])
    if earlier is not None and earlier.target_id == progress.target_id and began is not None:
        ended = getattr(earlier.captured, "ended_at", None)
        # One that ended before this start was of an earlier send.
        if ended is not None and ended > began and all(item.id != earlier.id for item, _ in unfinished):
            began, done_s = ended, 0.0
    jobs = [
        Job(
            observation_id=item.id,
            exposures_s=left_s,
            setup_s=setups[index],
            floor_deg=floors[item.id],
            sky=sky.samples.get(item.target_id, []),
            began=began if index == on else None,
            target_id=item.target_id,
            timing=str(getattr(item.plan.timing, "value", item.plan.timing)),
            timing_at=item.plan.timing_at,
            setup_done_s=done_s,
            awaits_first=not item.light_frames_taken,
            reserve_s=SET_START_RESERVE_S
            if setups[index] and item.plan.timing == ObservationTiming.START_AT
            else 0.0,
            is_current=index == on,
            was_cut=(
                index != on
                and item.captured is not None
                and item.captured.started_at is not None
                and began is not None
                and item.captured.started_at < began
            ),
        )
        for index, (item, left_s) in enumerate(unfinished)
    ]
    return run_times(
        jobs,
        now,
        is_running=progress.is_running,
        dark_starts=dark.get("dark_start"),
        dark_ends=dark.get("dark_end"),
    )


def _moon(moon: Any, times: dict[str, datetime]) -> tuple[ScheduleMoon | None, list]:
    """Give the Moon between sunset and sunrise.

    Returns
    -------
    moon : `ScheduleMoon` or `None`
        `None` when the night is not known.
    up : `list`
        When it is above the horizon.
    """
    if moon is None:
        return None, []
    up = [(datetime.fromisoformat(s.start), datetime.fromisoformat(s.end)) for s in moon.above_horizon]
    sunset, sunrise = times.get("sunset"), times.get("sunrise")
    if sunset is None or sunrise is None:
        return None, up
    found = ScheduleMoon(
        illumination_percent=round(moon.illumination_fraction * 100.0),
        is_up_at_sunset=any(rises <= sunset < sets for rises, sets in up),
        rise_at=next((rises for rises, _sets in up if sunset < rises < sunrise), None),
        set_at=next((sets for _rises, sets in up if sunset < sets < sunrise), None),
    )
    return found, up


def with_night_times(context: PlanningContext, stored: ObservationSchedule) -> ObservationSchedule:
    """Work out how a night is expected to run, and set it on its schedule.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    stored : `ObservationSchedule`
        The schedule as read; it is not changed.

    Returns
    -------
    schedule : `ObservationSchedule`
        A copy with the Sun's and the Moon's times, the picture and dark
        counts, the events, and each observation's expected times. With no
        site set, only the counts.
    """
    now = planning_context.utc_now()
    tonight = current_night(now)
    wanted = stored.night
    observations = [item.model_copy() for item in stored.observations]
    schedule = stored.model_copy(update={"observations": observations})
    schedule.light_frames = sum(item.light_frames for item in observations)
    schedule.light_frames_taken = sum(item.light_frames_taken for item in observations)
    unfinished = [
        (item, item.light_left_s)
        for item in observations
        if item.status in ("planned", "running") and item.remaining is not None and item.light_left_s > 0
    ]
    schedule.light_left_s = sum(left_s for _item, left_s in unfinished)
    own_darks = []
    if schedule.calibration:
        # How a row is counted is stored beside it.
        record = context.butler.read_plan().schedules.get(stored.id)
        frames = TargetFrameReader(context.astrometrics)
        own_darks = [
            (row, 0 if record is None else frames.own_calibration_taken(record, row))
            for row in schedule.calibration
        ]
    schedule.calibration_taken = [taken for _row, taken in own_darks]
    schedule.events = []
    site = configured_observer_location(context.config)
    if site is None:
        note_missing_site()
        return schedule
    memory = context.schedule_memory
    with memory.lock:
        memory.keep_for(site)
        noon = _shown_noon(context, memory, now) if wanted == tonight else _noon_of(context, wanted)
        dark, moon_report = _night(context, memory, noon)
        schedule.moon, moon_up = _moon(moon_report, dark)
        schedule.sunset_at = dark.get("sunset")
        schedule.dark_start_at = dark.get("dark_start")
        schedule.dark_end_at = dark.get("dark_end")
        schedule.sunrise_at = dark.get("sunrise")
        if not observations and not schedule.calibration:
            return schedule
        progress = _progress(context, observations) if wanted == tonight else RunProgress()
        sky = _sky_of(context, memory, noon, [item.target_id for item in observations])
        floors = _floors(context, memory, observations, progress.is_running)
    by_day = wanted == tonight and sun_is_up(site, now)
    # A session that runs by day was started so: the dark is no part of it.
    reckoned = {} if by_day and progress.is_running else dark
    # From dawn to noon the night is over, and nothing is expected of it.
    is_over = by_day and not progress.is_running and schedule.dark_end_at is not None
    is_over = is_over and now >= schedule.dark_end_at
    times = (
        {} if is_over else _times_of(context, observations, unfinished, progress, floors, sky, reckoned, now)
    )
    lit = 0.0 if moon_report is None else moon_report.illumination_fraction
    waiting = {item.id for item, _left_s in unfinished}
    for item in observations:
        entry = ExpectedTimes()
        expected = times.get(item.id)
        if expected is not None:
            entry.start_at = expected.pictures_from or expected.start
            entry.end_at = expected.end
            entry.problem_kind = expected.problem_kind
            entry.problem_at = expected.problem_at
            entry.problem_target = expected.problem_target
            entry.wait_kind = expected.wait_kind
            entry.wait_until = expected.wait_until
        elif item.id in waiting and item.target_id in sky.samples and not is_over:
            # It cannot start tonight: the warning stays, with no time.
            entry.problem_kind, entry.problem_at = _never_starts(
                sky.samples[item.target_id], floors[item.id], now, schedule
            )
        seen = sky.seen.get(item.target_id)
        if seen is not None:
            when = (entry.start_at, entry.end_at, floors[item.id])
            entry.moon_distance_deg = seen.moon_distance(*when)
            if moon_report is not None:
                entry.is_moon_close = seen.is_moon_close(*when, lit, moon_up)
            if expected is not None:
                entry.meridian_flip_at = seen.flip_between(entry.start_at, entry.end_at)
        item.expected = entry
    if by_day:
        _mark_near_sun(context, site, unfinished, now)
    schedule.events = _events(observations, unfinished, progress, times, schedule, now, own_darks)
    return schedule


def _mark_near_sun(
    context: PlanningContext,
    site: dict[str, float],
    unfinished: list[tuple[Observation, float]],
    now: datetime,
) -> None:
    """Say on each observation that a start now would need a solar filter.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    site : `dict`
        The telescope's place.
    unfinished : `list`
        The observations left to take, in order, with the seconds left.
    now : `datetime`
        The present moment.
    """
    visits = [Visit(item.target_id, left_s) for item, left_s in unfinished]
    near = set(targets_near_sun(context.astrometrics, site, visits, now))
    for item, _left_s in unfinished:
        if item.target_id in near and item.expected is not None:
            item.expected.problem_kind = "near_sun"


def _never_starts(
    rows: list[SkySample], floor_deg: float, now: datetime, schedule: ObservationSchedule
) -> tuple[str | None, datetime | None]:
    """Say why a target cannot be started on tonight.

    Returns
    -------
    kind : `str` or `None`
        ``"sets"`` when it is up for a while but too early to start,
        ``"not_up"`` when it is not up, ``"after_dawn"`` when the dark is
        over; `None` when its position is not known.
    at : `datetime` or `None`
        When it goes too low, when it is first not up, or when the dark ended.
    """
    if not rows:
        return None, None
    if schedule.dark_end_at is not None and now >= schedule.dark_end_at:
        return "after_dawn", schedule.dark_end_at
    since = max(now, schedule.dark_start_at or now)
    until = schedule.dark_end_at or since + timedelta(days=1)
    up = [row.at for row in rows if now <= row.at <= until and row.target_deg >= floor_deg]
    if not up:
        return "not_up", since
    return "sets", next((row.at for row in rows if row.at > up[-1]), up[-1])


def _events(
    observations: list[Observation],
    unfinished: list[tuple[Observation, float]],
    progress: RunProgress,
    times: dict[str, RunTime],
    schedule: ObservationSchedule,
    now: datetime,
    own_darks: Sequence[tuple[ExposureRequest, int]] = (),
) -> list[ScheduleEvent]:
    """Lay the night out as events in order of time.

    Returns
    -------
    events : `list` [`ScheduleEvent`]
        The events.
    """
    waiting = {item.id for item, _left_s in unfinished}
    past = []
    for item in observations:
        if item.id in waiting:
            continue
        captured = item.captured
        if captured is None:
            past.append(PastRun(item.id))
            continue
        # One setup for the observations of a target in a row.
        before = _before(observations, item)
        taken = {} if before is not None and before.target_id == item.target_id else progress.taken_by_target
        past.append(
            PastRun(
                item.id,
                captured.started_at,
                captured.ended_at,
                captured.exposure_s or 0.0,
                taken.get(item.target_id),
            )
        )
    total_s, darks_left_s, darks_left = _darks_s(observations, own_darks)
    has_darks = bool(own_darks) or any(
        row.frame_type != FrameType.LIGHT for item in observations for row in item.plan.exposures
    )
    # In the order they are taken, which need not be that of the schedule.
    order = sorted(
        (item for item, _left_s in unfinished),
        key=lambda item: (0, times[item.id].start) if item.id in times else (1,),
    )
    events = night_events(
        [item.id for item in order],
        times,
        past=past,
        left_s={item.id: left_s for item, left_s in unfinished},
        running_id=next(
            (item.id for item, _left_s in unfinished if item.target_id == progress.target_id), None
        ),
        step=progress.step,
        darks_s=(darks_left_s or total_s) if has_darks else None,
        darks_left=darks_left > 0,
        is_running=progress.is_running,
        now=now,
        dark_starts=schedule.dark_start_at,
        dark_ends=schedule.dark_end_at,
    )
    return [
        ScheduleEvent(
            kind=event.kind,
            state=event.state,
            start_at=event.start,
            end_at=event.end,
            duration_s=event.duration_s,
            observation_id=event.observation_id,
            step=event.step,
        )
        for event in events
    ]
