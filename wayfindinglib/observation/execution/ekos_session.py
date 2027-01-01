"""Purpose: Hand a night to Ekos, watch it, and pause, skip or stop it.

Description: Ekos, on the telescope's computer, takes the night by itself, so
the night goes on when the connection drops. This app sends the plan and
reads how it goes. Nothing about the night is kept here that Ekos does not
also know, so a restart of the app loses nothing.

`run_night`, `pause_night`, `stop_night` and `skip_target` are the work
behind `observatory.start`, `pause`, `stop` and `skip`. A night runs only
with KStars open on the telescope computer, which `_reach` finds out; without
it a start is refused. The built-in test telescope has no Ekos.

The app may send nothing in monitor mode, and a plan must be for tonight.
Refusals are typed errors. Reading the
state never fails: a computer that cannot be reached is a state.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import sqlite3
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import PurePosixPath
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib import FilterType
from astrometricslib.exceptions import (
    AstrometricsError,
    ConfigurationError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
)
from astrometricslib.jobs import registered_job
from astrometricslib.parameters import (
    resolve_parameter,
)
from wayfindinglib.data_access import plan_store
from wayfindinglib.data_access.site_profile_reader import require_observer_location
from wayfindinglib.drivers.ekos import change_files, dark_files, dawn_files, plan_files
from wayfindinglib.drivers.ekos.dbus_client import USUAL_CLOSING, Call, DBusTransport, Reply
from wayfindinglib.models.planning.observation import ExposureRequest, Observation
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.observation.execution import (
    ekos_dither,
    ekos_shutter,
    guider_equipment,
    mount_syncs,
    night_change,
    night_closing,
    night_darks,
    play_takeup,
    schedule_run,
    standing_options,
)
from wayfindinglib.observation.execution.night_counts import (
    forget_counts,
    keep_counts,
    mark_left_out,
)
from wayfindinglib.observation.execution.night_darks import (
    darks_are_running,
    darks_of,
)
from wayfindinglib.observation.execution.night_reading import (
    ALIGN,
    CAPTURE,
    CAPTURE_DITHERING,
    CAPTURE_PAUSE_PLANNED,
    CAPTURE_PAUSED,
    EKOS,
    FOCUS,
    FOCUS_BUSY,
    FOCUS_TRAIN,
    GUIDE,
    JOB_ENDED,
    JOB_FAILED,
    KSTARS,
    MOUNT,
    MOUNT_MOVING,
    SCHEDULER,
    SCHEDULER_PAUSED,
    NightReading,
    ask,
    close_watch,
    current_index,
    focused_tonight,
    is_open,
    look,
    open_guider,
    read_property,
    sequence_of,
    transport_for,
)
from wayfindinglib.observation.execution.night_state import (
    mark_focus_pause,
    read_state,
)
from wayfindinglib.observation.planning.target_rise import first_time_within, lowest_altitude_deg
from wayfindinglib.observatory.control import hardware_operations, observing_run, remote_sync
from wayfindinglib.observatory.performance.nights import performance_records
from wayfindinglib.shared.calibration_matching import merge_calibration
from wayfindinglib.shared.frame_sharing import TargetFrameReader
from wayfindinglib.shared.observation_reading import camera_history, current_night
from wayfindinglib.shared.sun_check import Visit, body_direction, targets_near_sun

if TYPE_CHECKING:
    from wayfindinglib.models.planning.observation_schedule import ObservationSchedule
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "pause_night",
    "read_state",
    "run_night",
    "skip_target",
    "start",
    "start_night",
    "stop_night",
    "take_darks",
]

logger = logging.getLogger(__name__)

ACCEPTED = ""
"""The reason of a run result whose night was handed to the telescope."""

_UNKNOWN = (
    "The telescope computer does not answer, so the app cannot tell whether a night is running. "
    "Nothing was sent."
)
"""What you read when a command cannot be given safely."""

_PAUSE_RETRY_SECONDS = 10.0
"""How long a pause waits for the next picture, long enough for a download, a
dither and its settling."""

_STOPPED_START = "Stopped before the night was sent."

_STOP_WAIT_S = 30
"""How long a Stop waits for the scheduler lock before it goes on anyway."""

_DITHER_PAUSE_SECONDS = 90.0
"""The longest a pause waits for a dither and its settling to end."""

_CONNECTED = 2
"""Ekos's number for devices that are connected, and for an Ekos that runs."""

_PENDING = 1
"""Ekos's number for an Ekos that is starting."""

_ERROR = 3
"""Ekos's number for an Ekos that did not get all of its devices."""

_PARKED = 1
"""Ekos's number for a parked mount."""

_CONNECT_TRIES = 120
"""Looks, half a second apart, for the devices to connect."""

_OPEN_TRIES = 40
"""Looks, half a second apart, for Ekos after its window was opened. KStars
3.8.6 on a laptop had it within the first look; the Pi gets 20 seconds."""

_NOT_OPENED = "Open the observing window in the telescope's software, then press Start again."

_PARK_TRIES = 360
"""Looks, half a second apart, for the mount to park: three minutes."""

_PLANS_FOLDER = ".astrometrics-plans"
"""The folder for plan files, under the pictures folder."""

_WAIT_TRIES = 20
"""How often to look for the answer to a start or a stop."""

_WAIT_SECONDS = 0.5
"""Time between two looks."""

_STARTUP_WAIT_S = 240
"""Longest wait for Ekos to take up the first target. Its startup tries a step
that fails three times, a minute each."""

_STARTUP_LOOKS = 480
"""Most looks of that wait, which ends it also where the clock stands still."""

"""Time between the altitudes looked at for when a target comes within the
limits."""


def _send(transport: DBusTransport, calls: Sequence[Call]) -> list[Reply]:
    """Make calls that must all work.

    Returns
    -------
    replies : `list` [`Reply`]
        The replies.

    Raises
    ------
    HardwareError
        If the telescope's program refused one.
    """
    replies = transport.run(calls)
    for call, reply in zip(calls, replies, strict=True):
        if not reply.ok:
            logger.info("The call %s.%s failed: %s", call.interface, call.method, reply.error)
            raise HardwareError("The telescope did not take the command.")
    return replies


def _reach(context: ControlContext) -> tuple[DBusTransport, NightReading] | None:
    """Reach Ekos and read what it does.

    Returns
    -------
    reached : `tuple` or `None`
        The transport and the reading when KStars is open on the telescope
        computer. `None` when it is certainly closed, or there is no way to
        reach it.

    Raises
    ------
    ExternalServiceError
        When it cannot be told whether KStars runs a night. That is never
        read as closed.
    """
    transport = transport_for(context)
    if transport is None:
        return None
    try:
        if not is_open(transport):
            context.night_session.active = False
            return None
        night = look(transport)
    except (AstrometricsError, OSError, ValueError, KeyError, TypeError) as error:
        raise ExternalServiceError(_UNKNOWN, report="status") from error
    context.night_session.active = night.is_active
    return transport, night


def _plan_key(plan_id: str) -> str:
    """Give the part of a send id that names the plan.

    Returns
    -------
    key : `str`
        Ten hexadecimal digits.
    """
    return hashlib.sha256(plan_id.encode()).hexdigest()[:10]


def _filter_name(filter_type: FilterType) -> str | None:
    """Give the name to turn the filter wheel to, or `None` for no filter.

    Returns
    -------
    name : `str` or `None`
        The filter's name, which the wheel matches to a slot.
    """
    return None if filter_type.name == "NONE" else filter_type.value


def _refocus_limits(context: ControlContext) -> dict[str, float]:
    """Read the temperature change after which to focus again, by filter.

    Returns
    -------
    limits : `dict` [`str`, `float`]
        From `get_limits`; empty when they cannot be worked out.
    """
    try:
        limits = performance_records.get_limits(context)
    except (AstrometricsError, OSError, ValueError, sqlite3.Error) as error:
        logger.info("The refocus amounts could not be worked out: %s", error)
        limits = None
    return {} if limits is None else limits.refocus_interval_c


def _refocus_degc(limits: dict[str, float], filters: set[FilterType]) -> float:
    """Give the strictest refocus limit of a target's filters.

    Returns
    -------
    change_c : `float`
        In degrees C. A filter with no limit of its own takes the strictest
        of the pictures' limits, or the value for spectra when there is none.
    """
    spectrum_degc = float(resolve_parameter(performance_records.SPECTRUM_REFOCUS_DEGC).value)
    images = [value for name, value in limits.items() if name != FilterType.SPEC.value]
    images_degc = min(images, default=spectrum_degc)
    return min(
        spectrum_degc if one == FilterType.SPEC else limits.get(one.value, images_degc) for one in filters
    )


def _targets(
    context: ControlContext, state: Any
) -> tuple[list[plan_files.PlanTarget], list[str], dict[str, str], list[ExposureRequest]]:
    """Turn what is missing of a plan into the targets to send.

    Observations of one target that follow each other become one job; with
    another target between them they are jobs of their own. A job starts at
    the earliest time one of its observations asks for. A target with no
    position, or
    that does not come within the altitude limits in the next day, is left
    out.

    Returns
    -------
    targets : `list` [`PlanTarget`]
        The targets, in the plan's order.
    observation_ids : `list` [`str`]
        The observations they hold.
    left_out : `dict` [`str`, `str`]
        By target id, why it was not sent, as the end of a sentence.
    darks : `list` [`ExposureRequest`]
        The dark, flat and bias rows still to take: those of the observations
        and the night's own, equal ones once.
    """
    # Each block: target id, its rows, the earliest start asked for and the
    # observations in it.
    blocks: list[tuple[str, list[plan_files.PlanExposure], list[datetime | None], list[tuple], list]] = []
    records = context.butler.read_plan().observations
    observation_ids: list[str] = []
    # By target id, the filters of its pictures.
    kinds: dict[str, set[FilterType]] = {}
    # By target id, the largest dither its observations ask for.
    sizes: dict[str, float] = {}
    unusable: dict[str, str] = {}
    wheel: list[str] | None = None
    now = datetime.now(UTC)
    darks: list[ExposureRequest] = []
    library = TargetFrameReader(context.astrometrics)
    night = current_night(now)
    for entry in state.queue:
        for request in entry.exposure_requests:
            if request.frame_type == "LIGHT":
                continue
            record = records.get(entry.id)
            count = request.count
            # A plan of a night already has the library's frames taken off.
            if record is None or record.night is None:
                configuration_id = None if record is None else record.configuration_id
                count = min(count, count - library.calibration_taken(night, request, configuration_id))
            if count > 0:
                darks.append(request.model_copy(update={"count": count}))
        lights = [request for request in entry.exposure_requests if request.frame_type == "LIGHT"]
        if not lights:
            continue
        observation_ids.append(entry.id)
        start = entry.computed_start_time
        if not blocks or blocks[-1][0] != entry.target_id:
            blocks.append((entry.target_id, [], [], [], []))
        record = records.get(entry.id)
        asked = {
            place: request.count
            for place, request in zip(entry.plan_rows, entry.exposure_requests, strict=False)
            if request.frame_type == "LIGHT"
        }
        every = enumerate(record.plan.exposures) if record is not None else []
        rows_held = tuple(
            (place, row.count, asked.get(place, 0)) for place, row in every if row.frame_type == "LIGHT"
        )
        blocks[-1][3].append((entry.id, rows_held))
        blocks[-1][2].append(start if start is not None and start > now else None)
        floor_at = entry.not_before
        blocks[-1][4].append(floor_at if floor_at is not None and floor_at > now else None)
        slots = {}
        dither = entry.dither_config
        every = -1
        if dither is not None and dither.enabled:
            every = dither.every_n_frames
            sizes[entry.target_id] = max(dither.pixels, sizes.get(entry.target_id, 0.0))
        kinds.setdefault(entry.target_id, set()).update(request.filter for request in lights)
        for request in lights:
            if _filter_name(request.filter) is None:
                slots[request.filter] = None
                continue
            names = hardware_operations.read_filter_names(context) if wheel is None else wheel
            wheel = names
            slot = hardware_operations.wheel_slot(context, request.filter, names or [])
            if slot is None:
                why = "which the filter wheel does not have" if names else "and the wheel cannot be read"
                unusable[entry.target_id] = f"needs the {request.filter.name} filter, {why}"
            slots[request.filter] = slot
        blocks[-1][1].extend(
            plan_files.PlanExposure(
                filter_name=slots[request.filter],
                exposure_s=request.exposure_s,
                count=request.count,
                delay_s=request.delay_s,
                binning=request.binning or 1,
                gain=request.gain,
                offset=request.offset,
                dither_every=every,
            )
            for request in lights
        )
    refocus = _refocus_limits(context)
    telescope = context.active_telescope()
    targets: list[plan_files.PlanTarget] = []
    left_out: dict[str, str] = {}
    for target_id, exposures, asked, holds, floors in blocks:
        # A wrong filter would spoil every picture, so the target is not sent.
        if target_id in unusable:
            left_out[target_id] = unusable[target_id]
            continue
        try:
            position = _position(context, target_id)
        except AstrometricsError as error:
            logger.info("%s has no position to send: %s", target_id, error.message)
            left_out[target_id] = "has no position"
            continue
        floor = lowest_altitude_deg(
            (
                record.plan.minimum_altitude_deg
                for key in observation_ids
                if (record := records.get(key)) is not None and record.target_id == target_id
            ),
            telescope,
        )
        ceiling = 90.0
        if telescope is not None and telescope.altitude_limits_enabled:
            ceiling = telescope.max_altitude_deg
        rises_at, reachable = _window(context, position, floor, ceiling)
        if not reachable:
            left_out[target_id] = "stays outside the altitude limits"
            continue
        # One that may start now must not wait for one that may not.
        start = None if None in asked else min(asked)
        # Ekos has no upper limit, so wait for a target that is above it now.
        if rises_at is not None and ceiling < 90.0:
            start = max(rises_at, start) if start else rises_at
        targets.append(
            plan_files.PlanTarget(
                target_id=target_id,
                name=target_id,
                ra_hours=position.ra_deg / 15.0,
                dec_deg=position.dec_deg,
                exposures=exposures,
                observations=tuple(holds),
                minimum_altitude_deg=floor,
                start_at=start,
                not_before=None if None in floors else min(floors),
                dither_pixels=sizes.get(target_id),
                # With both kinds, the stricter amount serves both.
                refocus_degc=_refocus_degc(refocus, kinds[target_id]),
            )
        )
    return targets, observation_ids, left_out, merge_calibration([*darks, *state.darks])


def _position(context: ControlContext, target_id: str) -> Any:
    """Give where to send the telescope for a target.

    Returns
    -------
    position : `SkyPosition`
        The Sun, the Moon or a planet as it stands now, else the target's
        stored position.
    """
    site = context.observer_location()
    found = None if site is None else body_direction(site, target_id, datetime.now(UTC))
    if found is None:
        return hardware_operations.resolve_destination(context, target_id)
    return SimpleNamespace(ra_deg=found[0], dec_deg=found[1])


def _mount_at(context: ControlContext) -> tuple[float, float] | None:
    """Give where the mount points, for the way to the first target.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        ICRS degrees; `None` when the mount does not say.
    """
    try:
        status = hardware_operations.mount_status(context)
    except (AstrometricsError, OSError, RuntimeError, AttributeError) as error:
        logger.debug("The mount's position could not be read: %s", error)
        return None
    if status.ra_deg is None or status.dec_deg is None:
        return None
    return status.ra_deg, status.dec_deg


def _window(
    context: ControlContext, position: Any, floor_deg: float, ceiling_deg: float
) -> tuple[datetime | None, bool]:
    """Say when a position is next within the altitude limits.

    Returns
    -------
    from_time : `datetime` or `None`
        When it comes within them; `None` if it is within them now.
    reachable : `bool`
        `False` when it does not come within them in the next day.
    """
    site = context.observer_location()
    if site is None:
        return None, True
    now = datetime.now(UTC)
    moment = first_time_within(position.ra_deg, position.dec_deg, site, floor_deg, now, ceiling_deg)
    if moment is None:
        return None, False
    return (None, True) if moment == now else (moment, True)


def _wait_for(transport: DBusTransport, *, active: bool) -> bool:
    """Look until the scheduler has started, or has ended.

    Returns
    -------
    happened : `bool`
        Whether it did in time.
    """
    for _ in range(_WAIT_TRIES):
        if look(transport).is_active == active:
            return True
        time.sleep(_WAIT_SECONDS)
    return False


def _night_begins(context: ControlContext, transport: DBusTransport, stops: int) -> bool:
    """Wait until Ekos takes up the first target, or gives the night up.

    Returns
    -------
    begins : `bool`
        `False` when the scheduler stopped with every target given up.
    """
    ends = context.night_session.ends
    deadline = time.monotonic() + _STARTUP_WAIT_S
    # Bounded in looks too, for a clock that stands still, as a played night's.
    for _ in range(_STARTUP_LOOKS):
        # After a Stop or Next target the night is no longer this start's.
        if context.night_session.ends != ends or time.monotonic() >= deadline:
            break
        night = look(transport)
        # Ekos names the first job already during its startup, at no stage.
        if night.current is not None and night.current.get("stage", 0):
            break
        if not night.is_active and not night_change.is_swapping(context, transport, night):
            return not night.jobs or any(job.get("state") not in JOB_FAILED for job in night.jobs)
        _go_no_further(context, stops)
        time.sleep(_WAIT_SECONDS)
    return True


def _scheduler_line(transport: DBusTransport) -> str:
    """Give the newest line of Ekos's scheduler that says a step failed.

    Returns
    -------
    text : `str`
        A sentence, or an empty string.
    """
    try:
        lines = transport.run([read_property(SCHEDULER, "logText")])[0].value
    except AstrometricsError, OSError:
        return ""
    if not isinstance(lines, list):
        return ""
    failed = next((str(line) for line in lines if "failed" in str(line).lower()), "")
    # Each line starts with its time and a space.
    return f" It says: {failed.partition(' ')[2].strip()}" if failed else ""


def _load_and_start(
    transport: DBusTransport, schedule: str, jobs: int, *, may_go: Callable[[], None] = lambda: None
) -> None:
    """Give Ekos a schedule file and start it.

    Raises
    ------
    HardwareError
        If Ekos did not take every job, or did not start.
    """
    replies = _send(
        transport,
        [ask(SCHEDULER, "removeAllJobs"), ask(SCHEDULER, "loadScheduler", "s", schedule)],
    )
    if replies[1].value is not True or len(look(transport).jobs) != jobs:
        raise HardwareError("The telescope could not read the night's plan.")
    may_go()
    _send(transport, [ask(SCHEDULER, "start")])
    if not _wait_for(transport, active=True):
        raise HardwareError("The telescope took the plan but did not start it.")


def _stop_guider(context: ControlContext, transport: DBusTransport) -> None:
    """Stop any guiding or calibration before the telescope moves.

    A calibration that is under way would go on at the old position after the
    slew, lose its star and hold up the night. PHD2 is asked directly, since
    Ekos's abort may not reach work that another program gave it.

    Raises
    ------
    ConflictError
        If the guider is busy and the app may not command it.
    HardwareError
        If it did not stop.
    """
    allowed = context.delegation_policy().is_authoritative(ObservatoryCapability.AUTOGUIDING)
    if allowed:
        # Ekos has no guide tool until it first starts, so a failure is fine.
        transport.run([ask(GUIDE, "abort")])
    session = open_guider(context)
    if session is None:
        return
    idle = ("Stopped", "Selected")
    try:
        with session:
            if session.get_app_state() in idle:
                return
            if not allowed:
                raise ConflictError("The guider is busy. Stop it, then press Start again.")
            session.stop_capture(10.0)
            for _ in range(_WAIT_TRIES):
                if session.get_app_state() in idle:
                    return
                time.sleep(_WAIT_SECONDS)
    except (ExternalServiceError, OSError) as error:
        logger.info("The guider could not be stopped: %s", error)
    raise HardwareError("The guider did not stop. Stop it in its own window, then press Start again.")


class _StoppedError(Exception):
    """A Stop or Park came while a Start was under way."""


def _go_no_further(context: ControlContext, stops: int) -> None:
    """End a Start that a Stop or Park has overtaken.

    Parameters
    ----------
    context : `ControlContext`
        Counts the stops.
    stops : `int`
        The count at the press.

    Raises
    ------
    _StoppedError
        If a stop was counted since.
    """
    if context.night_session.stops != stops:
        raise _StoppedError


def _take_back(context: ControlContext, transport: DBusTransport) -> None:
    """Do the Stop again, now that all that was sent is there to be ended.

    The Stop that came meanwhile may have found nothing to end yet. Devices
    that the Start connected stay connected, and Ekos stays open.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and what the Stop asked for.
    transport : `DBusTransport`
        Reaches the telescope computer.
    """
    try:
        stop_night(context, park=context.night_session.stop_parks)
    finally:
        # Also after a stop that failed: no darks may wait for this night.
        with contextlib.suppress(AstrometricsError, OSError):
            folder = night_darks.darks_folder(context)
            if night_darks.is_waiting(transport, folder):
                transport.write_files({f"{folder}/{dark_files.WAITING_NAME}": night_darks.RELEASED_MARK})


def _fetch_darks(context: ControlContext) -> None:
    """Copy the calibration frames on the telescope computer before a count.

    A frame counts once it is in the library. The app may not have followed
    the night that took them, and would then ask for the same ones again.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the plan, the telescope computer and the library.
    """
    night = current_night(datetime.now(UTC))
    records = context.butler.read_plan()
    schedule = records.schedule_for_night(night)
    rows = [] if schedule is None else list(schedule.calibration)
    rows += [
        row
        for observation in records.observations.values()
        if observation.night == night and observation.state == "planned"
        for row in observation.plan.exposures
    ]
    for kind in sorted({str(row.frame_type.value).lower() for row in rows if row.frame_type != "LIGHT"}):
        try:
            remote_sync.download_frames(context, kind=kind)
        except (AstrometricsError, OSError) as error:
            logger.warning("The %s frames on the telescope could not be copied first: %s", kind, error)


def _closing_files(
    context: ControlContext,
    transport: DBusTransport,
    darks: Sequence[ExposureRequest],
    send_id: str,
    pictures: str,
    frame_size_px: tuple[int, int],
) -> tuple[dict[str, str], str | None, bool | None, dict[str, Any] | None]:
    """Work out what a send's night closes with: its darks, or your tasks.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The files of the darks, by path.
    after_night : `str` or `None`
        The queue the schedule names.
    enabled : `bool` or `None`
        Whether your own queue is to run; `None` to leave the schedule's.
    yours : `dict` or `None`
        Your shutdown setting, kept while the darks queue stands in.
    """
    folder = night_darks.darks_folder(context)
    keep = f"{folder}/{dark_files.OWN_QUEUE_NAME}"
    if darks:
        yours = _your_shutdown(transport, folder)
        files = dark_files.write_darks(
            night_darks.calibration_rows(context, darks),
            folder=folder,
            send_id=send_id,
            pictures_path=pictures,
            frame_size_px=frame_size_px,
            own_tasks=night_darks.own_tasks(transport, yours["queue"], yours["enabled"]),
        )
        files[keep] = json.dumps({**yours, "replaced": True})
        return files, f"{folder}/{dark_files.QUEUE_NAME}", None, yours
    # Ekos may still name the darks queue from an earlier night, whose darks
    # must then not hold up this one.
    marker = f"{folder}/{dark_files.WAITING_NAME}"
    files = {marker: "released"} if night_darks.was_waiting(transport, folder) else {}
    yours = night_closing.kept_shutdown(transport, folder)
    if yours is None:
        files.update(_lost_queue(transport, folder))
        return files, None, None, None
    # Loading this schedule puts your own setting back.
    return files, yours["queue"], yours["enabled"], yours


def _lost_queue(transport: DBusTransport, folder: str) -> dict[str, str]:
    """Write a closing that Ekos names and whose file is gone.

    A night with darks leaves Ekos naming the app's queue until your own
    setting is given back. With the queue and that note both gone, Ekos would
    close a night with nothing, and the mount would go on tracking.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The usual closing of this KStars at the path Ekos names, or nothing.
    """
    path = _your_shutdown(transport, folder)["queue"]
    if path != f"{folder}/{dark_files.QUEUE_NAME}":
        return {}
    try:
        transport.read_file(path)
    except HardwareError:
        usual = transport.read_task_files().get(USUAL_CLOSING)
        return {path: usual} if usual else {}
    return {}


def _kstars_offset(transport: DBusTransport) -> timedelta | None:
    """Give how far KStars's own clock is ahead of UTC, daylight saving too.

    It comes from the site set in KStars, which need not be the time zone of
    the telescope computer. The times of a schedule are written in it
    (`drivers.ekos.plan_files`).

    Returns
    -------
    offset : `~datetime.timedelta` or `None`
        `None` when KStars does not say.
    """
    reply = transport.run([Call(KSTARS, "/KStars", KSTARS, "location")])[0]
    try:
        return timedelta(hours=float(json.loads(reply.value)["tz"]))
    except TypeError, ValueError, KeyError:
        logger.warning("KStars did not say its time zone, so a set start may be read wrongly.")
        return None


def start(
    context: ControlContext,
    transport: DBusTransport,
    plan_id: str,
    targets: Sequence[plan_files.PlanTarget],
    darks: Sequence[ExposureRequest] = (),
    stops: int | None = None,
    dawn_in_s: float | None = None,
) -> None:
    """Send a plan to the telescope and start it, or resume it.

    A Stop or Park counted since `stops` ends it before its next step.

    A second start of the plan that is running does nothing. A paused one
    goes on.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the configuration and the camera.
    transport : `DBusTransport`
        Reaches the telescope computer.
    plan_id : `str`
        The schedule or observation the targets come from.
    targets : `~collections.abc.Sequence` [`PlanTarget`]
        What to take.
    darks : `~collections.abc.Sequence` [`ExposureRequest`], optional
        The darks, flats and biases to take after the last target.
    stops : `int`, optional
        The count of stops when Start was pressed; the present one if not
        given.
    dawn_in_s : `float`, optional
        The seconds until full darkness ends, when the night then stops and
        parks (`drivers.ekos.dawn_files`). `None` for a night that does not.

    Raises
    ------
    ConflictError
        If the window for running a night was never opened.
    InvalidArgumentError
        With no camera.
    HardwareError
        If Ekos gives the night up twice before its first target.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode, `ConflictError` also if
    another night runs, a pause has not taken effect yet or the guider is busy
    and not the app's to stop, and `HardwareError` if the guider does not stop
    or the telescope does not take the plan.
    """
    stops = context.night_session.stops if stops is None else stops
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    if context.night_session.focus_lock.locked():
        raise ConflictError("The telescope is focusing. Press Start again once it has finished.")
    night = look(transport)
    if night.is_active:
        _resume(transport, night, plan_id)
        return
    if not night.ready:
        raise ConflictError(_NOT_OPENED)
    camera = context.active_camera()
    if camera is None:
        raise InvalidArgumentError("Choose a camera before starting the night.")
    _stop_guider(context, transport)
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    send_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}_{_plan_key(plan_id)}"
    frame_size_px = (camera.sensor_width_px, camera.sensor_height_px)
    folder = night_darks.darks_folder(context)
    keep = f"{folder}/{dark_files.OWN_QUEUE_NAME}"
    dark, after_night, enabled, yours = _closing_files(
        context, transport, darks, send_id, pictures, frame_size_px
    )
    files = plan_files.write_plan(
        targets,
        utc_offset=_kstars_offset(transport),
        after_night=after_night,
        shutdown_enabled=enabled if enabled is not None else True,
        plans_path=f"{pictures}/{_PLANS_FOLDER}",
        send_id=send_id,
        # "Default" makes Ekos keep the equipment profile it has: it cannot
        # say which one is connected, and another name would switch to it.
        profile="Default",
        pictures_path=pictures,
        frame_size_px=frame_size_px,
        end_script=f"{folder}/{change_files.BETWEEN_SCRIPT}",
    )
    context.night_session.change_id, context.night_session.change_failed = "", False
    context.night_session.paused_by_you = False
    context.park_watch.forget()
    context.night_session.replaced_jobs.clear()
    context.night_session.sent_plan = _plan_mark(context, plan_id)
    _forget_calibration(context)
    context.night_session.shutdown_checked = not darks
    context.night_session.closing_failure = None
    context.night_session.unattended_since = None
    _go_no_further(context, stops)
    transport.write_files(dark)
    # Which observations each job holds, for the counts and the cards.
    sequences = (PurePosixPath(path).name for path in files if path.endswith(".esq"))
    sent = {
        name: [list(item) for item in target.observations]
        for name, target in zip(sequences, targets, strict=True)
    }
    _go_no_further(context, stops)
    transport.write_files(files)
    send_folder = f"{pictures}/{_PLANS_FOLDER}/{send_id}"
    # What each job runs when its pictures end, and which send runs now.
    transport.write_files(change_files.write_between_script(folder))
    transport.write_files({f"{folder}/{dawn_files.SEND_NAME}": send_id})
    transport.write_files({f"{send_folder}/{plan_files.SENT_NAME}": json.dumps(sent)})
    context.night_session.sent[send_id] = sent
    _note_sent(context, send_id, [item[0] for holds in sent.values() for item in holds])
    context.night_session.dither_sending = True
    try:
        # One size serves the night: the largest that a target asks for.
        size = max((target.dither_pixels or 0.0 for target in targets), default=0.0)
        # Ekos counts every job down from one number, so the shortest interval
        # serves: no target then waits longer than its own for a dither.
        every = min(
            (row.dither_every for target in targets for row in target.exposures if row.dither_every > 0),
            default=None,
        )
        schedule = list(files)[-1]
        has_copies = plan_files.job_count(files[schedule]) > len(targets)
        _go_no_further(context, stops)
        applied = ekos_dither.apply(
            context,
            transport,
            ekos_dither.guide_pixels(context, size) if size else None,
            ekos_dither.settle_seconds(context, transport, size) if size else None,
            every_n_frames=every,
            # Without it a change of the plan would take pictures again.
            count_saved=True,
        )
        if has_copies and not applied:
            # A copy would then take its target's pictures all over again.
            files[schedule] = plan_files.without_copies(files[schedule])
            transport.write_files({schedule: files[schedule]})
        if applied:
            # Only then can the night be changed later: a finished job of a
            # changed list is not taken again.
            records = context.butler.read_plan().observations
            notes = {
                name: night_change.signature_of(target, records)
                for name, target in zip(sent, targets, strict=True)
            }
            transport.write_files({f"{send_folder}/{night_change.SIGNATURES_NAME}": json.dumps(notes)})
        if darks:
            ekos_shutter.say_covered(context, transport)
        _go_no_further(context, stops)
        # Before the night starts: without it, nothing starts.
        _end_at_dawn(context, transport, send_id, dawn_in_s)
        # Ends itself at Stop, at dawn and with the night, as the send says.
        play_takeup.watch_night(context, transport, send_id)
        _go_no_further(context, stops)
        # A night of the Sun or the Moon alone keeps their pace.
        if any(target.target_id.casefold() not in ("sun", "moon") for target in targets):
            hardware_operations.follow_the_stars(context)
        send = partial(
            _load_and_start,
            transport,
            schedule,
            plan_files.job_count(files[schedule]),
            may_go=partial(_go_no_further, context, stops),
        )
        with night_change.holding_scheduler(context, transport):
            send()
        context.night_session.active = True
        if enabled is not None:
            # Only now is your own setting in Ekos again.
            transport.write_files({keep: json.dumps({**yours, "replaced": False})})
        first = targets[0].start_at if targets else None
        is_at_once = first is None or first <= datetime.now(UTC)
        if is_at_once and not _night_begins(context, transport, stops):
            # The telescope's startup can fail once, as after a park that did
            # not work, so the night is sent a second time.
            logger.warning("Ekos gave the night up before its first target, so it is sent once more.")
            with night_change.holding_scheduler(context, transport):
                send()
            if not _night_begins(context, transport, stops):
                context.night_session.active = False
                said = _scheduler_line(transport)
                raise HardwareError(f"The telescope took the plan but did not start it.{said}")
    finally:
        context.night_session.dither_sending = False


def _end_at_dawn(
    context: ControlContext, transport: DBusTransport, send_id: str, dawn_in_s: float | None
) -> None:
    """Have the telescope computer end this send's night when the dark ends.

    Notes
    -----
    Raises `HardwareError` if the script cannot be saved or started.
    """
    if dawn_in_s is None:
        return
    files = dawn_files.write_dawn_script(night_darks.darks_folder(context), send_id)
    transport.write_files(files)
    transport.run_detached(list(files)[-1], str(math.ceil(dawn_in_s)))


def _end_no_night_at_dawn(context: ControlContext, transport: DBusTransport) -> None:
    """Call off the end at dawn of a stopped night, and only log a failure."""
    token = f"{night_darks.darks_folder(context)}/{dawn_files.SEND_NAME}"
    try:
        transport.write_files({token: night_darks.RELEASED_MARK})
    except (AstrometricsError, OSError) as error:
        logger.debug("The end at dawn could not be called off: %s", error)


def _note_sent(context: ControlContext, send_id: str, observation_ids: list[str]) -> None:
    """Note with each observation the send that now holds it."""
    plan_store.mark_sent(context.butler, send_id, observation_ids)


def _is_plan(night: NightReading, plan_id: str) -> bool:
    """Say whether the running jobs were sent for a plan.

    Returns
    -------
    is_plan : `bool`
        Whether their send id names it.
    """
    suffix = f"_{_plan_key(plan_id)}"
    return any(plan_files.send_of(sequence_of(job)).endswith(suffix) for job in night.jobs)


def _resume(transport: DBusTransport, night: NightReading, plan_id: str) -> None:
    """Go on with the running night when it is this plan's.

    A pause that is only planned is taken back, as is one that took place.

    Raises
    ------
    ConflictError
        If it is another night.
    """
    if not _is_plan(night, plan_id):
        raise ConflictError("The telescope is already running a night. Stop it first.")
    if night.capture_status in (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED):
        # For a planned pause Ekos goes back to capturing and drops it.
        _send(transport, [ask(CAPTURE, "toggleSequence")])
        mark_focus_pause(transport, night, paused=False)
    elif night.status == SCHEDULER_PAUSED:
        _send(transport, [ask(SCHEDULER, "start")])


def _temperature(context: ControlContext, state: Any) -> float | None:
    """Give the sensor temperature that the plan's pictures were taken at.

    Returns
    -------
    temperature_c : `float` or `None`
        The median of the targets' latest frames. With no target, that of the
        camera's newest night of light frames, when the night holds darks of
        its own. `None` when neither is known.
    """
    records = context.butler.read_plan().observations
    reader = TargetFrameReader(context.astrometrics)
    found: list[float] = []
    for record in records.values():
        if record.id in {entry.id for entry in state.queue}:
            frames = sorted(
                (frame for frame in reader.read(record.target_id).frames if frame.capture.started_at),
                key=lambda frame: frame.capture.started_at,
            )[-20:]
            found += [
                frame.capture.sensor_temperature_c
                for frame in frames
                if frame.capture.sensor_temperature_c is not None
            ]
    if found:
        return round(sorted(found)[len(found) // 2], 1)
    camera = context.active_camera() if state.darks else None
    if camera is None:
        return None
    names = (camera.name, *getattr(camera, "aliases", ()))
    temperature_c = camera_history(context.astrometrics, names)[2]
    return None if temperature_c is None else round(temperature_c, 1)


def _open_ekos(transport: DBusTransport, night: NightReading) -> NightReading:
    """Open Ekos, if it was not opened since KStars started.

    KStars 3.8.3 makes Ekos only with its window. The menu entry for it is a
    switch that would close an open window, so it is used only without Ekos.

    Returns
    -------
    night : `NightReading`
        What Ekos says now.

    Raises
    ------
    ConflictError
        If Ekos does not open.
    """
    if night.ready:
        return night
    entry = Call(KSTARS, "/KStars", "org.kde.KMainWindow", "activateAction", "s", ("show_ekos",))
    if transport.run([entry])[0].value is True:
        for _ in range(_OPEN_TRIES):
            night = look(transport)
            if night.ready:
                return night
            time.sleep(_WAIT_SECONDS)
    raise ConflictError(_NOT_OPENED)


def _connect(context: ControlContext, transport: DBusTransport, *, start_again: bool = True) -> None:
    """Start Ekos and its devices, if they are not, and prepare them.

    Once Ekos runs, it ignores ``start``, so it is then asked to connect its
    devices. With `start_again` off, an Ekos that did not get all of its
    devices is asked the same, and is not started a second time.

    Raises
    ------
    HardwareError
        If it does not connect.
    """
    status = read_property(EKOS, "indiStatus")
    if transport.run([status])[0].value != _CONNECTED:
        running = (_PENDING, _CONNECTED) if start_again else (_PENDING, _CONNECTED, _ERROR)
        if transport.run([read_property(EKOS, "ekosStatus")])[0].value in running:
            # KStars sends no answer to this one.
            _send(transport, [Call(KSTARS, *EKOS, "connectDevices", no_reply=True)])
        else:
            _send(transport, [ask(EKOS, "start")])
        for _ in range(_CONNECT_TRIES):
            if transport.run([status])[0].value == _CONNECTED:
                break
            time.sleep(_WAIT_SECONDS)
        else:
            raise HardwareError("The telescope's devices did not connect.")
    _prepare(context, transport)


def _prepare(context: ControlContext, transport: DBusTransport) -> None:
    """Set what this app always wants, in KStars and in the mount's driver."""
    standing_options.turn_on(context, transport)
    mount_syncs.keep_the_newest(context)


def open_and_connect(
    context: ControlContext, transport: DBusTransport, night: NightReading, *, start_again: bool = True
) -> None:
    """Open Ekos and connect its devices. One caller at a time does this.

    Parameters
    ----------
    context : `ControlContext`
        Remembers what this KStars cannot do.
    transport : `DBusTransport`
        Reaches the telescope computer.
    night : `NightReading`
        What Ekos says now.
    start_again : `bool`, optional
        As in `_connect`.

    Notes
    -----
    Raises `ConflictError` if Ekos does not open, and `HardwareError` if the
    devices do not connect.
    """
    with context.night_session.ekos_lock:
        if not night.ready:
            # Another caller may have opened it while this one waited. The
            # menu entry would then close it again.
            night = look(transport)
        _open_ekos(transport, night)
        _connect(context, transport, start_again=start_again)


def _connect_for_night(context: ControlContext, transport: DBusTransport, night: NightReading) -> bool:
    """Open Ekos and connect its devices before the plan is worked out.

    The filter wheel cannot be read while they are disconnected, as after
    KStars was started again.

    Returns
    -------
    go_on : `bool`
        `False` when Stop came meanwhile. The devices stay connected then.

    Notes
    -----
    Raises `ConflictError` if Ekos does not open, and `HardwareError` if the
    devices do not connect.
    """
    if night.ready and transport.run([read_property(EKOS, "indiStatus")])[0].value == _CONNECTED:
        _prepare(context, transport)
        return True
    memory = context.night_session
    ends = memory.ends
    memory.connecting = True
    try:
        open_and_connect(context, transport, night)
        if memory.ends != ends:
            return False
    finally:
        memory.connecting = False
    return True


def _connect_guider_for_night(context: ControlContext) -> None:
    """Have PHD2 connect its camera and mount before anything is sent.

    The state reads as connecting meanwhile, so that the connect after a
    switch-on stays out of the way.

    Notes
    -----
    Raises `HardwareError` when PHD2 does not connect them.
    """
    context.night_session.connecting = True
    try:
        guider_equipment.connect_for_night(context)
    finally:
        context.night_session.connecting = False


def _park_for_darks(context: ControlContext, transport: DBusTransport) -> None:
    """Park the mount if it is not, and wait until it is.

    Raises
    ------
    HardwareError
        If it does not park, or says parked and stands elsewhere. Nothing
        unparks it to park it again: that moves it, which is yours to do.
    """
    status = read_property(MOUNT, "parkStatus")
    if transport.run([status])[0].value != _PARKED:
        hardware_operations.park(context)
        for _ in range(_PARK_TRIES):
            if transport.run([status])[0].value == _PARKED:
                break
            time.sleep(_WAIT_SECONDS)
        else:
            raise HardwareError("The mount did not park, so no calibration frames were started.")
    if _stands_elsewhere(context):
        raise HardwareError("The mount did not park, so no calibration frames were started.")


def _stands_elsewhere(context: ControlContext) -> bool:
    """Say whether the mount says parked but is not at its park position.

    Returns
    -------
    stands_elsewhere : `bool`
        `False` also when the mount cannot be read: Ekos's word then counts.
    """
    try:
        return hardware_operations.mount_status(context).tracking_status == "Parked elsewhere"
    except (AstrometricsError, OSError, RuntimeError, AttributeError) as error:
        logger.debug("Where the parked mount stands could not be read: %s", error)
        return False


def _forget_calibration(context: ControlContext) -> None:
    """Forget what was seen of earlier calibration frames."""
    memory = context.night_session
    memory.darks_rejected.clear()
    memory.darks_message = None
    memory.darks_started_at = memory.flats_progress_at = None
    memory.calibration_part, memory.flats_log_mark, memory.flats_saved = "", "", 0


def _hold_here(
    context: ControlContext,
    transport: DBusTransport,
    send_id: str,
    *,
    may_go: Callable[[], None] = lambda: None,
) -> None:
    """Park, and mark the darks as waiting with no closing of Ekos behind them.

    The files of the darks must be there already.
    """
    _park_for_darks(context, transport)
    may_go()
    folder = night_darks.darks_folder(context)
    names = (dark_files.WAITING_NAME, dark_files.HOLDING_NAME, dark_files.HERE_NAME)
    transport.write_files({f"{folder}/{name}": send_id for name in names})
    _forget_calibration(context)
    context.night_session.active = True
    context.night_session.holds_darks = True


def _start_darks_only(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan_id: str,
    darks: Sequence[ExposureRequest],
    temperature_c: float | None,
    stops: int,
) -> None:
    """Hold a night of calibration alone: no slew, the mount parked.

    Raises
    ------
    ConflictError
        If another night runs, or Ekos does not open.
    InvalidArgumentError
        With no camera.
    """
    may_go = partial(_go_no_further, context, stops)
    if night.is_active:
        raise ConflictError("The telescope is already running a night. Stop it first.")
    camera = context.active_camera()
    if camera is None:
        raise InvalidArgumentError("Choose a camera before taking calibration frames.")
    context.night_session.darks_starting = True
    try:
        may_go()
        open_and_connect(context, transport, night)
        may_go()
        send_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}_{_plan_key(plan_id)}"
        files = dark_files.write_darks(
            night_darks.calibration_rows(context, darks),
            folder=night_darks.darks_folder(context),
            send_id=send_id,
            pictures_path=context.config.get_remote_pictures_path().rstrip("/"),
            frame_size_px=(camera.sensor_width_px, camera.sensor_height_px),
            temperature_c=temperature_c,
        )
        transport.write_files(files)
        _hold_here(context, transport, send_id, may_go=may_go)
        may_go()
    finally:
        context.night_session.darks_starting = False


def _your_shutdown(transport: DBusTransport, folder: str) -> dict[str, Any]:
    """Read your shutdown setting, kept while the darks queue stands in.

    Returns
    -------
    setting : `dict`
        ``queue`` and ``enabled`` as you had them, and ``replaced``, whether
        the darks queue was named since.
    """
    try:
        kept = json.loads(transport.read_file(f"{folder}/{dark_files.OWN_QUEUE_NAME}"))
    except AstrometricsError, OSError, ValueError, KeyError:
        kept = None
    if kept and kept.get("replaced"):
        return kept
    values = dict(
        line.split("=", 1) for line in transport.read_settings().split("\n") if line.startswith("Scheduler")
    )
    queue = values.get("SchedulerPreShutdownScript", "").strip()
    if queue.endswith(dark_files.QUEUE_NAME) and kept:
        queue = kept["queue"]
    enabled = values.get("SchedulerShutdownEnabled", "true").strip() != "false"
    return {"queue": queue, "enabled": enabled, "replaced": False}


def _start_darks(
    context: ControlContext, transport: DBusTransport, night: NightReading, held: night_darks.HeldDarks
) -> None:
    """Take the calibration frames that wait, or go on after a pause.

    The flats come first. Their list is written again with the frames still
    missing, so that a filter that is done is not taken again. The darks and
    biases follow once every flat is saved. The capture tool is used on its
    own: the mount stays parked, and nothing is guided or aligned.

    Raises
    ------
    HardwareError
        If the capture tool does not take them.
    InvalidArgumentError
        With flats to take and no camera.
    """
    memory = context.night_session
    flats = night_darks.missing_flats(transport, held)
    if not flats and all(row.frame_type == "FLAT" for row in held.rows):
        return
    part = "flats" if flats else "covered"
    # The list of the flats may still be ending when the covered part starts.
    is_ending = part == "covered" and memory.calibration_part == "flats"
    if night.capture_status != CAPTURE_PAUSED and darks_are_running(transport) and not is_ending:
        return
    memory.darks_judged, memory.darks_message = False, None
    memory.darks_started_at = memory.flats_progress_at = time.monotonic()
    if night.capture_status == CAPTURE_PAUSED:
        _send(transport, [ask(CAPTURE, "toggleSequence")])
        return
    folder = night_darks.darks_folder(context)
    if flats:
        sequence = f"{folder}/{dark_files.FLAT_SEQUENCE_NAME}"
        camera = context.active_camera()
        if camera is None:
            raise InvalidArgumentError("Choose a camera before taking calibration frames.")
        text = dark_files.flat_sequence(
            flats,
            send_id=held.send_id,
            pictures_path=context.config.get_remote_pictures_path().rstrip("/"),
            frame_size_px=(camera.sensor_width_px, camera.sensor_height_px),
        )
        transport.write_files({sequence: text})
        lines = transport.run([read_property(CAPTURE, "logText")])[0].value
        memory.flats_log_mark = str(lines[0]) if isinstance(lines, list) and lines else ""
    else:
        ekos_shutter.say_covered(context, transport)
        sequence = f"{folder}/{dark_files.SEQUENCE_NAME}"
    _send(transport, [ask(CAPTURE, "clearSequenceQueue")])
    loaded = _send(
        transport,
        [ask(CAPTURE, "loadSequenceQueue", "ssbs", sequence, "", "true", night_darks.CALIBRATION)],
    )[0]
    if loaded.value is not True:
        raise HardwareError("The telescope could not read the list of calibration frames.")
    memory.calibration_part = part
    _send(transport, [ask(CAPTURE, "start", "s", "")])


def _release_wait(transport: DBusTransport, night: NightReading) -> None:
    """End a script that holds a first picture until its time.

    A stopped capture does not end its script, and Ekos cannot run the next
    one while it goes. A night whose jobs have no such script reads nothing
    of the file written here.

    Parameters
    ----------
    transport : `DBusTransport`
        Reaches the telescope computer.
    night : `NightReading`
        The night, whose jobs name the send's folder.
    """
    sequence = sequence_of(night.jobs[0]) if night.jobs else ""
    if plan_files.target_id_of(sequence) is None:
        return
    folder = PurePosixPath(unquote(sequence.removeprefix("file://"))).parent
    with contextlib.suppress(AstrometricsError, OSError):
        transport.write_files({str(folder / plan_files.RELEASE_NAME): f"{time.time()}\n"})


def _release_darks(context: ControlContext, transport: DBusTransport) -> None:
    """Stop taking darks and let the night close as usual.

    With no closing of Ekos behind the darks, nothing more is sent: the
    devices stay connected and Ekos stays open.
    """
    transport.run([ask(CAPTURE, "abort", "s", "")])
    folder = night_darks.darks_folder(context)
    night_darks.close_marker(transport, folder, night_darks.SKIPPED_MARK)
    context.night_session.darks_message = None
    context.night_session.active = False
    context.night_session.holds_darks = False


def send_change(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan: ObservationSchedule | Observation,
) -> None:
    """Give the running night the plan as it is now.

    It goes in when the target being taken ends, without cutting a picture
    (`drivers.ekos.change_files`). The running target and targets with
    pictures of this night keep their jobs as they are. Nothing is sent when
    the plan is what the telescope has.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the plan and the policy.
    transport : `DBusTransport`
        Reaches the telescope computer.
    night : `NightReading`
        The running night.
    plan : `ObservationSchedule` or `Observation`
        The plan the night was sent for. Another plan changes nothing.

    Notes
    -----
    Raises what a failed step raises. A night whose list cannot be read is
    marked as not changed.
    """
    folder = night_change.plan_folder(night)
    if not folder or not _is_plan(night, plan.id):
        return
    mark = _plan_mark(context, plan.id)
    if mark == context.night_session.sent_plan:
        return
    ends = context.night_session.ends
    send_id = PurePosixPath(folder).name
    sent = night_change.read_json(transport, f"{folder}/{plan_files.SENT_NAME}")
    notes = night_change.read_json(transport, f"{folder}/{night_change.SIGNATURES_NAME}")
    old = transport.read_file(f"{folder}/{plan_files.SCHEDULE_NAME}")
    names = plan_files.sequences_of(old)
    camera = context.active_camera()
    if camera is None or any(name not in notes or name not in sent for name in names):
        logger.warning("What the running night was sent cannot be read, so it is not changed.")
        context.night_session.change_failed = True
        return

    def held(name: str) -> set[str]:
        """Give the observations of one job.

        Returns
        -------
        ids : `set` [`str`]
            Their ids.
        """
        return {item[0] for item in sent.get(name, [])}

    current = None if night.current is None else PurePosixPath(sequence_of(night.current)).name
    ended = {PurePosixPath(sequence_of(job)).name for job in night.jobs if job.get("state") in JOB_ENDED}
    begun = {
        PurePosixPath(sequence_of(job)).name
        for job in night.jobs
        if int(job.get("completedCount", 0)) > 0 and job.get("state") not in JOB_ENDED
    } | ({current} if current else set())
    run = schedule_run.ScheduleRun(
        context.butler,
        context.astrometrics,
        plan,
        context.observer_location(),
        context.active_telescope(),
        context.planned_night,
        in_daylight=context.night_session.daylight_confirmed,
    )
    state = run.state()
    lights_left = {
        entry.id
        for entry in state.queue
        if any(request.frame_type == "LIGHT" for request in entry.exposure_requests)
    }
    # A begun job stays while it has pictures to take; the running one always.
    kept = {name for name in begun if name == current or held(name) & lights_left}
    taken = set().union(*(held(name) for name in begun | ended))
    reading = context.night_session.reading
    left_out = set(reading.left_out) if reading else set()
    # What the telescope gave up on stays out; one added since is new.
    once_sent = {item[0] for holds in sent.values() for item in holds}
    queue = [
        entry
        for entry in state.queue
        if entry.id not in taken and not (entry.target_id in left_out and entry.id in once_sent)
    ]
    targets, _ids, not_sent, _darks = _targets(context, state.model_copy(update={"queue": queue}))
    if run.by_day:
        targets = [plan_files.unaided(target) for target in targets]
    records = context.butler.read_plan().observations
    wanted = [night_change.signature_of(target, records) for target in targets]
    has = [notes[name] for name in names if name not in begun | ended]
    if wanted == has and kept == begun:
        if night_change.waiting_change(context, transport):
            night_change.withdraw(context, transport)
        context.night_session.sent_plan = mark
        return
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    frame_size_px = (camera.sensor_width_px, camera.sensor_height_px)
    darks = merge_calibration(run.dark_requests())
    dark, after_night, enabled, _yours = _closing_files(
        context, transport, darks, send_id, pictures, frame_size_px
    )
    between = f"{night_darks.darks_folder(context)}/{change_files.BETWEEN_SCRIPT}"
    files = plan_files.write_plan(
        targets,
        utc_offset=_kstars_offset(transport),
        after_night=after_night,
        shutdown_enabled=enabled if enabled is not None else True,
        plans_path=str(PurePosixPath(folder).parent),
        send_id=send_id,
        profile="Default",
        pictures_path=pictures,
        frame_size_px=frame_size_px,
        end_script=between,
        first_order=1 + max(int(name.split("-", 1)[0]) for name in notes),
    )
    schedule = files.pop(list(files)[-1])
    new_names = [PurePosixPath(path).name for path in files if path.endswith(".esq")]
    if focused_tonight(context, transport):
        schedule = plan_files.keep_jobs(schedule, set(new_names), focus=False)
    files[f"{folder}/{change_files.NEXT_SCHEDULE}"] = plan_files.with_jobs(schedule, old, kept)
    added = {
        name: [list(item) for item in target.observations]
        for name, target in zip(new_names, targets, strict=True)
    }
    notes |= {
        name: night_change.signature_of(target, records)
        for name, target in zip(new_names, targets, strict=True)
    }
    if context.night_session.ends != ends:
        # A Stop or Next target came meanwhile: its own list stands.
        return
    night_change.arm(
        context,
        transport,
        send_id=send_id,
        folder=folder,
        files=files,
        darks=dark,
        notes={plan_files.SENT_NAME: sent | added, night_change.SIGNATURES_NAME: notes},
        ends_night=not targets and not kept - {current},
    )
    context.night_session.sent_plan = mark
    context.night_session.shutdown_checked = not darks
    context.night_session.sent[send_id] = sent | added
    context.night_session.replaced_jobs |= set(names) - kept - ended
    # Marking changes the revision, so only what is new there is marked.
    fresh = [
        key
        for holds in added.values()
        for key, *_rows in holds
        if (record := records.get(key)) is not None
        and (record.telescope_send != send_id or record.telescope_settled)
    ]
    _note_sent(context, send_id, fresh)
    for key, why in not_sent.items():
        mark_left_out(context, key, why)


def _plan_mark(context: ControlContext, plan_id: str) -> str:
    """Give what of a plan a send holds, to see later whether it changed.

    Returns
    -------
    mark : `str`
        The order of the observations, what each asks for and whether it was
        finished. Empty when the plan is not a stored schedule.
    """
    records = context.butler.read_plan()
    schedule = records.schedules.get(plan_id)
    if schedule is None:
        return ""
    holds = [
        [key, item.plan.model_dump(mode="json"), item.finished_at is not None]
        for key in schedule.observation_ids
        if (item := records.observations.get(key)) is not None
    ]
    return json.dumps([schedule.observation_ids, holds])


def _send_change_or_mark(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan: ObservationSchedule | Observation,
) -> None:
    """Send a change of the plan, and note one that does not get there."""
    try:
        send_change(context, transport, night, plan)
    except (AstrometricsError, OSError, ValueError) as error:
        logger.warning("The change of tonight's plan was not sent: %s", error)
        context.night_session.change_failed = True
        context.night_session.sent_plan = ""


def _new_work_until(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan: ObservationSchedule | Observation,
    held: night_darks.HeldDarks,
) -> float | None:
    """Say until when the sky pictures that Ekos never got can be taken.

    Such pictures are of a target added after the night came to its darks.
    Ekos's own jobs tell which they are while it still lists them, so that a
    change which came too late counts too. Without them, what was ever sent
    does.

    Returns
    -------
    until : `float` or `None`
        The end of tonight's dark, in Unix seconds. `None` with no such
        picture, after dawn, on a night started by day, and for the plan of
        another night than the darks.
    """
    now = datetime.now(UTC)
    if not held.send_id.endswith(f"_{_plan_key(plan.id)}"):
        return None
    if getattr(plan, "night", None) != current_night(now):
        return None
    run = schedule_run.ScheduleRun(
        context.butler,
        context.astrometrics,
        plan,
        context.observer_location(),
        context.active_telescope(),
        context.planned_night,
        in_daylight=context.night_session.daylight_confirmed,
    )
    left_s = run.seconds_to_dawn()
    if left_s is None:
        return None
    records = context.butler.read_plan().observations
    folder = night_change.plan_folder(night)
    sent_ids = None
    if folder:
        sent = night_change.read_json(transport, f"{folder}/{plan_files.SENT_NAME}")
        names = (PurePosixPath(sequence_of(job)).name for job in night.jobs)
        sent_ids = {item[0] for name in names for item in sent.get(name, [])}
    has_new_work = any(
        (record := records.get(entry.id)) is not None
        and (record.telescope_send is None if sent_ids is None else entry.id not in sent_ids)
        and any(request.frame_type == "LIGHT" for request in entry.exposure_requests)
        for entry in run.state().queue
    )
    return now.timestamp() + left_s if has_new_work else None


def _takes_a_change_only(context: ControlContext, night: NightReading) -> bool:
    """Say whether a start of the running night has nothing to resume.

    Returns
    -------
    takes_a_change_only : `bool`
        `True` when no pause of yours holds it. Such a start moves nothing:
        it only sends what was changed of the plan.
    """
    return night.is_active and (context.night_session.focus_holds_pause or not _is_held(night))


def _is_held(night: NightReading) -> bool:
    """Say whether the night is paused, or about to be.

    Returns
    -------
    is_held : `bool`
        `True` for a pause asked of the capture tool or of the scheduler.
    """
    return night.capture_status in (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED) or night.status == SCHEDULER_PAUSED


def _go_on(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan: ObservationSchedule | Observation,
    stops: int,
) -> ObservationRunResult:
    """Answer a start while the telescope runs a night, which resumes it.

    The plan is not read: you wait for this answer, and the state tells the
    rest.

    Returns
    -------
    result : `ObservationRunResult`
        The job and `ACCEPTED`, with no schedule or observations.

    Raises
    ------
    AstrometricsError
        What a step failed with, when no Stop or Park was pressed.
    OSError
        The same, for a step that could not reach a file or a computer.
    ValueError
        The same, for an answer that could not be read.
    _StoppedError
        Never leaves: a stopped Start is taken back and returns.
    """
    # Darks that wait are taken whichever night's plan resumes them: you may
    # come the next day.
    reason, outcome = ACCEPTED, "ran"
    try:
        _go_no_further(context, stops)
        held = darks_of(context, transport, night)
        if held is None:
            # What was changed since the send goes along, also with a resume.
            _send_change_or_mark(context, transport, night, plan)
            # A pause for focusing ends by itself.
            if not context.night_session.focus_holds_pause:
                if _is_held(night):
                    context.night_session.paused_by_you = False
                _resume(transport, night, plan.id)
        else:
            # The telescope is covered now. A target added meanwhile is taken
            # after the darks, once you have uncovered it and pressed Resume.
            context.night_session.darks_more_until = _new_work_until(context, transport, night, plan, held)
            _start_darks(context, transport, night, held)
        _go_no_further(context, stops)
    except _StoppedError, AstrometricsError, OSError, ValueError:
        # A step that fails after a Stop failed because of it.
        if context.night_session.stops == stops:
            raise
        _take_back(context, transport)
        reason, outcome = _STOPPED_START, "skipped"
    subject = getattr(plan, "target_id", None) or f"Night of {plan.night}"
    with registered_job(job_type=schedule_run.JOB_TYPE, target_id=subject) as job:
        job.mark("completed", 100, progress_total=100, message=reason)
    summary = schedule_run._summary(context.astrometrics, job.job_id, subject)
    return ObservationRunResult(job=summary, outcome=outcome, reason=reason)


def _clear_last_night(context: ControlContext, transport: DBusTransport, night: NightReading) -> None:
    """Keep the counts of the last send, then take its jobs out of Ekos.

    Its results would else be read as this night's until the new jobs load.
    """
    if not night.ready or not night.jobs:
        return
    keep_counts(context, night)
    _send(transport, [ask(SCHEDULER, "removeAllJobs")])
    memory = context.night_session
    memory.reading, memory.done, memory.job_counts, memory.send_id = None, None, {}, ""
    memory.dropped = {}


def start_night(
    context: ControlContext,
    plan: ObservationSchedule | Observation,
    *,
    in_daylight: bool = False,
    solar_filter_attached: bool = False,
) -> ObservationRunResult:
    """Start tonight's schedule; an observation given alone goes on it first.

    Parameters
    ----------
    context : `ControlContext`
        The shared control state.
    plan : `ObservationSchedule` or `Observation`
        Tonight's schedule, or one observation to add to it.

    Returns
    -------
    result : `ObservationRunResult`
        As `run_night`.
    """
    # Read at the press: a Stop from here on wins.
    stops = context.night_session.stops
    waits_until = context.night_session.darks_more_until
    try:
        if isinstance(plan, Observation):
            plan = _put_on_tonight(
                context, plan, in_daylight=in_daylight, solar_filter_attached=solar_filter_attached
            )
        return run_night(
            context, plan, in_daylight=in_daylight, solar_filter_attached=solar_filter_attached, stops=stops
        )
    except Exception:
        # A start that is refused or fails leaves a waiting session as it was.
        if context.night_session.stops == stops:
            context.night_session.darks_more_until = waits_until
        raise


def _put_on_tonight(
    context: ControlContext, observation: Observation, *, in_daylight: bool, solar_filter_attached: bool
) -> ObservationSchedule:
    """Check that the night can start, then put an observation on it.

    Every check comes before anything is stored.

    Returns
    -------
    schedule : `ObservationSchedule`
        Tonight's schedule with the observation.

    Raises
    ------
    ConflictError
        While the telescope focuses, in weather that is not safe, or with
        KStars not open on the telescope computer.
    ConfigurationError
        With no site set.
    """
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    if context.night_session.focus_lock.locked():
        raise ConflictError("The telescope is focusing. Press Start again once it has finished.")
    # Refused before the observation is added, so that the schedule stays.
    reached = _reach(context)
    if reached is None:
        raise ConflictError(_NOT_OPENED)
    is_going = reached[1].is_active or darks_of(context, *reached) is not None
    if not is_going:
        if context.observer_location() is None:
            require_observer_location(context.config)
        takes_light = any(row.frame_type == "LIGHT" for row in observation.plan.exposures)
        length_s = sum(
            row.count * row.exposure_s for row in observation.plan.exposures if row.frame_type == "LIGHT"
        )
        near_sun = (
            []
            if solar_filter_attached or not takes_light
            else targets_near_sun(
                context.astrometrics,
                context.observer_location(),
                [Visit(observation.target_id, length_s)],
                datetime.now(UTC),
                _mount_at(context),
            )
        )
        schedule_run.refuse_unconfirmed(
            context.observer_location(), near_sun, in_daylight=in_daylight, takes_light=takes_light
        )
        if takes_light and not hardware_operations.refresh_safety_assessment(context).permits_observing():
            raise ConflictError("The weather is not safe for observing.")
    if context.add_to_tonight is None:
        raise ConfigurationError("An observation is started through a Wayfinder, which holds the planner.")
    return context.add_to_tonight(observation, is_going=is_going)


def run_night(
    context: ControlContext,
    plan: ObservationSchedule | Observation,
    *,
    in_daylight: bool = False,
    solar_filter_attached: bool = False,
    stops: int | None = None,
) -> ObservationRunResult:
    """Hand tonight's plan to the telescope.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage, the policy and the telescope.
    plan : `ObservationSchedule` or `Observation`
        What to take.

    Returns
    -------
    result : `ObservationRunResult`
        The call returns once the telescope has accepted the night:
        ``outcome`` is ``"ran"`` and ``reason`` is `ACCEPTED`.

    Raises
    ------
    AstrometricsError
        What a step failed with, when no Stop or Park was pressed.
    OSError
        The same, for a step that could not reach a file or a computer.
    ValueError
        The same, for an answer that could not be read.
    _StoppedError
        Never leaves: a stopped Start is taken back and returns.
    ConflictError
        If this app is already taking pictures, the weather is not safe,
        KStars is not open on the telescope computer, the Sun is up without
        `in_daylight`, or a target is near it without `solar_filter_attached`.
    InvalidArgumentError
        If the plan is not tonight's, or no target of it can be taken.
    """
    stops = context.night_session.stops if stops is None else stops
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    if context.capture_runs.is_running():
        raise ConflictError("The telescope is taking pictures. Stop them, then press Start again.")
    reached = _reach(context)
    if reached is None:
        raise ConflictError(_NOT_OPENED)
    transport, night = reached
    if context.night_session.focus_lock.locked() and not _takes_a_change_only(context, night):
        raise ConflictError("The telescope is focusing. Press Start again once it has finished.")
    if night_change.is_swapping(context, transport, night):
        # A change is being put in: the night is stopped for a moment only.
        with night_change.holding_scheduler(context, transport):
            night = look(transport)
    if night.is_active or darks_of(context, transport, night) is not None:
        memory = context.night_session
        # Only a pause that took place moves the mount again. Taking back a
        # planned one moves nothing.
        is_paused = night.capture_status != CAPTURE_PAUSE_PLANNED and (
            night.capture_status == CAPTURE_PAUSED or night.status == SCHEDULER_PAUSED
        )
        # Only by day can a leave be missing, and at night nothing is read,
        # because you wait for this answer.
        if is_paused and schedule_run.sun_is_up(context.observer_location(), datetime.now(UTC)):
            if transport.run([read_property(MOUNT, "parkStatus")])[0].value == _PARKED:
                # A parked mount may have been uncovered since.
                memory.solar_confirmed = memory.daylight_confirmed = False
            run = schedule_run.ScheduleRun(
                context.butler, context.astrometrics, plan, context.observer_location()
            )
            near_sun = (
                [] if solar_filter_attached or memory.solar_confirmed else run.near_sun(_mount_at(context))
            )
            schedule_run.refuse_unconfirmed(
                context.observer_location(),
                near_sun,
                in_daylight=in_daylight or memory.daylight_confirmed,
                takes_light=run.takes_light(),
            )
        memory.solar_confirmed |= solar_filter_attached
        memory.daylight_confirmed |= in_daylight
        return _go_on(context, transport, night, plan, stops)
    # A Resume after the darks ends the wait with the press, so that nothing
    # asks you to uncover the telescope while the night is being sent.
    context.night_session.darks_more_until = None
    # Before the run reads the darks of the library, which it does once.
    _fetch_darks(context)
    run = schedule_run.ScheduleRun(
        context.butler,
        context.astrometrics,
        plan,
        context.observer_location(),
        context.active_telescope(),
        context.planned_night,
        in_daylight=in_daylight,
    )
    run.check()
    takes_light = run.takes_light()
    near_sun = [] if solar_filter_attached or not takes_light else run.near_sun(_mount_at(context))
    schedule_run.refuse_unconfirmed(
        context.observer_location(), near_sun, in_daylight=in_daylight, takes_light=takes_light
    )
    context.night_session.solar_confirmed = solar_filter_attached
    context.night_session.daylight_confirmed = in_daylight
    if run.too_late:
        # Refused before anything is cleared, connected or opened.
        state = run.state()
        has_lights = any(
            request.frame_type == "LIGHT" for entry in state.queue for request in entry.exposure_requests
        )
        if not has_lights and not _targets(context, state)[3]:
            raise ConflictError(run.nothing_in_time())
    subject = getattr(plan, "target_id", None) or f"Night of {plan.night}"
    with registered_job(job_type=schedule_run.JOB_TYPE, target_id=subject) as job:
        reason, notes, outcome = ACCEPTED, [], "ran"
        try:
            _go_no_further(context, stops)
            _clear_last_night(context, transport, night)
            state = run.state()
            lights = any(
                request.frame_type == "LIGHT" for entry in state.queue for request in entry.exposure_requests
            )
            _go_no_further(context, stops)
            if lights and not _connect_for_night(context, transport, night):
                job.mark("completed", 100, progress_total=100, message=_STOPPED_START)
                result = run.result(
                    schedule_run._summary(context.astrometrics, job.job_id, subject), _STOPPED_START
                )
                return result.model_copy(update={"outcome": "skipped", "reason": _STOPPED_START})
            _go_no_further(context, stops)
            targets, run.started, left_out, darks = _targets(context, state)
            if run.by_day:
                targets = [plan_files.unaided(target) for target in targets]
            # Darks move nothing and need no sky.
            safe = not targets or hardware_operations.refresh_safety_assessment(context).permits_observing()
            if not safe:
                raise ConflictError("The weather is not safe for observing.")
            notes = [f"{key} was left out: it {why}." for key, why in left_out.items()]
            notes += [f"{key} was not sent: it cannot be taken before dawn." for key in run.too_late.values()]
            if not state.queue and not state.darks:
                reason, outcome = run.nothing_reason(), "skipped"
            elif not targets and darks:
                temperature_c = _temperature(context, state)
                _start_darks_only(context, transport, night, plan.id, darks, temperature_c, stops)
            elif not targets and not left_out:
                reason, outcome = schedule_run.NOTHING_MISSING, "skipped"
            elif not targets:
                raise InvalidArgumentError(" ".join(notes))
            else:
                # By day nothing is guided.
                if not run.by_day:
                    _connect_guider_for_night(context)
                start(context, transport, plan.id, targets, darks, stops, run.seconds_to_dawn())
                _go_no_further(context, stops)
                context.night_session.reading = None
                context.night_session.dropped = {}
                context.night_session.filter_problems = {}
                context.night_session.focus_message = None
                for key, why in left_out.items():
                    mark_left_out(context, key, why)
        except _StoppedError, AstrometricsError, OSError, ValueError:
            # A step that fails after a Stop failed because of it.
            if context.night_session.stops == stops:
                raise
            _take_back(context, transport)
            reason, outcome, notes = _STOPPED_START, "skipped", []
        job.mark("completed", 100, progress_total=100, message=reason)
    result = run.result(schedule_run._summary(context.astrometrics, job.job_id, subject), reason)
    return result.model_copy(update={"outcome": outcome, "reason": reason, "notes": [*notes, *result.notes]})


def take_darks(context: ControlContext, plan: ObservationSchedule) -> ObservationRunResult:
    """End the night, park, and hold the night's missing darks for you.

    The targets stay planned. The darks wait as after a night of darks alone,
    and the mount stays parked. With no dark missing, nothing is stopped.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the plan and the telescope.
    plan : `ObservationSchedule`
        Tonight's schedule.

    Returns
    -------
    result : `ObservationRunResult`
        The job and the plan as it is after the call.

    Raises
    ------
    ConflictError
        If KStars is not open, or this app is taking pictures.
    AstrometricsError
        What a step failed with, when no Stop or Park was pressed: with
        `HardwareError` the night did not end or the mount did not park.
    OSError
        The same, for a step that could not reach a file or a computer.
    ValueError
        The same, for an answer that could not be read.
    _StoppedError
        Never leaves: a stopped call is taken back and returns.
    """
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    if context.capture_runs.is_running():
        raise ConflictError("The telescope is taking pictures. Stop them, then press Start again.")
    reached = _reach(context)
    if reached is None:
        raise ConflictError(_NOT_OPENED)
    transport, night = reached
    context.night_session.paused_by_you = False
    _fetch_darks(context)
    run = schedule_run.ScheduleRun(context.butler, context.astrometrics, plan, context.observer_location())
    run.check()
    darks = merge_calibration(run.dark_requests())
    subject = f"Night of {plan.night}"
    with registered_job(job_type=schedule_run.JOB_TYPE, target_id=subject) as job:
        reason, outcome = ACCEPTED, "ran"
        if not darks:
            reason, outcome = schedule_run.NOTHING_MISSING, "skipped"
        elif darks_of(context, transport, night) is None:
            temperature_c = _temperature(context, run.state())
            if night.is_active:
                stop_night(context, park=True)
                night = look(transport)
            # Read after the stop above: a Stop of yours from here on wins.
            stops = context.night_session.stops
            try:
                _start_darks_only(context, transport, night, plan.id, darks, temperature_c, stops)
            except _StoppedError, AstrometricsError, OSError, ValueError:
                if context.night_session.stops == stops:
                    raise
                _take_back(context, transport)
                reason, outcome = _STOPPED_START, "skipped"
        job.mark("completed", 100, progress_total=100, message=reason)
    result = run.result(schedule_run._summary(context.astrometrics, job.job_id, subject), reason)
    return result.model_copy(update={"outcome": outcome, "reason": reason})


def pause_night(context: ControlContext) -> None:
    """Pause after the picture being taken, never cutting it.

    Between two pictures it tries for about ten seconds. A stop or a skip
    that comes meanwhile ends the wait.

    With no night going it does nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the telescope.

    Raises
    ------
    ConflictError
        If the telescope is not taking a picture, when it cannot be paused.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    context.night_session.pauses += 1
    context.night_session.focus_holds_pause = False
    ends = context.night_session.ends
    reached = _reach(context)
    if reached is not None and darks_of(context, *reached) is not None:
        # Darks that wait need no pause; those being taken pause as any other.
        if darks_are_running(reached[0]):
            _send(reached[0], [ask(CAPTURE, "pause")])
        return
    if reached is None or not reached[1].is_active:
        return
    transport, night = reached
    context.night_session.paused_by_you = True
    paused = (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED)
    deadline = time.monotonic() + _PAUSE_RETRY_SECONDS
    longest = time.monotonic() + _DITHER_PAUSE_SECONDS
    if night.capture_status in paused:
        # This pause is yours now, so no later read may resume it.
        mark_focus_pause(transport, night, paused=False)
    while night.is_active and night.capture_status not in paused:
        if context.night_session.ends != ends:
            return
        _send(transport, [ask(CAPTURE, "pause")])
        night = look(transport)
        if not night.is_active or night.capture_status in paused:
            return
        if night.capture_status == CAPTURE_DITHERING:
            # Ekos takes no pause during a dither, so ask again after it.
            deadline = min(time.monotonic() + _PAUSE_RETRY_SECONDS, longest)
        if time.monotonic() >= deadline:
            context.night_session.paused_by_you = False
            raise ConflictError(
                "The telescope can only be paused while it takes a picture. "
                "Try again in a moment, or use Stop."
            )
        time.sleep(_WAIT_SECONDS)


def _end(transport: DBusTransport) -> None:
    """End the telescope's night, and stop what it may still be doing.

    Raises
    ------
    HardwareError
        If the night did not end.
    """
    _send(transport, [ask(SCHEDULER, "stop")])
    if not _wait_for(transport, active=False):
        raise HardwareError("The telescope did not end the night.")
    # A solve or a slew that was under way can go on after the schedule ends.
    transport.run([ask(ALIGN, "abort"), ask(GUIDE, "abort")])
    if transport.run([read_property(MOUNT, "status")])[0].value in MOUNT_MOVING:
        _send(transport, [ask(MOUNT, "abort")])
    # Ending the schedule leaves a focus run going.
    _abort_focus(transport)
    _send(transport, [ask(SCHEDULER, "removeAllJobs")])


def _abort_focus(transport: DBusTransport) -> None:
    """Tell Ekos to give up its focus. A failure must not hold up a stop."""
    with contextlib.suppress(AstrometricsError, OSError):
        transport.run([ask(FOCUS, "abort", "s", FOCUS_TRAIN)])


def stop_night(context: ControlContext, park: bool = False) -> None:
    """End the night now, then park the mount if asked.

    The telescope's night is ended first, so that it moves nothing after the
    park. The park goes on when ending fails.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the telescope and the mount.
    park : `bool`, optional
        Also stop the guiding and park the mount.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode, before anything is sent;
    `HardwareError` if the night could not be ended; and
    `ExternalServiceError` if it cannot be told whether a night is running.
    The park is sent in both cases.
    """
    hardware_operations.require_authoritative(
        context, ObservatoryCapability.MOUNT_CONTROL if park else ObservatoryCapability.CAPTURE_ORCHESTRATION
    )
    context.night_session.ends += 1
    context.night_session.stops += 1
    context.night_session.paused_by_you = False
    context.night_session.darks_more_until = None
    context.night_session.stop_parks = park
    context.night_session.focus_message = None
    # A confirmation is for the night it was given for.
    context.night_session.solar_confirmed = context.night_session.daylight_confirmed = False
    close_watch(context)
    failure: AstrometricsError | None = None
    reached = None
    try:
        reached = _reach(context)
    except ExternalServiceError:
        done = "The mount was told to park" if park else "The app stopped what it was doing"
        failure = ExternalServiceError(
            f"{done}, but it cannot tell whether a night is still running on the telescope, "
            "which may move again. Check it.",
            report="status",
        )
    if reached is not None and (
        context.night_session.focus_lock.locked() or reached[1].focus_status in FOCUS_BUSY
    ):
        _abort_focus(reached[0])
    if reached is not None:
        night_change.withdraw(context, reached[0])
    # A Stop waits for a change being put in, and goes on whatever holds on.
    held = (
        contextlib.nullcontext()
        if reached is None
        else night_change.holding_scheduler(context, reached[0], wait_s=_STOP_WAIT_S, force=True)
    )
    with held:
        if reached is not None and night_change.is_swapping(context, *reached):
            reached = reached[0], look(reached[0])
        failure = _end_night(context, reached, failure)
    if reached is not None:
        context.night_session.dither_checked = False
        ekos_dither.restore_left(context, reached[0])
    observing_run.stop_run(context, park)
    if failure is not None:
        raise failure


def _end_night(
    context: ControlContext,
    reached: tuple[DBusTransport, NightReading] | None,
    failure: AstrometricsError | None,
) -> AstrometricsError | None:
    """End the telescope's night, or let its darks go.

    Returns
    -------
    failure : `AstrometricsError` or `None`
        What could not be ended, or `failure` as given.
    """
    if reached is not None and darks_of(context, *reached) is not None:
        # The scheduler is closing: stopping it would leave the night open.
        _release_darks(context, reached[0])
    elif reached is not None and reached[1].is_active:
        keep_counts(context, reached[1])
        context.night_session.ending = True
        # A night you start by hand in Ekos afterward must not end at dawn.
        _end_no_night_at_dawn(context, reached[0])
        try:
            _release_wait(*reached)
            _end(reached[0])
            context.night_session.active = False
            forget_counts(context)
            folder = night_darks.darks_folder(context)
            if night_darks.is_waiting(reached[0], folder):
                # The night never comes to its darks now.
                marker = f"{folder}/{dark_files.WAITING_NAME}"
                reached[0].write_files({marker: night_darks.RELEASED_MARK})
        except (AstrometricsError, OSError, ValueError) as error:
            logger.warning("The night could not be ended: %s", error)
            failure = HardwareError(
                "The night's plan could not be ended, so the telescope may move again. Check it."
            )
        finally:
            context.night_session.ending = False
    return failure


def _store_skip(context: ControlContext, target_id: str, job: dict[str, Any]) -> None:
    """Keep with the observations of a job that you skipped its target.

    Their counts are kept already (`night_counts.keep_counts`).

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage.
    target_id : `str`
        The target.
    job : `dict`
        The job being taken, as the telescope reports it.
    """
    sequence = sequence_of(job)
    sent = context.night_session.sent.get(plan_files.send_of(sequence), {})
    holds = {item[0] for item in sent.get(PurePosixPath(sequence).name, [])}
    plan_store.mark_skipped(context.butler, current_night(datetime.now(UTC)), target_id, holds)


def _darks_after_skip(context: ControlContext, transport: DBusTransport, send_id: str, stops: int) -> None:
    """End the schedule after the last target was skipped, and hold the darks.

    Raises
    ------
    HardwareError
        If the night could not go on to its darks. The mount is then parked.
    """
    context.night_session.ending = True
    try:
        _end(transport)
        may_go = partial(_go_no_further, context, stops)
        may_go()
        _hold_here(context, transport, send_id, may_go=may_go)
        may_go()
    except (_StoppedError, AstrometricsError, OSError, ValueError) as error:
        if context.night_session.stops != stops:
            _take_back(context, transport)
            return
        logger.warning("The night could not go on to its darks: %s", error)
        stop_night(context, park=True)
        raise HardwareError(
            "The calibration frames could not be held, so the night was ended and parked."
        ) from error
    finally:
        context.night_session.ending = False


def skip_target(context: ControlContext) -> None:
    """End the current target for good and go on with the next.

    Ekos cannot drop one job of a running night, so the night is stopped and
    started again with the targets still to take. With no target after this
    one, the night is ended and the mount parked, as at the end of a night.
    With no night going it does nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the telescope.

    Notes
    -----
    Raises `ConflictError` with no current target or a night this app did not
    send; `HardwareError` if the telescope did not take the new plan, and the
    mount is then parked; and `PermissionDeniedError` in monitor mode.
    """
    # Read at the press: a Stop from here on wins.
    stops = context.night_session.stops
    # Refused in monitor mode also with no night, as pause is.
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    reached = _reach(context)
    if reached is not None and darks_of(context, *reached) is not None:
        _release_darks(context, reached[0])
        return
    if reached is None or not reached[1].is_active:
        return
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    context.night_session.paused_by_you = False
    transport = reached[0]
    with night_change.holding_scheduler(context, transport):
        if context.night_session.stops != stops:
            return
        # Read again: a change may have been put in while waiting.
        _skip_current(context, transport, look(transport), stops)


def _skip_current(context: ControlContext, transport: DBusTransport, night: NightReading, stops: int) -> None:
    """Leave out the target being taken and start the night again without it.

    A change that waits goes in with it. The caller holds the scheduler lock.

    Raises
    ------
    ConflictError
        With no current target, or a night this app did not send.
    HardwareError
        If the telescope did not take the new plan. The mount is then parked.
    """
    if not night.is_active:
        return
    context.night_session.ends += 1
    _release_wait(transport, night)
    index = current_index(night)
    if index is None:
        raise ConflictError("The telescope is waiting and works on no target now.")
    sequence = sequence_of(night.current or {})
    if plan_files.target_id_of(sequence) is None:
        raise ConflictError("This night was not started from this app, so no target can be skipped.")
    folder = PurePosixPath(unquote(sequence.removeprefix("file://"))).parent
    schedule = str(folder / plan_files.SCHEDULE_NAME)
    ended = {PurePosixPath(sequence_of(job)).name for job in night.jobs if job.get("state") in JOB_ENDED}
    # A target and its copy share a sequence, so both go.
    gone = ended | {PurePosixPath(sequence).name}
    # A change that waits goes in now, with the skip: its list is the rest.
    changed = None
    if night_change.waiting_change(context, transport):
        changed = transport.read_file(str(folder / change_files.NEXT_SCHEDULE))
        night_change.withdraw(context, transport)
    keep = (
        set(plan_files.sequences_of(changed)) - gone
        if changed
        else {
            PurePosixPath(sequence_of(job)).name
            for job in night.jobs
            if sequence_of(job) != sequence and job.get("state") not in JOB_ENDED
        }
    )
    skipped = str(plan_files.target_id_of(sequence))
    if not context.night_session.solar_confirmed:
        # The way to the next target is a new one.
        visits = [Visit(str(plan_files.target_id_of(name)), 0.0) for name in sorted(keep)]
        near_sun = targets_near_sun(
            context.astrometrics, context.observer_location(), visits, datetime.now(UTC), _mount_at(context)
        )
        if near_sun:
            raise ConflictError(
                "The next target is at or near the Sun. Stop, then start again with the solar filter.",
                details={"solar_filter": True, "near_sun": near_sun},
            )
    keep_counts(context, night)
    if not keep:
        _store_skip(context, skipped, night.current or {})
        mark_left_out(context, skipped, "was skipped")
        if night_darks.waits_for(transport, night_darks.darks_folder(context), plan_files.send_of(sequence)):
            _darks_after_skip(context, transport, plan_files.send_of(sequence), stops)
        else:
            stop_night(context, park=True)
        return
    if night.capture_status in (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED):
        # The new send uses the same folder.
        mark_focus_pause(transport, night, paused=False)
    needs_focus = not focused_tonight(context, transport)
    kept = plan_files.keep_jobs(changed or transport.read_file(schedule), keep, focus=needs_focus)
    transport.write_files({schedule: kept})
    _store_skip(context, skipped, night.current or {})
    mark_left_out(context, skipped, "was skipped")
    if context.night_session.focus_lock.locked() or night.focus_status in FOCUS_BUSY:
        _abort_focus(transport)
    try:
        context.night_session.ending = True
        try:
            _end(transport)
            may_go = partial(_go_no_further, context, stops)
            may_go()
            _load_and_start(transport, schedule, plan_files.job_count(kept), may_go=may_go)
            may_go()
        finally:
            context.night_session.ending = False
    except (_StoppedError, AstrometricsError, OSError, ValueError) as error:
        if context.night_session.stops != stops:
            _take_back(context, transport)
            return
        logger.warning("The night could not go on after a skip: %s", error)
        stop_night(context, park=True)
        raise HardwareError(
            "The telescope could not go on with the next target, so the night was ended and parked."
        ) from error
