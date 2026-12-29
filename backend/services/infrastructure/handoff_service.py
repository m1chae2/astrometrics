"""HandoffService: cross-device workspace continuity and synchronization.

Tracks the active workspace state (mode, selected target, coordinates,
mount state) and synchronizes state across desktop and mobile companion
clients via the ``handoff:*`` RPC methods and real-time WebSocket events.
It also lets a script or an agent move the desktop app to another screen
and select a target or star there (``ui:show``), save a picture of the app's
main window for the user guides (``ui:capture_window``), or save one anywhere
(``ui:save_screenshot``).
"""

import logging
import os
import re
import shutil
import struct
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from astrometricslib.drivers import network_is_offline, scratch_directory
from astrometricslib.exceptions import (
    ConfigurationError,
    ExternalServiceError,
    InvalidArgumentError,
)
from backend.public_interface import DISPLAYS, REAL_CACHE_HOME_VARIABLE
from backend.rpc_answers import HandoffState, WindowPicture
from backend.services.infrastructure.socket_manager import SocketManager

logger = logging.getLogger(__name__)


#: Message for a computer that has neither phone-link program installed.
def _refuse_when_offline() -> None:
    """Say the phone link is unavailable when this launch sends nothing off.

    Raises
    ------
    ConfigurationError
        If the launch is offline. It is the error a missing phone-link
        program gives, so callers show it as a status.
    """
    if network_is_offline():
        raise ConfigurationError(
            "The phone link is not available: this launch sends nothing off the computer.",
            details={"offline": True},
        )


_NO_PHONE_LINK_MESSAGE = (
    "Neither gsconnect-cli nor kdeconnect-cli is installed, so the phone cannot be reached."
)


def _check_planning_time(planning_time: str) -> None:
    """Refuse planning-time text that is not ISO 8601 with a UTC offset.

    Parameters
    ----------
    planning_time : `str`
        The text to check.

    Raises
    ------
    InvalidArgumentError
        If the text is not a time, or has no UTC offset.
    """
    try:
        moment = datetime.fromisoformat(planning_time)
    except (TypeError, ValueError) as error:
        raise InvalidArgumentError(
            f"planning_time must be an ISO 8601 time with a UTC offset, such as "
            f"2026-10-24T22:00:00-06:00; got {planning_time!r}.",
            details={"planning_time": planning_time},
        ) from error
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise InvalidArgumentError(
            f"planning_time needs a UTC offset, such as 2026-10-24T22:00:00-06:00; got {planning_time!r}.",
            details={"planning_time": planning_time},
        )


#: Where ``ui:capture_window`` may save pictures, by the name the caller gives.
#: ``docs`` is the user guides' picture folder in a source checkout. It
#: matches ``electron/window_capture.js``, which checks the path again.
CAPTURE_FOLDERS: dict[str, str] = {
    "docs": "documentation/user_interface/user_guides/assets",
    "scratch": "",
}

#: A picture name: letters, digits, ``_`` and ``-``, at most 80 characters.
_CAPTURE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")

#: How long ``ui:capture_window`` waits for the app to save the picture.
CAPTURE_TIMEOUT_SECONDS = 10.0


def _capture_folder(folder: str) -> Path:
    """Give the folder a window picture goes to.

    Parameters
    ----------
    folder : `str`
        ``"docs"`` or ``"scratch"``.

    Returns
    -------
    path : `Path`
        The folder, which exists. For ``"scratch"`` it is the real cache
        folder's ``astrometrics`` folder when a launcher names one (see
        `REAL_CACHE_HOME_VARIABLE`), else the scratch folder.

    Raises
    ------
    InvalidArgumentError
        If `folder` is not one of `CAPTURE_FOLDERS`.
    ConfigurationError
        If the user guides' folder is missing, as in an installed app.
    """
    if folder not in CAPTURE_FOLDERS:
        raise InvalidArgumentError(
            f"folder must be one of {sorted(CAPTURE_FOLDERS)}; got {folder!r}.", details={"folder": folder}
        )
    if folder == "scratch":
        real_cache = os.environ.get(REAL_CACHE_HOME_VARIABLE)
        if real_cache:
            # A launcher moved the cache for its own world. The app window
            # (Electron) keeps the user's own environment, so the picture goes
            # to the real cache folder, which holds no library data.
            path = Path(real_cache) / "astrometrics"
            path.mkdir(parents=True, exist_ok=True)
            return path
        return Path(scratch_directory())
    repository = Path(__file__).resolve().parents[3]
    path = repository / CAPTURE_FOLDERS[folder]
    if not path.is_dir():
        raise ConfigurationError(
            "The user guides' picture folder exists only in a source checkout.", details={"folder": str(path)}
        )
    return path


def _file_stamp(path: Path) -> tuple[int, int] | None:
    """Give what changes when a file is replaced: its inode and change time.

    Parameters
    ----------
    path : `Path`
        The file.

    Returns
    -------
    stamp : `tuple` [`int`, `int`] or `None`
        The inode number and modification time in nanoseconds, or `None`
        when there is no file.
    """
    try:
        status = path.stat()
    except OSError:
        return None
    return (status.st_ino, status.st_mtime_ns)


def _png_size(path: Path) -> tuple[int, int]:
    """Read a PNG picture's width and height from its header.

    Parameters
    ----------
    path : `Path`
        The PNG file.

    Returns
    -------
    size : `tuple` [`int`, `int`]
        The width and height in pixels, or ``(0, 0)`` when the header is
        not a PNG header.
    """
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or not header.startswith(b"\x89PNG"):
        return (0, 0)
    width, height = struct.unpack(">II", header[16:24])
    return (width, height)


class HandoffService:
    """Manages active workspace state for cross-device continuity and handoff.

    Thread-safe store for user view state and coordinates, notifying
    subscribers whenever state is updated from any device.
    """

    def __init__(self, socket_manager: SocketManager | None = None) -> None:
        """Initialize HandoffService with a thread lock and default state.

        Parameters
        ----------
        socket_manager : `SocketManager`, optional
            Socket manager used for broadcasting real-time handoff events.
        """
        self._lock = threading.Lock()
        self._socket_manager = socket_manager
        self._state: dict[str, Any] = {
            "active_mode": "Image Viewer",
            "selected_target": None,
            "planning_time": None,
            "coordinates": {
                "ra_hours": None,
                "dec_degrees": None,
                "fov_degrees": None,
            },
            "telemetry": {
                "mount_tracking": False,
                "mount_state": "IDLE",
                "active_sequence": None,
            },
            "origin_device": "desktop",
            "updated_at": time.time(),
        }

    def get_state(self) -> HandoffState:
        """Return the current active workspace state.

        Returns
        -------
        state : `dict`
            Current workspace continuity state dictionary.
        """
        with self._lock:
            return dict(self._state)

    def update_state(
        self,
        active_mode: str | None = None,
        selected_target: str | None = None,
        coordinates: dict[str, Any] | None = None,
        telemetry: dict[str, Any] | None = None,
        origin_device: str = "desktop",
        planning_time: str | None = None,
        clear_planning_time: bool = False,
    ) -> HandoffState:
        """Update active state fields and broadcast changes to all devices.

        Parameters
        ----------
        active_mode : `str`, optional
            Active UI mode (e.g. 'Planetarium', 'Image Viewer').
        selected_target : `str`, optional
            Selected catalog target designation.
        coordinates : `dict`, optional
            Astronomical coordinates and field-of-view settings.
        telemetry : `dict`, optional
            Live mount and sequence execution telemetry facts.
        origin_device : `str`
            Device identifier updating the state ('desktop' or 'mobile').
        planning_time : `str`, optional
            The moment the planning screens work at, as ISO 8601 text with a
            UTC offset, such as ``2026-10-24T22:00:00-06:00``. Text without
            an offset is refused with `InvalidArgumentError` and nothing
            changes.
        clear_planning_time : `bool`, optional
            Go back to working at the present moment. Wins over
            `planning_time` when both are given.

        Returns
        -------
        state : `dict`
            Updated workspace continuity state dictionary.
        """
        if planning_time is not None and not clear_planning_time:
            _check_planning_time(planning_time)
        with self._lock:
            if active_mode is not None:
                self._state["active_mode"] = active_mode
            if selected_target is not None:
                self._state["selected_target"] = selected_target
            if clear_planning_time:
                self._state["planning_time"] = None
            elif planning_time is not None:
                self._state["planning_time"] = planning_time
            if coordinates is not None:
                self._state["coordinates"].update(coordinates)
            if telemetry is not None:
                self._state["telemetry"].update(telemetry)

            self._state["origin_device"] = origin_device
            self._state["updated_at"] = time.time()
            snapshot = dict(self._state)

        logger.info(
            "Handoff state updated by %s: mode=%s, target=%s",
            origin_device,
            snapshot.get("active_mode"),
            snapshot.get("selected_target"),
        )

        if self._socket_manager:
            self._socket_manager.broadcast_ui_event_sync("handoff", snapshot)

        return snapshot

    def get_displays(self) -> list[str]:
        """Give the names of the app's displays, in screen order.

        Returns
        -------
        displays : `list` [`str`]
            The names `show` accepts.
        """
        return list(DISPLAYS)

    def show(
        self,
        view: str,
        target: str | None = None,
        star: str | None = None,
        fov_deg: float | None = None,
    ) -> None:
        """Ask every open app window to open a screen and select on it.

        Parameters
        ----------
        view : `str`
            The screen to show, one of `DISPLAYS`, such as ``"Planetarium"``.
        target : `str`, optional
            A target to select on that screen. The Image Viewer, Image
            Processing, the Astronomy Manager and the Planetarium select it;
            the Planetarium also centers its sky map on it. The Observatory
            Manager and the Observation Manager have no
            target list and ignore it.
        star : `str`, optional
            The id of a star's record in the library. Image Processing shows
            the star on a stack of its target (give `target` too); the
            Astronomy Manager opens the star. Other screens ignore it.
        fov_deg : `float`, optional
            For the Planetarium with a target: how wide the sky map shows,
            in degrees. Left out, the map keeps its zoom.

        Raises
        ------
        InvalidArgumentError
            When `view` is not one of `DISPLAYS`, or ``fov_deg`` is not a
            number above 0 and at most 180.
        """
        if view not in DISPLAYS:
            raise InvalidArgumentError(
                f"view must be one of {list(DISPLAYS)}; got {view!r}.", details={"view": view}
            )
        payload: dict[str, Any] = {"mode": view, "target": target}
        if star is not None:
            payload["star"] = star
        if fov_deg is not None:
            if isinstance(fov_deg, bool) or not isinstance(fov_deg, int | float) or not 0 < fov_deg <= 180:
                raise InvalidArgumentError(
                    f"fov_deg must be a number above 0 and at most 180, not {fov_deg!r}."
                )
            payload["fov_deg"] = float(fov_deg)
        if self._socket_manager:
            self._socket_manager.broadcast_ui_event_sync("navigate-mode", payload)

    def capture_window(
        self,
        name: str,
        folder: Literal["docs", "scratch"] = "docs",
        timeout_seconds: float = CAPTURE_TIMEOUT_SECONDS,
    ) -> WindowPicture:
        """Ask the desktop app to save a picture of its main window.

        The backend sends the ``capture-window`` event with the file path.
        The app's main window passes it to Electron, which checks the path
        again and saves the window as it looks now. This call waits until
        the file is written. Switching the view first, and waiting for it
        to draw, is the caller's job.

        Parameters
        ----------
        name : `str`
            The file name, such as ``"planetarium"``. Letters, digits, ``_``
            and ``-`` only; a ``.png`` ending is allowed and added if absent.
        folder : `str`, optional
            ``"docs"`` (the user guides' picture folder) or ``"scratch"``
            (the backend's scratch folder).
        timeout_seconds : `float`, optional
            How long to wait for the file.

        Returns
        -------
        result : `dict`
            ``path`` of the saved file, and its ``width`` and ``height`` in
            pixels.

        Raises
        ------
        InvalidArgumentError
            If the name or folder is not allowed.
        ConfigurationError
            If the user guides' folder is missing, or no app is connected.
        ExternalServiceError
            If no app saved the picture in time.
        """
        stem = name[:-4] if isinstance(name, str) and name.lower().endswith(".png") else name
        if not isinstance(stem, str) or not _CAPTURE_NAME.match(stem):
            raise InvalidArgumentError(
                "name must be letters, digits, '_' and '-' (at most 80), optionally ending in .png.",
                details={"name": name},
            )
        path = _capture_folder(folder) / f"{stem}.png"
        if not self._socket_manager:
            raise ConfigurationError("No app window is connected to save the picture.")
        # A new picture replaces the file, which changes its identity and time.
        before = _file_stamp(path)
        self._socket_manager.broadcast_ui_event_sync("capture-window", {"path": str(path)})
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            stamp = _file_stamp(path)
            if stamp is not None and stamp != before:
                width, height = _png_size(path)
                return {"path": str(path), "width": width, "height": height}
            time.sleep(0.1)
        raise ExternalServiceError(
            "The app did not save the window picture. It must be the desktop app, restarted since "
            "this feature was added.",
            details={"path": str(path)},
        )

    def save_screenshot(self, path: str | None = None) -> WindowPicture:
        """Save a picture of the desktop app's main window.

        The picture is taken through `capture_window` into the backend's
        scratch folder, the one place besides the user guides' folder that
        the desktop app allows. If `path` is given, the backend then copies
        the file there.

        Parameters
        ----------
        path : `str`, optional
            Where to keep the picture: a file name ending in ``.png``. Its
            folder is made if needed. If `None` (default), the picture stays
            in the scratch folder under a name made from the time.

        Returns
        -------
        result : `dict`
            ``path`` of the saved file, and its ``width`` and ``height`` in
            pixels.

        Raises
        ------
        InvalidArgumentError
            If `path` does not end in ``.png``.

        Notes
        -----
        `capture_window` raises `ConfigurationError` if no app is connected
        and `ExternalServiceError` if no app saved the picture in time.
        """
        destination = None
        if path is not None:
            destination = Path(path).expanduser()
            if destination.suffix.lower() != ".png":
                raise InvalidArgumentError("path must end in .png.", details={"path": str(path)})
        result = self.capture_window(f"screenshot-{datetime.now():%Y%m%d-%H%M%S-%f}", folder="scratch")
        if destination is not None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(result["path"], destination)
            result["path"] = str(destination)
        return result
