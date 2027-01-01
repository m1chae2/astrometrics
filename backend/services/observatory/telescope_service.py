"""High-level telescope control operations.

TelescopeService manages high-level astronomical telescope control
operations, delegating all core hardware interaction and observation
state logic directly to the wayfindinglib domain high-level interface.
It adapts the library to the RPC replies the screens read: the library's
device actions return nothing and raise when they fail, so each command
here answers `True` once it was accepted; the mount position comes in
degrees and is written here as the text the status shows.
"""

import copy
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any, cast

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib import FrameRecord, Target
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from backend.rpc_answers import ObserverLocation, TelescopeStatus
from backend.services.coordinate_text import (
    format_angle,
    format_declination,
    format_right_ascension,
    parse_coordinate_text,
)
from backend.services.observatory.axis_stop_watch import AxisStopWatch
from backend.services.observatory.device_loss_watch import DeviceLossWatch, is_off_equipment
from backend.services.observatory.guider_alerts import guider_alerts
from backend.services.observatory.guiding_judgment import (
    GuideArrival,
    judge_live,
    main_pixel_limit_arcsec,
)
from backend.services.observatory.guiding_loss_watch import GuidingLossWatch
from backend.services.observatory.guiding_service import guiding_start_refusal
from backend.services.observatory.mount_stop_watch import MountStopWatch, mount_command_in_request
from backend.services.observatory.session_rules import CALIBRATION_NAME, connects_device
from backend.services.observatory.telescope_warnings import TelescopeWarnings
from backend.services.subject_resolver import find_camera

logger = logging.getLogger(__name__)

# Job states that mean the job is still running.
_RUNNING_JOB_STATES = ("started", "running")


ONLINE_POLL_SECONDS = 2.0
"""Seconds between telescope polls while the telescope answers.

The status chip and the guiding and alignment plots read this poll, so 2 s
keeps them close to live.
"""

OFFLINE_POLL_SECONDS = 10.0
"""Seconds between telescope polls while the telescope does not answer.

Measured 2026-12-11 with the observatory computer off: one offline
`TelescopeService.get_status` takes 3 ms to 1.2 s (the name lookup of the
observatory computer waits up to 1 s), 0.6 s on average. Polling every 2 s
kept the app busy about 30% of the time on a poll that cannot succeed.
Every 10 s that falls to about 6%. A telescope that comes back shows in the
status chip within 10 s, which is the same wait as the driver's own offline
recheck (10 s), so a shorter poll would not find it sooner.
"""


class _LibraryFocus:
    """Every call to the library about autofocus, in one place."""

    def __init__(self, wayfinder: Any) -> None:
        """Keep the Wayfinder whose observatory does the work."""
        self._wayfinder = wayfinder

    def refocus(self) -> None:
        """Focus now, and return when the telescope has finished."""
        self._wayfinder.observatory.imaging.refocus()

    @staticmethod
    def temperature_change_c(imaging: Any) -> float | None:
        """Read the focuser temperature now minus the one at the last focus.

        Parameters
        ----------
        imaging : `object`
            The ``imaging`` part of the observatory's status.

        Returns
        -------
        change_c : `float` or `None`
            In degrees Celsius, or `None` when unknown.
        """
        change = getattr(imaging, "temperature_change_since_focus_c", None)
        return float(change) if isinstance(change, int | float) else None


def _short_filter(name: str | None) -> str | None:
    """Give the one short name of a filter, whatever the wheel calls it.

    Returns
    -------
    name : `str` or `None`
        Such as ``"L"`` or ``"SPEC"``; `name` itself for a filter the library
        does not know.
    """
    if not name:
        return name
    try:
        return str(FrameRecord(path="", capture={"filter": name}).capture.filter.name)
    except ValueError:
        return name


_REFOCUS_LIMITS_KEPT_S = 600.0
"""How long the refocus limits are kept: they change only with a night's
data, and the status is read every few seconds."""


class TelescopeService:
    """Service responsible for telescope control and telemetry.

    Acts as the gateway to hardware devices via the Wayfinder
    high-level interface.
    """

    def __init__(
        self,
        guiding_service: Any = None,
        target_service: Any = None,
        wayfinder: Any = None,
        astrometrics_service: Any = None,
        alignment_service: Any = None,
        auto_download_service: Any = None,
    ) -> None:
        """Initialize the service and Wayfinder high-level interface.

        Parameters
        ----------
        guiding_service : `Any`, optional
            Service for managing guide camera loops.
        target_service : `Any`, optional
            Service for looking up targets in the library.
        wayfinder : `Any`, optional
            The Wayfinder high-level interface facade.
        astrometrics_service : `Any`, optional
            Service tracking cross-component state updates.
        alignment_service : `Any`, optional
            Service running plate-solving loops.
        auto_download_service : `Any`, optional
            Told each camera status so it can copy finished frames into the
            library. None turns that feature off.
        """
        if wayfinder is None:
            from wayfindinglib import Wayfinder

            self.wayfinder = Wayfinder()
        else:
            self.wayfinder = wayfinder

        self._guiding_service = guiding_service
        self._target_service = target_service
        self._astrometrics_service = astrometrics_service
        self._alignment_service = alignment_service
        self._auto_download_service = auto_download_service
        self._sync_service: Any = None
        self._job_service: Any = None
        self._status_unavailable_logged = False
        # When the refocus limits were read, and what they were.
        self._refocus_limits: tuple[float, dict[str, float]] | None = None
        self._refocus_limits_reading = threading.Lock()
        # The last answer of `get_status`, when it was made, and whether the
        # telescope answered. `poll_interval_seconds` and
        # `get_recent_status` read them from other threads.
        self._last_status: dict[str, Any] | None = None
        self._last_status_at = 0.0
        self._telescope_offline = False
        # Fed by `poll` with statuses and by the RPC dispatch with commands.
        self._stop_watch = MountStopWatch()
        # Fed by `poll` only.
        self._guiding_watch = GuidingLossWatch(limit=self._guiding_far_off_limit)
        self._axis_watch = AxisStopWatch()
        self._guide_arrival = GuideArrival()
        self._telescope_warnings = TelescopeWarnings(
            lambda: self.wayfinder.observatory.get_status(parts=["remote"]).remote.clock_difference_s
        )
        self._session_step: Callable[[], str | None] | None = None
        self._waits_for_time: Callable[[], bool] = lambda: False
        self._reads_unasked_park: Callable[[], bool] = lambda: False
        self._filter_alerts: Callable[[], list[dict[str, str]]] = list
        # What the guider warned about at the last reading of the status.
        self._guider_warnings: list[dict[str, Any]] = []
        # Fed by `poll` with statuses and by the RPC dispatch with commands.
        self._device_watch = DeviceLossWatch(camera_role=self._camera_role)
        self._night_phase: Callable[[], str | None] = lambda: None
        # What to show while the devices are connected after a switch-on.
        self._connection_notes: Callable[[], dict[str, Any]] = dict
        # False until the poll has reached the telescope once. Until then
        # the alerts are unknown, not empty.
        self._alerts_known = False
        self._download_folder: Callable[[], str | None] = lambda: None
        self._camera_says_calibration = False
        # The calibration folder the last pictures went to.
        self._calibration_folder = "Dark"

    def set_filter_alerts(self, filter_alerts: Callable[[], list[dict[str, str]]]) -> None:
        """Add the alerts about the filter to those the poll publishes.

        Parameters
        ----------
        filter_alerts : callable
            Gives the alerts raised now (`WrongFilterWatch.alerts`).
        """
        self._filter_alerts = filter_alerts

    def set_night_phase(self, night_phase: Callable[[], str | None]) -> None:
        """Attach what says where a session stands.

        Parameters
        ----------
        night_phase : callable
            Gives the phase (`TargetImagingExecutor.night_phase`), or `None`
            without a session. It must not wait for the telescope.
        """
        self._night_phase = night_phase

    def set_connection_notes(self, connection_notes: Callable[[], dict[str, Any]]) -> None:
        """Add the words about the connection to the status.

        Parameters
        ----------
        connection_notes : callable
            Gives them (`AutoConnectService.notes`). It must not wait for the
            telescope.
        """
        self._connection_notes = connection_notes

    def set_download_folder(self, download_folder: Callable[[], str | None]) -> None:
        """Say which folder a finished frame belongs to, when not the target's.

        Parameters
        ----------
        download_folder : callable
            Gives the folder, such as ``"Dark"`` while a session takes its
            calibration frames, or `None` for the target's own.
        """
        self._download_folder = download_folder

    def set_session_step(self, session_step: Callable[[], str | None]) -> None:
        """Attach what says which step a running session is at.

        Parameters
        ----------
        session_step : callable
            Gives the step, or `None` without a session. It must not wait for
            the telescope.
        """
        self._session_step = session_step

    def set_mount_excuses(
        self, waits_for_time: Callable[[], bool], reads_unasked_park: Callable[[], bool]
    ) -> None:
        """Attach what the watch on tracking must know of a session.

        Parameters
        ----------
        waits_for_time : callable
            Says whether it waits for a set time
            (`TargetImagingExecutor.waits_for_time`).
        reads_unasked_park : callable
            Says whether it reads "parking" with no end under way
            (`TargetImagingExecutor.reads_unasked_park`). Neither must wait
            for the telescope.
        """
        self._waits_for_time = waits_for_time
        self._reads_unasked_park = reads_unasked_park

    def set_auto_download_service(self, auto_download_service: Any) -> None:
        """Attach the service that copies finished frames into the library.

        The container builds it after this service, because it needs the
        sync service, so it is attached here afterward.

        Parameters
        ----------
        auto_download_service : `Any`
            Told each camera status. None turns the feature off.
        """
        self._auto_download_service = auto_download_service

    def set_frame_copy_sources(self, sync_service: Any, job_service: Any) -> None:
        """Attach what the status needs to report the copy of new frames.

        The container builds the sync service after this service, so both
        are attached here afterward.

        Parameters
        ----------
        sync_service : `Any`
            Says whether a target's frames are being copied right now.
        job_service : `Any`
            Lists a target's jobs, so the measuring progress can be read.
        """
        self._sync_service = sync_service
        self._job_service = job_service

    def _guiding_far_off_limit(self) -> float | None:
        """Read the guiding error that is an event and not noise.

        Returns
        -------
        limit : `float` or `None`
            Arcseconds, from the equipment's own limits, or `None` when they
            cannot be read.
        """
        try:
            limits = self.wayfinder.observatory.performance.get_limits()
        except AstrometricsError as error:
            logger.debug("The guiding limit is not known: %s", error)
            return None
        return None if limits is None else limits.guide_excursion_arcsec

    def _read_devices(self) -> dict[str, dict[str, Any]] | None:
        """Read the settings of every device the telescope computer offers.

        Returns
        -------
        devices : `dict` or `None`
            Device name to its INDI settings, or `None` when they cannot be
            read.
        """
        try:
            devices = self.wayfinder.observatory.get_status(parts=["device_properties"]).device_properties
        except (AstrometricsError, OSError, RuntimeError) as error:
            logger.debug("The devices could not be read: %s", error)
            return None
        return devices if isinstance(devices, dict) else None

    def is_reconnect(self, method: str, params: dict[str, Any]) -> bool:
        """Say whether a request connects a piece of equipment that is off now.

        A session lets this one command through. The device is read at this
        moment, so a Connect of a connected device stays refused.

        Parameters
        ----------
        method : `str`
            The RPC method about to run.
        params : `dict`
            Its parameters.

        Returns
        -------
        is_reconnect : `bool`
            `False` also when the device cannot be read.
        """
        device = connects_device(method, params)
        if device is None:
            return False
        devices = self._read_devices()
        return devices is not None and is_off_equipment(devices.get(device) or {})

    def _camera_role(self, device_name: str) -> tuple[str, bool]:
        """Say which camera of the equipment in use a device is.

        Parameters
        ----------
        device_name : `str`
            The camera's name on the telescope computer.

        Returns
        -------
        words : `str`
            ``"guide camera"``, ``"main camera"``, or ``"camera"`` with the
            device's name when it is neither.
        guides : `bool`
            Whether it is the camera that guides.
        """
        guide = main = named = None
        try:
            equipment = self.wayfinder.observatory.get_status(parts=["equipment"]).equipment
            guide, main = equipment.guide_camera, equipment.camera
            named = find_camera(self.wayfinder.astrometrics, device_name)
        except (AstrometricsError, sqlite3.Error, OSError, RuntimeError) as error:
            logger.debug("Could not tell which camera %s is: %s", device_name, error)
        if named is not None and guide is not None and named.name == guide.name:
            return "guide camera", True
        if named is not None and main is not None and named.name == main.name:
            # Without a guide camera, the main camera guides.
            return "main camera", guide is None
        if "guide" in device_name.casefold():
            return "guide camera", True
        return f"camera {device_name}", False

    def get_frame_copy_status(self, target_name: str | None) -> dict[str, Any]:
        """Say whether new frames of the target are being copied and measured.

        This runs about every 2 seconds, so it does nothing but one set
        lookup when no copy is running. The job list is read only while a
        copy runs.

        Parameters
        ----------
        target_name : `str` or `None`
            The target the telescope points at.

        Returns
        -------
        status : `dict` [`str`, `Any`]
            ``active`` (a copy of this target's frames is running),
            ``target_id``, and ``measured`` and ``total`` (the frames measured
            so far and the frames to measure). Both are `None` while the
            files copy. Once the measuring job runs, ``measured`` is a number
            (0 until the job reports progress) and ``total`` is the frame
            count if the job has said it, else `None`.
        """
        status: dict[str, Any] = {"active": False, "target_id": target_name, "measured": None, "total": None}
        if not target_name or self._sync_service is None:
            return status
        try:
            if not self._sync_service.is_syncing(target_name):
                return status
            status["active"] = True
            if self._job_service is None:
                return status
            jobs = self._job_service.get_jobs_for_target(target_name, job_type="quality", limit=3)
            for job in jobs:
                if job.status not in _RUNNING_JOB_STATES:
                    continue
                # A running measuring job means the copy is done. The job
                # stores its frame counts as progress only after a frame
                # finishes. Until then its progress is 0 (its total is still
                # the placeholder 100), so report 0 and no total.
                reported = (job.progress_current or 0) > 0
                status["measured"] = int(job.progress_current) if reported else 0
                status["total"] = int(job.progress_total) if reported else None
                break
        except Exception:  # a status detail must never break the telescope poll
            logger.debug("Could not read the frame copy status of %s", target_name, exc_info=True)
        return status

    @property
    def poll_interval_seconds(self) -> float:
        """Seconds the background loop waits between telescope polls now.

        Returns
        -------
        interval : `float`
            `OFFLINE_POLL_SECONDS` while the last poll found the telescope
            offline, otherwise `ONLINE_POLL_SECONDS`.
        """
        return OFFLINE_POLL_SECONDS if self._telescope_offline else ONLINE_POLL_SECONDS

    def get_last_status(self) -> dict[str, Any] | None:
        """Give the last polled status without asking the telescope.

        Returns
        -------
        result : `dict` or `None`
            A copy of the last answer of `get_status`, or `None` before the
            first poll.
        """
        return copy.deepcopy(self._last_status)

    def note_request(self, method: str, params: dict[str, Any]) -> None:
        """Note an RPC request that commands the mount or a device.

        A stop of tracking that follows is then not reported as one nobody
        asked for, nor a disconnect as a device that dropped out.

        Parameters
        ----------
        method : `str`
            The RPC method about to run.
        params : `dict`
            Its parameters.
        """
        may_stop = mount_command_in_request(method, params)
        if may_stop is not None:
            self._stop_watch.note_command(may_stop)
        self._device_watch.note_command(method, params)

    def get_unasked_stop(self) -> dict[str, Any] | None:
        """Say whether the mount stopped tracking although nobody asked.

        It reads what `poll` saw, never the telescope.

        Returns
        -------
        stop : `dict` or `None`
            As from `MountStopWatch.current`.
        """
        try:
            return self._stop_watch.current()
        except Exception:  # a status detail must never break the phone's feed
            logger.debug("Could not check for a stop of the mount", exc_info=True)
            return None

    def get_recent_status(self) -> TelescopeStatus:
        """Return the last polled status when it is fresh, else poll now.

        The background loop already polls the telescope. The desktop shell
        asks for the status every 5 s as well, so this reuses the loop's
        answer while it is younger than `poll_interval_seconds`. The answer
        has the same fields as `get_status`.

        Returns
        -------
        result : `dict`
            The telescope status, as from `get_status`.
        """
        last_status = self._last_status
        if last_status is not None and time.monotonic() - self._last_status_at < self.poll_interval_seconds:
            # A command since the poll may have answered the stop.
            recent = cast("TelescopeStatus", copy.deepcopy(last_status))
            recent["unasked_stop"] = self.get_unasked_stop()
            return recent
        return self.get_status()

    def poll(self) -> dict[str, Any]:
        """Do one round of the background loop.

        Only the background loop calls this. It reads the status, looks for a
        stop nobody asked for, for lost guiding and for equipment that dropped
        out, and tells the automatic download about the camera, which may start
        a copy of new frames.

        Returns
        -------
        result : `dict`
            The telescope status, as from `get_status`.
        """
        data = self.get_status()
        try:
            self._stop_watch.observe(data)
        except Exception:  # a status detail must never break the telescope poll
            logger.debug("Could not check for a stop of the mount", exc_info=True)
        stop = self.get_unasked_stop()
        if stop != data.get("unasked_stop"):
            data["unasked_stop"] = stop
            if self._last_status is not None:
                self._last_status["unasked_stop"] = stop
            if self._astrometrics_service:
                self._astrometrics_service.update_telescope_state({"unasked_stop": stop})
        try:
            step = self._session_step() if self._session_step is not None else None
            self._guiding_watch.observe(data, step)
            self._axis_watch.observe(data)
            if data.get("connection_status") != "Disconnected":
                self._alerts_known = True
            phase = self._night_phase()
            try:
                self._device_watch.observe(data, phase, self._read_devices)
                self._device_watch.tell_as_guiding_lost(self._guiding_watch.camera_lost)
            except Exception:  # the other alerts are published all the same
                logger.debug("Could not check for lost equipment", exc_info=True)
            lost = self._device_watch.alerts()
            self._telescope_warnings.look()
            is_calibration = self._download_folder() is not None
            warned = self._telescope_warnings.alerts(
                data,
                takes_the_sky=phase == "running" and step == "imaging" and not is_calibration,
                # A night that only reads "parking" still asks for tracking.
                phase="running" if self._reads_unasked_park() else phase,
                # Calibration, and a wait for a set time, ask nothing of the
                # mount.
                step=None if is_calibration or self._waits_for_time() else step,
                is_told=self._axis_watch.is_stopped(),
                is_lost=self._device_watch.is_mount_lost(),
            )
            # A device seen dropping out is told, also without the mount, and
            # so is a wrong clock, which keeps the mount from connecting.
            self._alerts_known = self._alerts_known or bool(lost) or bool(warned)
            if self._alerts_known and self._astrometrics_service:
                # A camera told as "Guiding lost" stands for that alert.
                told = {alert["id"] for alert in lost}
                guiding = [alert for alert in self._guiding_watch.alerts() if alert["id"] not in told]
                # Without its mount nothing guides: the mount is the trouble.
                if self._device_watch.is_mount_lost():
                    guiding = []
                # A standing axis is one trouble with the guiding it upsets.
                guiding = self._axis_watch.instead_of(guiding)
                raised = guiding + self._filter_alerts() + lost + warned
                lost_soon_told = self._device_watch.guider_losses()
                raised += guider_alerts(
                    [
                        item
                        for item in self._guider_warnings
                        if item["code"] not in lost_soon_told and not self._axis_watch.is_told(item)
                    ],
                    others=raised,
                    phase=phase,
                    guiding_state=data.get("guiding_state"),
                )
                self._astrometrics_service.update_alerts(raised)
        except Exception:  # a status detail must never break the telescope poll
            logger.debug("Could not check for lost guiding", exc_info=True)
        if self._auto_download_service:
            folder = self._download_folder()
            if folder:
                self._calibration_folder = folder
            folder = folder or data.get("target_name")
            if not folder and self._camera_says_calibration:
                # The last frame can end after the session has.
                folder = self._calibration_folder
            self._auto_download_service.on_camera_status(data.get("camera_status"), folder)
            if data.get("connection_status") not in (None, "Disconnected"):
                self._auto_download_service.on_computer_reached()
        return data

    def get_status(self) -> dict[str, Any]:
        """Retrieve current telescope status. A read.

        Includes RA/DEC, connection state, environmental sensors (if
        available), and Guiding History. It switches no device on, sends no
        command and stores nothing.

        Returns
        -------
        result : `dict`
            Current telescope status fields, including a fallback
            payload if the hardware query fails.
        """
        import logging

        logger = logging.getLogger(__name__)
        is_capturing = False
        try:
            status = self.wayfinder.observatory.get_status(parts=["mount", "imaging"])
            mount, imaging = status.mount, status.imaging
            is_capturing = bool(getattr(imaging, "capture_running", False))
            data = mount.model_dump(
                exclude={"ra_deg", "dec_deg", "altitude_deg", "azimuth_deg", "last_alignment_at"},
            )
            data.update({
                "ra": format_right_ascension(mount.ra_deg),
                "dec": format_declination(mount.dec_deg),
                "altitude": format_angle(mount.altitude_deg),
                "azimuth": format_angle(mount.azimuth_deg),
            })
            data.update({
                "camera_status": imaging.camera_status,
                "filter": _short_filter(imaging.current_filter),
                "focuser_position": imaging.focuser_position,
                "camera_temperature": imaging.camera_temperature,
                "temperature_change_since_focus_c": _LibraryFocus.temperature_change_c(imaging),
                "refocus_limit_c": self._refocus_limit_c(imaging.current_filter),
            })
            if self._alignment_service:
                self._alignment_service.note_last_alignment(mount.last_alignment_at)
            if self._status_unavailable_logged:
                self._status_unavailable_logged = False
                logger.info("The telescope status is available again.")
            self._telescope_offline = data.get("connection_status") == "Disconnected"
        except (AstrometricsError, OSError, RuntimeError) as e:
            self._telescope_offline = True
            # An offline telescope is a status, not an error: say so once per
            # change, not on every two-second poll.
            if not self._status_unavailable_logged:
                self._status_unavailable_logged = True
                logger.info("The telescope status is unavailable (telescope may be offline): %s", e)
            data = {
                "ra": "00 00 00",
                "dec": "+00 00 00",
                "altitude": "0.0",
                "azimuth": "0.0",
                "tracking_status": "Idle",
                "connection_status": "Disconnected",
                "temperature": "0.0",
                "humidity": "0.0",
                "filter": None,
                "focuser_position": 0,
                "temperature_change_since_focus_c": None,
                "refocus_limit_c": None,
            }

        guider_warnings: list[dict[str, Any]] = []
        if data.get("connection_status") == "Disconnected":
            # The last samples of the night are not the guiding going on now.
            data["guiding_history"] = []
            data["guiding_state"] = None
        elif self._guiding_service:
            try:
                guiding = self._guiding_service.get_status()
                data["guiding_history"] = self._guide_arrival.on_this_clock(guiding.get("history", []))
                data["guiding_state"] = guiding.get("state")
                guider_warnings = guiding.get("warnings") or []
            except AstrometricsError as e:
                logger.debug("Failed to read the guiding status: %s", e)
                data["guiding_history"] = []
                data["guiding_state"] = None
        self._guider_warnings = guider_warnings

        data.update(
            judge_live(
                data.get("guiding_history") or [],
                main_pixel_limit_arcsec(self.wayfinder.astrometrics),
                state=data.get("guiding_state"),
            ).model_dump()
        )

        # Inject real alignment attempt history if service is available
        if self._alignment_service:
            data.update(self._alignment_service.get_attempts())
            data["alignment_active"] = self._alignment_service.is_active()
        data["guiding_start_refusal"] = guiding_start_refusal(data, is_capturing)

        # Resolve active celestial target: prioritize target name reported
        # by driver (e.g. from camera FITS_HEADER / OBJECT or mount metadata),
        # then fall back to coordinate matching against catalog targets.
        target_name = data.get("target_name")
        # The camera keeps the last picture's object name. After calibration it
        # says "Calibration" ("Darks" from an earlier version), no target.
        names = (CALIBRATION_NAME.casefold(), "darks")
        self._camera_says_calibration = str(target_name or "").casefold() in names
        if self._camera_says_calibration:
            target_name = None
            data.pop("target_name", None)
        if target_name and self._position_disagrees(target_name, data.get("ra"), data.get("dec")):
            target_name = None
            data.pop("target_name", None)
        # While the session takes calibration, the telescope is on no target.
        if self._download_folder() is not None:
            target_name = None
        elif not target_name:
            target_name = self._infer_target_at_coordinates(data.get("ra"), data.get("dec"))
        # Always sent, so that an app never keeps the name of the last target.
        data["target_name"] = target_name or None

        data["frame_copy"] = self.get_frame_copy_status(target_name)
        data["unasked_stop"] = self.get_unasked_stop()
        data.update(self._connection_notes())

        if self._astrometrics_service:
            self._astrometrics_service.update_telescope_state(data)

        self._last_status = copy.deepcopy(data)
        self._last_status_at = time.monotonic()
        return data

    def _position_disagrees(self, name: str, ra_str: str | None, dec_str: str | None) -> bool:
        """Say whether a library target is far from where the mount points.

        A name another program gave can be left over from the object before.
        Where the name and the position disagree, the position decides.

        Returns
        -------
        `bool`
            `True` only when the name is a library target with a position and
            the mount is more than 2 degrees from it. A name that cannot be
            checked is kept.
        """
        if not ra_str or not dec_str or ra_str in ("-", "Unknown", "00 00 00") or not self._target_service:
            return False
        try:
            targets = self._target_service.astrometrics.targets
            here = SkyCoord(
                parse_coordinate_text(ra_str, is_right_ascension=True),
                parse_coordinate_text(dec_str, is_right_ascension=False),
                unit="deg",
            )
            target = targets.get(name)
            if target is None or target.sky is None:
                return False
            return bool(here.separation(target.sky) > 2.0 * u.deg)
        except (AstrometricsError, sqlite3.Error, AttributeError, TypeError, ValueError) as exc:
            logger.debug("Could not check the target name %s: %s", name, exc)
            return False

    def _infer_target_at_coordinates(self, ra_str: str | None, dec_str: str | None) -> str | None:
        """Infer target identity by matching coordinates against catalog.

        Parameters
        ----------
        ra_str : `str` | `None`
            Current Right Ascension coordinate string.
        dec_str : `str` | `None`
            Current Declination coordinate string.

        Returns
        -------
        `str` | `None`
            The matched target's id (not its common name: remote folders, the
            library and jobs are all keyed by id), or None if coordinates are
            missing or no target is within 1 degree separation.
        """
        if not ra_str or not dec_str or ra_str in ("-", "Unknown", "00 00 00") or not self._target_service:
            return None

        try:
            nearest = self._target_service.astrometrics.targets.query(
                near=SkyCoord(
                    parse_coordinate_text(ra_str, is_right_ascension=True),
                    parse_coordinate_text(dec_str, is_right_ascension=False),
                    unit="deg",
                ),
                radius=1.0 * u.deg,  # 1 degree tolerance for sensor FOV match
                order_by="separation",
                limit=1,
            )
        except (AstrometricsError, sqlite3.Error) as exc:
            logger.debug("Target inference failed: %s", exc)
            return None
        return nearest[0].id if len(nearest) else None

    def slew_coordinates(self, ra: float, dec: float, solar_filter_attached: bool = False) -> bool:
        """Command the telescope to slew to the specified coordinates.

        Parameters
        ----------
        ra : `float`
            Right ascension in hours, as the UI sends it.
        dec : `float`
            Declination in degrees.
        solar_filter_attached : `bool`, optional
            Whether the user confirmed the solar filter for this slew. Near
            the Sun a slew without it is refused, and the error's details say
            ``confirm: solar_filter``.

        Returns
        -------
        result : `bool`
            `True` if the slew command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the slew command.
        """
        try:
            position = SkyCoord(float(ra) * u.hourangle, float(dec) * u.deg)
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e
        self.wayfinder.observatory.mount.slew(position, solar_filter_attached=solar_filter_attached)
        return True

    def slew_target(self, target_id: str, solar_filter_attached: bool = False) -> bool:
        """Resolve a target name from the library and slew to it.

        The Sun, the Moon and the planets need not be in the library.

        Parameters
        ----------
        target_id : `str`
            The target's name.
        solar_filter_attached : `bool`, optional
            As for `slew_coordinates`.

        Returns
        -------
        result : `bool`
            `True` if the slew command succeeded.

        Raises
        ------
        InvalidArgumentError
            If ``target_id`` is empty.
        NotFoundError
            If no library target has that name, and it is no body of the
            solar system.
        """
        if not target_id or not target_id.strip():
            raise InvalidArgumentError("target_id must not be empty")
        mount = self.wayfinder.observatory.mount
        target = self.wayfinder.astrometrics.targets.get(target_id)
        if target is not None:
            mount.slew(target, solar_filter_attached=solar_filter_attached)
            return True
        try:
            # The library works out where the Sun, the Moon or a planet is.
            mount.slew(Target(id=target_id), solar_filter_attached=solar_filter_attached)
        except InvalidArgumentError as error:
            raise NotFoundError(
                f"Target '{target_id}' not found in library", details={"target": target_id}
            ) from error
        return True

    def park_telescope(self) -> bool:
        """Command the telescope to park via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the park command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the park command.
        """
        try:
            self.wayfinder.observatory.mount.park()
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def unpark_telescope(self) -> bool:
        """Command the telescope to unpark via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the unpark command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the unpark command.
        """
        try:
            self.wayfinder.observatory.mount.unpark()
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def set_tracking(self, enabled: bool) -> bool:
        """Set tracking state via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the tracking command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the tracking command.
        """
        try:
            self.wayfinder.observatory.mount.set_tracking(enabled)
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def manual_move(self, direction: str, start: bool = True) -> bool:
        """Start or stop manual movement via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the movement command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the movement command.
        """
        try:
            self.wayfinder.observatory.mount.move(direction, start=start)
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def abort_motion(self) -> bool:
        """Abort all telescope mount motion immediately via astrometrics.

        Returns
        -------
        result : `bool`
            `True` once the stop was accepted. It also ends a centering run.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects an argument of the abort command.
        """
        try:
            if self._alignment_service is not None and self._alignment_service.is_active() is True:
                # Also ends a centering run that is only just starting.
                self._alignment_service.cancel_alignment()
            else:
                self.wayfinder.observatory.mount.stop()
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def set_slew_rate(self, rate_index: int) -> bool:
        """Set slew rate (0-3) via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the slew rate command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects the slew rate.
        """
        try:
            self.wayfinder.observatory.mount.set_slew_rate(rate_index)
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def focus_move(self, steps: int) -> bool:
        """Move focuser via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` if the focuser move command succeeded.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects the number of steps.
        """
        try:
            self.wayfinder.observatory.imaging.move_focuser(steps)
            return True
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def refocus(self) -> bool:
        """Have the telescope focus now. A running session allows this.

        Returns
        -------
        result : `bool`
            `True` once the telescope has focused.
        """
        _LibraryFocus(self.wayfinder).refocus()
        return True

    def warm_camera(self) -> bool:
        """Warm the camera slowly, then switch its cooler off.

        Returns
        -------
        result : `bool`
            `True` once the warm-up has started. It goes on after the answer.
        """
        self.wayfinder.observatory.imaging.warm_camera()
        return True

    def get_focuser_position(self) -> int:
        """Get current focuser position via the high-level interface.

        Returns
        -------
        result : `int`
            Current focuser step position.

        Raises
        ------
        InvalidArgumentError
            If the hardware driver rejects the query.
        """
        try:
            return self.wayfinder.observatory.get_status(parts=["imaging"]).imaging.focuser_position
        except ValueError as e:
            raise InvalidArgumentError(str(e)) from e

    def set_filter(self, filter: str) -> bool:
        """Set the active filter on the filterwheel.

        Resolves requested filter names using. fuzzy matching rules in the
        Astrometrics library.

        Returns
        -------
        result : `bool`
            `True` if the filter change command succeeded.

        Raises
        ------
        InvalidArgumentError
            If ``filter`` is empty. A name the filter wheel does not
            know is refused by `observatory.imaging.set_filter` with
            `NotFoundError`.
        """
        if not filter or not filter.strip():
            raise InvalidArgumentError("filter must not be empty")

        self.wayfinder.observatory.imaging.set_filter(filter)
        return True

    def _refocus_limit_c(self, filter_name: str | None) -> float | None:
        """Give the refocus limit of the filter in use.

        Parameters
        ----------
        filter_name : `str` or `None`
            The filter wheel's name for it.

        Returns
        -------
        change_c : `float` or `None`
            In degrees C; `None` when the filter or its limit is not known,
            or not yet: the limits are worked out in the background.
        """
        if not filter_name:
            return None
        kept = self._refocus_limits
        if kept is None or time.monotonic() - kept[0] > _REFOCUS_LIMITS_KEPT_S:
            self._read_refocus_limits()
        if kept is None:
            return None
        try:
            name = FrameRecord(path="", capture={"filter": filter_name}).capture.filter.value
        except ValueError:
            return None
        return kept[1].get(name)

    def _read_refocus_limits(self) -> None:
        """Read the refocus limits on a thread of their own, once at a time.

        They come from every night, which takes seconds after each measured
        frame. The status must not wait for that.
        """
        if not self._refocus_limits_reading.acquire(blocking=False):
            return

        def read() -> None:
            """Read and keep; the top of a background thread."""
            try:
                limits = self.wayfinder.observatory.performance.get_limits()
                found = {} if limits is None else limits.refocus_interval_c
            except (AstrometricsError, OSError, RuntimeError, ValueError) as error:
                logger.debug("The refocus limits are not known: %s", error)
                found = {}
            finally:
                self._refocus_limits_reading.release()
            self._refocus_limits = (time.monotonic(), found)

        threading.Thread(target=read, name="refocus-limits", daemon=True).start()

    def get_observer_location(self) -> ObserverLocation | None:
        """Return where the observatory is.

        Returns
        -------
        location : `dict` or `None`
            ``"latitude"``, ``"longitude"`` and ``"elevation"``, from the
            settings, as the schedule and the safety checks use them, else
            from the mount, or `None` when neither gives them.
        """
        read = getattr(getattr(self.wayfinder, "config", None), "get_observatory_site", None)
        site = None if read is None else read()
        if isinstance(getattr(site, "latitude_deg", None), float):
            return {
                "latitude": site.latitude_deg,
                "longitude": site.longitude_deg,
                "elevation": site.elevation_m,
            }
        try:
            geo = self.wayfinder.observatory.get_status(parts=["equipment"]).equipment.observer_location
        except (AstrometricsError, OSError, RuntimeError) as exc:
            logger.debug("Failed to get observer location from wayfinder: %s", exc)
            return None
        return geo or None
