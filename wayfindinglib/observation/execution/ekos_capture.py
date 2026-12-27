"""Purpose: Take pictures with Ekos's capture tool, outside a night.

Description: The Start Capture button takes some pictures of the target the
telescope points at. Ekos has the camera, so it takes them: the app sends a
sequence with one row and starts it, as for the darks of a night. Nothing
slews or aligns, and guiding stays as it is. Ekos saves the pictures in the
folders of a night's pictures, where the download finds them.

The call returns only after the pictures are found on the telescope computer.
When Ekos gives up, or the link stays lost, it fails and says why. Pictures
already saved stay.

Rows left in the capture tool are replaced, but never while it takes pictures.
The built-in test telescope has no Ekos and exposes by itself
(`observatory.control.imaging_capture`).
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib import FilterType
from astrometricslib.exceptions import (
    AstrometricsError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    NotFoundError,
)
from astrometricslib.jobs import get_current_job, registered_job
from wayfindinglib.drivers.ekos import plan_files
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.observation.execution import ekos_dither
from wayfindinglib.observation.execution.night_darks import (
    darks_of,
)
from wayfindinglib.observation.execution.night_reading import (
    CAPTURE,
    EKOS,
    UNREACHABLE,
    ask,
    is_open,
    look,
    open_guider,
    read_property,
    transport_for,
)
from wayfindinglib.observatory.control import hardware_operations, imaging_capture

if TYPE_CHECKING:
    import threading

    from wayfindinglib.drivers.ekos.dbus_client import DBusTransport
    from wayfindinglib.models.planning.observation import DitherConfig
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["capture"]

logger = logging.getLogger(__name__)

_CLOSED = "Open the observing software on the telescope, then press Start Capture again."
_NOT_CONNECTED = "Connect the equipment in the telescope's software, then press Start Capture again."
_NO_TARGET = "The telescope points at no target of your library. Slew to one first."
_NOT_GUIDING = "Start guiding first, or switch dithering off."

_CONNECTED = 2
"""Ekos's number for devices that are connected."""

_TARGET_RADIUS = 1.0 * u.deg
"""How near a target must be to be the one in the picture: the field is about
1.6 degrees wide."""

_POLL_SECONDS = 1.0

_LINK_SECONDS = 60.0
"""How long the telescope computer may be out of reach during a capture."""

_SAVE_SECONDS = 15.0
"""How long the last picture may take to appear after Ekos says it is done."""

_STALL_SECONDS = 300.0
"""Time without a new picture, on top of its exposure, after which the capture
counts as stuck. Ekos may focus or settle the guider in between."""


def _require_free(context: ControlContext, transport: DBusTransport) -> None:
    """Refuse a capture that Ekos cannot take, or that would disturb it.

    Raises
    ------
    ConflictError
        With what to do first.
    """
    if not is_open(transport):
        raise ConflictError(_CLOSED)
    night = look(transport)
    if not night.ready or transport.run([read_property(EKOS, "indiStatus")])[0].value != _CONNECTED:
        raise ConflictError(_NOT_CONNECTED)
    if night.is_active or darks_of(context, transport, night) is not None:
        raise ConflictError("The telescope is running a night. Stop it before you start a capture.")
    if transport.run([ask(CAPTURE, "getSequenceQueueStatus")])[0].value == "Running":
        raise ConflictError("The telescope is taking pictures already. Stop them first.")


def _target_in_view(context: ControlContext) -> str:
    """Name the library target that the mount points at.

    Returns
    -------
    target_id : `str`
        The nearest one.

    Raises
    ------
    ConflictError
        With none near enough, so that the pictures would have no folder.
    """
    mount = hardware_operations.mount_status(context)
    if mount.ra_deg is None or mount.dec_deg is None:
        raise ConflictError(_NO_TARGET)
    found = context.astrometrics.targets.query(
        near=SkyCoord(mount.ra_deg, mount.dec_deg, unit="deg"),
        radius=_TARGET_RADIUS,
        order_by="separation",
        limit=1,
    )
    if not len(found):
        raise ConflictError(_NO_TARGET)
    return str(found[0].id)


def _wheel_name(context: ControlContext, wanted: FilterType | str | None) -> str | None:
    """Find the filter wheel's own name for a filter.

    Returns
    -------
    name : `str` or `None`
        `None` to leave the wheel where it is.

    Raises
    ------
    NotFoundError
        If the wheel has no such filter.
    """
    if not wanted or wanted is FilterType.NONE:
        return None
    names = hardware_operations.read_filter_names(context) or []
    if isinstance(wanted, FilterType):
        name = hardware_operations.wheel_slot(context, wanted, names)
    else:
        same = (item for item in names if item.casefold() == wanted.casefold())
        name = next(same, None) or hardware_operations.equivalent_filter_name(wanted, names)
    if name is None:
        raise NotFoundError(f"The filter wheel has no filter {wanted}. It has: {', '.join(names) or 'none'}.")
    return name


def _is_guiding(context: ControlContext) -> bool:
    """Say whether the guider guides now.

    Returns
    -------
    is_guiding : `bool`
        `False` also when it cannot be reached.
    """
    session = open_guider(context)
    if session is None:
        return False
    try:
        with session:
            return session.get_app_state() == "Guiding"
    except AstrometricsError, OSError:
        return False


def capture(
    context: ControlContext,
    exposure_s: float,
    count: int = 1,
    filter_name: FilterType | str | None = None,
    dither: DitherConfig | None = None,
    delay_s: float = 0.0,
) -> CaptureResult:
    """Take pictures of the target in view, as a ``capture`` job.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the telescope, the library and the policy.
    exposure_s : `float`
        Length of each exposure, in seconds.
    count : `int`, optional
        Number of exposures.
    filter_name : `FilterType` or `str`, optional
        The filter. `None` leaves the wheel where it is.
    dither : `DitherConfig`, optional
        How far and how often to shift the view between pictures. Needs
        guiding.
    delay_s : `float`, optional
        Pause between exposures, in seconds.

    Returns
    -------
    result : `CaptureResult`
        How many pictures were saved.

    Raises
    ------
    ConflictError
        If Ekos is closed, not connected or busy, no library target is in
        view, or a dither is asked for without guiding.
    ExternalServiceError
        If there is no Ekos to reach.

    Notes
    -----
    Raises what `imaging_capture.check_capture` raises; `NotFoundError`
    without such a filter; and `HardwareError` if Ekos gives up, or fewer
    pictures are found than were asked for.
    """
    imaging_capture.check_capture(context, exposure_s, count, None, dither or False, delay_s)
    transport = transport_for(context)
    if transport is None:
        raise ExternalServiceError(UNREACHABLE, report="status")
    _require_free(context, transport)
    target_id = _target_in_view(context)
    slot = _wheel_name(context, filter_name)
    dithers = dither is not None and dither.enabled and count > 1
    if dithers and not _is_guiding(context):
        raise ConflictError(_NOT_GUIDING)
    camera = context.active_camera()
    if camera is None:
        raise ConflictError("Choose a camera before starting a capture.")
    pictures = context.config.get_remote_pictures_path().rstrip("/")
    send_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}_capture"
    row = plan_files.PlanExposure(
        filter_name=slot,
        exposure_s=exposure_s,
        count=count,
        delay_s=delay_s,
        dither_every=dither.every_n_frames if dithers else -1,
    )
    sequence = plan_files.write_capture(
        row,
        send_id=send_id,
        pictures_path=pictures,
        frame_size_px=(camera.sensor_width_px, camera.sensor_height_px),
    )
    path = str(PurePosixPath(pictures) / ".astrometrics-plans" / "capture.esq")
    memory = context.night_session
    with registered_job(job_type="capture", target_id=target_id):
        stop_flag = context.capture_runs.begin()
        # It also keeps the night's readers from giving the settings back.
        memory.dither_sending = True
        try:
            transport.write_files({path: sequence})
            # With no dithering the row's -1 is enough; no option changes.
            if dithers:
                ekos_dither.apply(
                    context,
                    transport,
                    ekos_dither.guide_pixels(context, dither.pixels),
                    ekos_dither.settle_seconds(context, transport, dither.pixels),
                    every_n_frames=dither.every_n_frames,
                )
            _begin(transport, path, target_id)
            result = CaptureResult(exposure_s=exposure_s, filter_name=slot)
            _watch(transport, stop_flag, result, count, delay_s)
            _count_saved(transport, pictures, send_id, result, count)
            return result
        finally:
            context.capture_runs.end(stop_flag)
            memory.dither_sending, memory.dither_checked = False, False


def _begin(transport: DBusTransport, path: str, target_id: str) -> None:
    """Load the row in place of what the capture tool holds, and start it.

    Raises
    ------
    HardwareError
        If the tool does not take it.
    """
    cleared, loaded = transport.run([
        ask(CAPTURE, "clearSequenceQueue"),
        ask(CAPTURE, "loadSequenceQueue", "ssbs", path, "", "true", target_id),
    ])
    if not cleared.ok or loaded.value is not True:
        raise HardwareError("The telescope's software did not take the capture.")
    if not transport.run([ask(CAPTURE, "start", "s", "")])[0].ok:
        raise HardwareError("The telescope's software did not start the capture.")


def _why_it_ended(transport: DBusTransport) -> str:
    """Read the last thing the capture tool wrote.

    Returns
    -------
    text : `str`
        A sentence, or an empty string.
    """
    lines = transport.run([read_property(CAPTURE, "logText")])[0].value
    if not isinstance(lines, list) or not lines:
        return ""
    # Newest first, each with its time before a space.
    _, _, text = str(lines[0]).partition(" ")
    return f" It says: {text.strip()}"


def _watch(
    transport: DBusTransport, stop_flag: threading.Event, result: CaptureResult, count: int, delay_s: float
) -> None:
    """Follow the capture until Ekos is done, or you stop it.

    Raises
    ------
    HardwareError
        If Ekos gives up, hangs, or stays out of reach.
    """
    job = get_current_job()
    reached = moved = time.monotonic()
    longest_wait = result.exposure_s + delay_s + _STALL_SECONDS
    while True:
        if stop_flag.wait(_POLL_SECONDS):
            result.stopped = True
            _give_up(transport)
            return
        now = time.monotonic()
        try:
            status, progress = transport.run([
                ask(CAPTURE, "getSequenceQueueStatus"),
                ask(CAPTURE, "getJobImageProgress", "i", "0"),
            ])
        except (ExternalServiceError, OSError) as error:
            if now - reached > _LINK_SECONDS:
                raise HardwareError(
                    "The telescope computer is out of reach, so the app cannot follow the capture. The "
                    "telescope goes on with it, and its pictures download later."
                ) from error
            continue
        if not status.ok:
            raise HardwareError("The telescope's software closed during the capture.")
        reached = now
        taken = progress.value if isinstance(progress.value, int) else 0
        if taken > result.frames_captured:
            result.frames_captured, moved = taken, now
        if job is not None:
            place = min(result.frames_captured + 1, count)
            job.stage(int(result.frames_captured / count * 100), f"Capturing frame {place}/{count}")
        if status.value == "Complete":
            return
        if status.value in ("Error", "Aborted", "Invalid") or now - moved > longest_wait:
            why = _why_it_ended(transport)
            _give_up(transport)
            raise HardwareError(
                f"The telescope stopped the capture after {result.frames_captured} of {count} pictures.{why}"
            )


def _give_up(transport: DBusTransport) -> None:
    """End the capture in Ekos, and take its row out so that it stays ended."""
    try:
        transport.run([ask(CAPTURE, "abort", "s", ""), ask(CAPTURE, "clearSequenceQueue")])
    except (AstrometricsError, OSError) as error:
        logger.warning("The capture could not be ended in Ekos: %s", error)


def _count_saved(
    transport: DBusTransport, pictures: str, send_id: str, result: CaptureResult, count: int
) -> None:
    """Count the pictures on the telescope computer. Only those count.

    Raises
    ------
    HardwareError
        If pictures are missing after a capture that was not stopped.
    """
    wanted = result.frames_captured if result.stopped else count
    deadline = time.monotonic() + _SAVE_SECONDS
    while True:
        saved = transport.count_pictures(pictures, send_id)
        if saved >= wanted or time.monotonic() >= deadline:
            break
        time.sleep(_POLL_SECONDS)
    result.frames_captured = min(saved, count)
    if result.stopped:
        imaging_capture.finish_stopped(result)
    elif saved < count:
        raise HardwareError(
            f"Only {saved} of {count} pictures were saved on the telescope computer. Check its disk."
        )
