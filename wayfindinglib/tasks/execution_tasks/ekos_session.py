"""Purpose: Hand a night to Ekos, watch it, and pause, skip or stop it.

Description: Ekos, on the telescope's computer, takes the night by itself, so
the night goes on when the connection drops. This app sends the plan and
reads how it goes. Nothing about the night is kept here that Ekos does not
also know, so a restart of the app loses nothing.

`run_night`, `pause_night`, `stop_night` and `skip_target` are the work
behind `observatory.run`, `pause`, `stop` and `skip`. One rule chooses the
path, in `_reach`: when KStars is open on the telescope computer, the night
belongs to Ekos; otherwise this app takes the pictures itself, as before.
The built-in test telescope never uses Ekos.

The rules are those of the app's own run: the app may send nothing in monitor
mode, and a plan must be for tonight. Refusals are typed errors. Reading the
state never fails: a computer that cannot be reached is a state.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
)
from astrometricslib.jobs import registered_job
from wayfindinglib.analytics.observation_reading import current_night
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.drivers.ekos.dbus_client import Call, DBusTransport, Reply
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.observation_run_result import ObservationRunResult
from wayfindinglib.tasks.control_tasks import hardware_operations, observing_run
from wayfindinglib.tasks.control_tasks.night_reading import (
    ALIGN,
    CAPTURE,
    CAPTURE_PAUSE_PLANNED,
    CAPTURE_PAUSED,
    GUIDE,
    JOB_ENDED,
    MOUNT,
    MOUNT_MOVING,
    SCHEDULER,
    SCHEDULER_PAUSED,
    NightReading,
    ask,
    close_watch,
    current_index,
    forget_counts,
    is_open,
    look,
    mark_left_out,
    open_guider,
    read_property,
    read_state,
    sequence_of,
    transport_for,
)
from wayfindinglib.tasks.execution_tasks import package_run
from wayfindinglib.tasks.execution_tasks.imaging_queue import filter_name

if TYPE_CHECKING:
    from wayfindinglib.api.observatory.context import ControlContext
    from wayfindinglib.drivers.butler import PlanRecords
    from wayfindinglib.models.planning.observation import Observation
    from wayfindinglib.models.planning.observation_package import ObservationPackage

__all__ = ["pause_night", "read_state", "run_night", "skip_target", "start", "stop_night"]

logger = logging.getLogger(__name__)

ACCEPTED = "The telescope has the plan and runs the night by itself."
"""The reason of a run result whose night was handed to the telescope."""

_UNKNOWN = (
    "The telescope computer does not answer, so the app cannot tell whether a night is running. "
    "Nothing was sent."
)
"""What you read when a command cannot be given safely."""

_PAUSE_RETRY_SECONDS = 10.0
"""How long a pause waits for the next picture, long enough for a download, a
dither and its settling."""

_PLANS_FOLDER = ".astrometrics-plans"
"""The folder for plan files, under the pictures folder."""

_WAIT_TRIES = 20
"""How often to look for the answer to a start or a stop."""

_WAIT_SECONDS = 0.5
"""Time between two looks."""

_WINDOW_STEP_SECONDS = 300.0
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
    """Choose the path: the telescope's own night, or this app's run.

    Returns
    -------
    reached : `tuple` or `None`
        The transport and the reading when KStars is open on the telescope
        computer. `None` when it is certainly closed, or there is no way to
        reach it: this app then takes the pictures itself.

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


def _targets(
    context: ControlContext, state: Any
) -> tuple[list[plan_files.PlanTarget], list[str], dict[str, str]]:
    """Turn what is missing of a plan into the targets to send.

    Observations of one target become one job. A target with no position, or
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
    """
    rows: dict[str, list[plan_files.PlanExposure]] = {}
    starts: dict[str, datetime | None] = {}
    observation_ids: list[str] = []
    unusable: dict[str, str] = {}
    wheel: list[str] | None = None
    now = datetime.now(UTC)
    for entry in state.queue:
        lights = [request for request in entry.exposure_requests if request.frame_type == "LIGHT"]
        if not lights:
            continue
        observation_ids.append(entry.id)
        start = entry.computed_start_time
        starts.setdefault(entry.target_id, start if start is not None and start > now else None)
        slots = {}
        for request in lights:
            if filter_name(request.filter) is None:
                slots[request.filter] = None
                continue
            names = hardware_operations.read_filter_names(context) if wheel is None else wheel
            wheel = names
            slot = hardware_operations.wheel_slot(context, request.filter, names or [])
            if slot is None:
                why = "which the filter wheel does not have" if names else "and the wheel cannot be read"
                unusable[entry.target_id] = f"needs the {request.filter.name} filter, {why}"
            slots[request.filter] = slot
        rows.setdefault(entry.target_id, []).extend(
            plan_files.PlanExposure(
                filter_name=slots[request.filter],
                exposure_s=request.exposure_s,
                count=request.count,
                delay_s=request.delay_s,
                binning=request.binning or 1,
            )
            for request in lights
        )
    telescope = context.active_telescope()
    records = context.butler.read_plan().observations
    targets: list[plan_files.PlanTarget] = []
    left_out: dict[str, str] = {}
    for target_id, exposures in rows.items():
        # A wrong filter would spoil every picture, so the target is not sent.
        if target_id in unusable:
            left_out[target_id] = unusable[target_id]
            continue
        try:
            position = hardware_operations.resolve_destination(context, target_id)
        except AstrometricsError as error:
            logger.info("%s has no position to send: %s", target_id, error.message)
            left_out[target_id] = "has no position"
            continue
        floors = [
            record.plan.minimum_altitude_deg
            for key in observation_ids
            if (record := records.get(key)) is not None
            and record.target_id == target_id
            and record.plan.minimum_altitude_deg is not None
        ]
        floor, ceiling = max(floors, default=None), 90.0
        if telescope is not None and telescope.altitude_limits_enabled:
            floor = max(telescope.min_altitude_deg, floor if floor is not None else -90.0)
            ceiling = telescope.max_altitude_deg
        rises_at, reachable = _window(context, position, floor, ceiling)
        if not reachable:
            left_out[target_id] = "stays outside the altitude limits"
            continue
        start = starts[target_id]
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
                minimum_altitude_deg=floor,
                start_at=start,
            )
        )
    return targets, observation_ids, left_out


def _window(
    context: ControlContext, position: Any, floor_deg: float | None, ceiling_deg: float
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
    if site is None or (floor_deg is None and ceiling_deg >= 90.0):
        return None, True
    import numpy as np
    from astropy import units
    from astropy.coordinates import AltAz, SkyCoord
    from astropy.time import Time

    from wayfindinglib.astronomy.coordinate_transforms import earth_location

    floor = -90.0 if floor_deg is None else floor_deg
    location = earth_location(site["latitude"], site["longitude"], site.get("elevation", 0.0))
    seconds = np.arange(0.0, 86400.0, _WINDOW_STEP_SECONDS)
    frame = AltAz(obstime=Time.now() + seconds * units.s, location=location)
    altitude = (
        SkyCoord(ra=position.ra_deg * units.deg, dec=position.dec_deg * units.deg).transform_to(frame).alt.deg
    )
    within = np.flatnonzero((altitude >= floor) & (altitude <= ceiling_deg))
    if within.size == 0:
        return None, False
    if within[0] == 0:
        return None, True
    return datetime.fromtimestamp(time.time() + float(seconds[within[0]]), UTC), True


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


def _load_and_start(transport: DBusTransport, schedule: str, jobs: int) -> None:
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


def start(
    context: ControlContext, transport: DBusTransport, plan_id: str, targets: Sequence[plan_files.PlanTarget]
) -> None:
    """Send a plan to the telescope and start it, or resume it.

    A second start of the plan that is running does nothing. A paused one
    goes on.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy, the configuration and the camera.
    transport : `DBusTransport`
        Reaches the telescope computer.
    plan_id : `str`
        The package or observation the targets come from.
    targets : `~collections.abc.Sequence` [`PlanTarget`]
        What to take.

    Raises
    ------
    ConflictError
        If the window for running a night was never opened.
    InvalidArgumentError
        With no camera.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode, `ConflictError` also if
    another night runs, a pause has not taken effect yet or the guider is busy
    and not the app's to stop, and `HardwareError` if the guider does not stop
    or the telescope does not take the plan.
    """
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    night = look(transport)
    if night.is_active:
        _resume(transport, night, plan_id)
        return
    if not night.ready:
        raise ConflictError("Open the observing window in the telescope's software, then press Start again.")
    camera = context.active_camera()
    if camera is None:
        raise InvalidArgumentError("Choose a camera before starting the night.")
    _stop_guider(context, transport)
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    send_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}_{_plan_key(plan_id)}"
    files = plan_files.write_plan(
        targets,
        plans_path=f"{pictures}/{_PLANS_FOLDER}",
        send_id=send_id,
        # "Default" makes Ekos keep the equipment profile it has: it cannot
        # say which one is connected, and another name would switch to it.
        profile="Default",
        pictures_path=pictures,
        frame_size_px=(camera.sensor_width_px, camera.sensor_height_px),
    )
    transport.write_files(files)
    _load_and_start(transport, list(files)[-1], len(targets))
    context.night_session.active = True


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

    Raises
    ------
    ConflictError
        If it is another night, or the picture before a pause is not done.
    """
    if not _is_plan(night, plan_id):
        raise ConflictError("The telescope is already running a night. Stop it first.")
    if night.capture_status == CAPTURE_PAUSE_PLANNED:
        raise ConflictError("The telescope is finishing a picture. Press Start again once it has paused.")
    if night.capture_status == CAPTURE_PAUSED:
        _send(transport, [ask(CAPTURE, "toggleSequence")])
    elif night.status == SCHEDULER_PAUSED:
        _send(transport, [ask(SCHEDULER, "start")])


def _go_on(
    context: ControlContext,
    transport: DBusTransport,
    night: NightReading,
    plan: ObservationPackage | Observation,
) -> ObservationRunResult:
    """Answer a start while the telescope runs a night, which resumes it.

    The plan is not read: you wait for this answer, and the state tells the
    rest.

    Returns
    -------
    result : `ObservationRunResult`
        The job and `ACCEPTED`, with no package or observations.
    """
    _resume(transport, night, plan.id)
    subject = getattr(plan, "target_id", None) or f"Night of {plan.night}"
    with registered_job(job_type=package_run.JOB_TYPE, target_id=subject) as job:
        job.mark("completed", 100, progress_total=100, message=ACCEPTED)
    summary = package_run._summary(context.astrometrics, job.job_id, subject)
    return ObservationRunResult(job=summary, outcome="ran", reason=ACCEPTED)


def run_night(context: ControlContext, plan: ObservationPackage | Observation) -> ObservationRunResult:
    """Hand tonight's plan to the telescope, or take it with this app.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage, the policy and the telescope.
    plan : `ObservationPackage` or `Observation`
        What to take.

    Returns
    -------
    result : `ObservationRunResult`
        For a night handed to the telescope, the call returns once it is
        accepted: ``outcome`` is ``"ran"`` and ``reason`` is `ACCEPTED`.

    Raises
    ------
    ConflictError
        If this app is already taking pictures, or the weather is not safe.
    InvalidArgumentError
        If no target of the plan can be taken.

    Notes
    -----
    The refusals of `package_run.run_observations` apply.
    """
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    reached = None if context.observing_run.is_going else _reach(context)
    if reached is None:
        return package_run.run_observations(context, plan)
    transport, night = reached
    if night.is_active:
        return _go_on(context, transport, night, plan)
    run = package_run.PackageRun(context.butler, context.astrometrics, plan)
    run.check()
    subject = getattr(plan, "target_id", None) or f"Night of {plan.night}"
    with registered_job(job_type=package_run.JOB_TYPE, target_id=subject) as job:
        run.job = job
        reason, notes, outcome = ACCEPTED, [], "ran"
        if not hardware_operations.refresh_safety_assessment(context).permits_observing():
            raise ConflictError("The weather is not safe for observing.")
        state = run.state()
        targets, run.started, left_out = _targets(context, state)
        notes = [f"{key} was left out: it {why}." for key, why in left_out.items()]
        if not state.queue:
            reason, outcome = run.nothing_reason(), "skipped"
        elif not targets:
            raise InvalidArgumentError(" ".join(notes) or "Nothing in this plan can be photographed.")
        else:
            start(context, transport, plan.id, targets)
            context.night_session.reading = None
            context.night_session.dropped = {}
            context.night_session.filter_problems = {}
            for key, why in left_out.items():
                mark_left_out(context, key, why)
        job.mark("completed", 100, progress_total=100, message=reason)
    result = run.result(package_run._summary(context.astrometrics, job.job_id, subject), reason)
    return result.model_copy(update={"outcome": outcome, "reason": reason, "notes": [*notes, *result.notes]})


def pause_night(context: ControlContext) -> None:
    """Pause after the picture being taken, never cutting it.

    Between two pictures it tries for about ten seconds. A stop or a skip
    that comes meanwhile ends the wait.

    With this app's own run, end it after the observation being taken. With
    no night going it does nothing.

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
    ends = context.night_session.ends
    reached = None if context.observing_run.is_going else _reach(context)
    if reached is None or not reached[1].is_active:
        observing_run.pause_run(context)
        return
    transport, night = reached
    paused = (CAPTURE_PAUSE_PLANNED, CAPTURE_PAUSED)
    deadline = time.monotonic() + _PAUSE_RETRY_SECONDS
    while night.is_active and night.capture_status not in paused:
        if context.night_session.ends != ends:
            return
        _send(transport, [ask(CAPTURE, "pause")])
        night = look(transport)
        if not night.is_active or night.capture_status in paused:
            return
        if time.monotonic() >= deadline:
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
    _send(transport, [ask(SCHEDULER, "removeAllJobs")])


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
    if reached is not None and reached[1].is_active:
        context.night_session.ending = True
        try:
            _end(reached[0])
            context.night_session.active = False
            forget_counts(context)
        except (AstrometricsError, OSError, ValueError) as error:
            logger.warning("The night could not be ended: %s", error)
            failure = HardwareError(
                "The night's plan could not be ended, so the telescope may move again. Check it."
            )
        finally:
            context.night_session.ending = False
    observing_run.stop_run(context, park)
    if failure is not None:
        raise failure


def _store_skip(context: ControlContext, target_id: str, job: dict[str, Any]) -> None:
    """Keep with tonight's observations of a target that you skipped it.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the storage.
    target_id : `str`
        The target.
    job : `dict`
        Its job as the telescope reports it, with the frames asked and taken.
    """
    asked, taken = int(job.get("sequenceCount", 0)), int(job.get("completedCount", 0))
    # Pictures taken in a wrong filter do not count.
    counts = (asked, taken) if asked and target_id not in context.night_session.filter_problems else None

    def mark(records: PlanRecords) -> None:
        """Mark the observations in tonight's package."""
        package = records.package_for_night(current_night(datetime.now(UTC)))
        for key in [] if package is None else package.observation_ids:
            item = records.observations.get(key)
            if item is not None and item.target_id == target_id and item.skipped_at is None:
                item.skipped_at = datetime.now(UTC)
                item.skip_counts = counts
                item.revision += 1

    context.butler.change_plan(mark)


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

    Raises
    ------
    ConflictError
        With no current target, or a night this app did not send.
    HardwareError
        If the telescope did not take the new plan. The mount is then parked.

    Notes
    -----
    Raises `PermissionDeniedError` in monitor mode.
    """
    # Refused in monitor mode also with no night, as pause is.
    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    reached = _reach(context)
    if reached is None or not reached[1].is_active:
        return
    for capability in observing_run.RUN_CAPABILITIES:
        hardware_operations.require_authoritative(context, capability)
    transport, night = reached
    context.night_session.ends += 1
    index = current_index(night)
    if index is None:
        raise ConflictError("The telescope is waiting and works on no target now.")
    sequence = sequence_of(night.current or {})
    if plan_files.target_id_of(sequence) is None:
        raise ConflictError("This night was not started from this app, so no target can be skipped.")
    keep = {
        PurePosixPath(sequence_of(job)).name
        for place, job in enumerate(night.jobs)
        if place != index and job.get("state") not in JOB_ENDED
    }
    skipped = str(plan_files.target_id_of(sequence))
    if not keep:
        _store_skip(context, skipped, night.current or {})
        mark_left_out(context, skipped, "was skipped")
        stop_night(context, park=True)
        return
    folder = PurePosixPath(unquote(sequence.removeprefix("file://"))).parent
    schedule = str(folder / plan_files.SCHEDULE_NAME)
    transport.write_files({schedule: plan_files.keep_jobs(transport.read_file(schedule), keep)})
    _store_skip(context, skipped, night.current or {})
    mark_left_out(context, skipped, "was skipped")
    try:
        context.night_session.ending = True
        try:
            _end(transport)
            _load_and_start(transport, schedule, len(keep))
        finally:
            context.night_session.ending = False
    except (AstrometricsError, OSError, ValueError) as error:
        logger.warning("The night could not go on after a skip: %s", error)
        stop_night(context, park=True)
        raise HardwareError(
            "The telescope could not go on with the next target, so the night was ended and parked."
        ) from error
