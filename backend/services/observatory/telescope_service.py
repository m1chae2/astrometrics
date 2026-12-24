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
import time
from typing import Any

import astropy.units as u
from astropy.coordinates import SkyCoord

from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError, NotFoundError
from backend.services.coordinate_text import (
    format_angle,
    format_declination,
    format_right_ascension,
    parse_coordinate_text,
)
from backend.services.observatory.mount_stop_watch import MountStopWatch, mount_command_in_request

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
        # The last answer of `get_status`, when it was made, and whether the
        # telescope answered. `poll_interval_seconds` and
        # `get_recent_status` read them from other threads.
        self._last_status: dict[str, Any] | None = None
        self._last_status_at = 0.0
        self._telescope_offline = False
        # Fed by `poll` with statuses and by the RPC dispatch with commands.
        self._stop_watch = MountStopWatch()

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
            ``targetId``, and ``measured`` and ``total`` (the frames measured
            so far and the frames to measure). Both are `None` while the
            files copy. Once the measuring job runs, ``measured`` is a number
            (0 until the job reports progress) and ``total`` is the frame
            count if the job has said it, else `None`.
        """
        status: dict[str, Any] = {"active": False, "targetId": target_name, "measured": None, "total": None}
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
        """Note an RPC request that commands the mount.

        A stop of tracking that follows is then not reported as one nobody
        asked for.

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

    def get_recent_status(self) -> dict[str, Any]:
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
            return {**copy.deepcopy(last_status), "unaskedStop": self.get_unasked_stop()}
        return self.get_status()

    def poll(self) -> dict[str, Any]:
        """Do one round of the background loop.

        Only the background loop calls this. It reads the status, looks for a
        stop nobody asked for and tells the automatic download about the
        camera, which may start a copy of new frames.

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
        if stop != data.get("unaskedStop"):
            data["unaskedStop"] = stop
            if self._last_status is not None:
                self._last_status["unaskedStop"] = stop
            if self._astrometrics_service:
                self._astrometrics_service.update_telescope_state({"unaskedStop": stop})
        if self._auto_download_service:
            self._auto_download_service.on_camera_status(data.get("cameraStatus"), data.get("targetName"))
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
        try:
            status = self.wayfinder.observatory.get_status(parts=["mount", "imaging"])
            mount, imaging = status.mount, status.imaging
            data = mount.model_dump(
                by_alias=True,
                exclude={"ra_deg", "dec_deg", "altitude_deg", "azimuth_deg", "last_alignment_at"},
            )
            data.update({
                "ra": format_right_ascension(mount.ra_deg),
                "dec": format_declination(mount.dec_deg),
                "altitude": format_angle(mount.altitude_deg),
                "azimuth": format_angle(mount.azimuth_deg),
            })
            data.update({
                "cameraStatus": imaging.camera_status,
                "filter": imaging.current_filter,
                "focuserPosition": imaging.focuser_position,
                "cameraTemperature": imaging.camera_temperature,
            })
            if self._alignment_service:
                self._alignment_service.note_last_alignment(mount.last_alignment_at)
            if self._status_unavailable_logged:
                self._status_unavailable_logged = False
                logger.info("The telescope status is available again.")
            self._telescope_offline = data.get("connectionStatus") == "Disconnected"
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
                "trackingStatus": "Idle",
                "connectionStatus": "Disconnected",
                "temperature": "0.0",
                "humidity": "0.0",
                "filter": "None",
                "focuserPosition": 0,
            }

        if self._guiding_service:
            try:
                data["guidingHistory"] = self._guiding_service.get_status().get("history", [])
            except AstrometricsError as e:
                logger.debug("Failed to read the guiding status: %s", e)
                data["guidingHistory"] = []

        # Inject real alignment attempt history if service is available
        if self._alignment_service:
            data.update(self._alignment_service.get_attempts())
            data["alignmentActive"] = self._alignment_service.is_active()

        # Resolve active celestial target: prioritize target name reported
        # by driver (e.g. from camera FITS_HEADER / OBJECT or mount metadata),
        # then fall back to coordinate matching against catalog targets.
        target_name = data.get("targetName") or data.get("target_name")
        if not target_name:
            target_name = self._infer_target_at_coordinates(data.get("ra"), data.get("dec"))
        if target_name:
            data["targetName"] = target_name

        data["frameCopy"] = self.get_frame_copy_status(target_name)
        data["unaskedStop"] = self.get_unasked_stop()

        if self._astrometrics_service:
            self._astrometrics_service.update_telescope_state(data)

        self._last_status = copy.deepcopy(data)
        self._last_status_at = time.monotonic()
        return data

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

    def connect(self) -> bool:
        """Connect to the telescope hardware via the high-level interface.

        Returns
        -------
        result : `bool`
            `True` once every device was asked to connect.
        """
        self.wayfinder.observatory.equipment.connect()
        return True

    def slew_coordinates(self, ra: float, dec: float) -> bool:
        """Command the telescope to slew to the specified coordinates.

        Parameters
        ----------
        ra : `float`
            Right ascension in hours, as the UI sends it.
        dec : `float`
            Declination in degrees.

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
        self.wayfinder.observatory.mount.slew(position)
        return True

    def slew_target(self, target_name: str) -> bool:
        """Resolve a target name from the library and slew to it.

        Returns
        -------
        result : `bool`
            `True` if the slew command succeeded.

        Raises
        ------
        InvalidArgumentError
            If ``target_name`` is empty.
        NotFoundError
            If no library target has that name.
        """
        if not target_name or not target_name.strip():
            raise InvalidArgumentError("target_name must not be empty")
        target = self.wayfinder.astrometrics.targets.get(target_name)
        if target is None:
            raise NotFoundError(
                f"Target '{target_name}' not found in library", details={"target": target_name}
            )
        self.wayfinder.observatory.mount.slew(target)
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

    def set_filter(self, filter_name: str) -> bool:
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
            If ``filter_name`` is empty. A name the filter wheel does not
            know is refused by `observatory.imaging.set_filter` with
            `NotFoundError`.
        """
        if not filter_name or not filter_name.strip():
            raise InvalidArgumentError("filter_name must not be empty")

        self.wayfinder.observatory.imaging.set_filter(filter_name)
        return True

    def get_observer_location(self) -> dict:
        """Return observer location from INDI GPSD or a fallback default.

        Returns
        -------
        location : `dict`
            Geographic coordinate dictionary containing ``"latitude"``,
            ``"longitude"``, and ``"elevation"``.
        """
        try:
            geo = self.wayfinder.observatory.get_status(parts=["equipment"]).equipment.observer_location
            if geo:
                return geo
        except (AstrometricsError, OSError, RuntimeError) as exc:
            logger.debug("Failed to get observer location from wayfinder: %s", exc)
        # Default fallback: Denver, CO
        return {"latitude": 39.7392, "longitude": -104.9903, "elevation": 1600.0}
