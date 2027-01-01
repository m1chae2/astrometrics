"""Purpose: Notice a mount that stopped tracking although nobody asked.

Description: The phone shows this as a warning. `MountStopWatch` is fed with
each status the background loop already polls, so it never reads the telescope
itself. It reports a stop when the mount was tracking and then, for two polls
in a row, either stands still without being parked (``tracking_ended``) or is
not connected (``telescope_lost``).

Nothing is reported when this app asked for the change. Every request that
commands the mount, from the app's screens, a script or the AI companion,
comes in through the backend's RPC dispatch. The dispatch asks
`mount_command_in_request` about each one and notes it here. A slew or park
that the library makes on its own (centering, a night run) needs no note,
because it shows in the status as movement or as parked. The app's own stop
at the horizon is not a request, so it counts as a stop.

A stop ends when the mount tracks, is parked or moves, when this app gives the
mount any command, and after `STOP_LASTS_SECONDS`.

Known limit: when another program (Ekos, or any other INDI client) runs the
telescope, this app cannot know who asked. A park or slew shows in the status,
so it is not reported. A plain tracking off does not, so it is reported as a
stop.
"""

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.services.coordinate_text import angle_degrees

#: A command this recent explains a mount that stops. It is longer than the
#: slowest confirmation of a mount command (a worker call gives up after 15 s).
ASKED_SECONDS = 30.0

#: A stop is reported for this long at most.
STOP_LASTS_SECONDS = 30 * 60.0

#: A change of position between two polls above this means the mount moves.
#: A still mount reports the same altitude and azimuth. A slew covers degrees.
MOVED_DEGREES = 0.1

#: The tracking states of a mount that does not track and is not parked.
_NOT_TRACKING = ("Idle", "Not Tracking")

#: The RPC methods that command the mount, and whether each can end tracking.
#: ``telescope:set_tracking``, ``telescope:set_indi_property`` and
#: ``library:call`` depend on their parameters (`mount_command_in_request`).
_MOUNT_METHODS = {
    "telescope:abort_motion": True,
    "telescope:alignment_start": True,
    "telescope:alignment_stop": True,
    "telescope:manual_move": True,
    "telescope:park": True,
    "telescope:slew_coordinates": True,
    "telescope:slew_target": True,
    "telescope:unpark": False,
    "sequencer:begin": False,
    "sequencer:skip": True,
    "sequencer:stop": True,
    "sequencer:take_darks": True,
    "sequencer:finish": True,
}

#: The same for the public library calls a script makes with ``library:call``
#: on ``wayfinder``.
_MOUNT_LIBRARY_PATHS = {
    "observatory.mount.move": True,
    "observatory.mount.park": True,
    "observatory.mount.slew": True,
    "observatory.mount.stop": True,
    "observatory.mount.unpark": False,
    "observatory.start": False,
    "observatory.stop": True,
    "observatory.take_darks": True,
}

#: Raw INDI properties whose change may move or stop the mount.
_MOUNT_PROPERTY_PREFIXES = ("CONNECTION", "TELESCOPE_", "EQUATORIAL_", "HORIZONTAL_")


def _argument(params: dict[str, Any], name: str, position: int) -> object:
    """Read one argument of a ``library:call``, given by name or by place.

    Returns
    -------
    value : `object`
        The argument, or `None` when it is not there.
    """
    named, placed = params.get("kwargs"), params.get("args")
    if isinstance(named, dict) and name in named:
        return named[name]
    return placed[position] if isinstance(placed, list) and len(placed) > position else None


def mount_command_in_request(method: str, params: dict[str, Any]) -> bool | None:
    """Say whether an RPC request commands the mount.

    Parameters
    ----------
    method : `str`
        The RPC method.
    params : `dict`
        Its parameters, not yet checked.

    Returns
    -------
    may_stop : `bool` or `None`
        `None` if it is no mount command. Else `True` if it can end tracking
        (a slew, park, stop, hand move or tracking off) and `False` if not.
    """
    if method == "telescope:set_tracking":
        return not params.get("enabled")
    if method == "telescope:set_indi_property":
        name = str(params.get("name"))
    elif method == "library:call" and params.get("library") == "wayfinder":
        path = params.get("path")
        if path == "observatory.mount.set_tracking":
            return not _argument(params, "on", 0)
        if path != "observatory.equipment.set_device_property":
            return _MOUNT_LIBRARY_PATHS.get(str(path))
        name = str(_argument(params, "name", 1))
    else:
        return _MOUNT_METHODS.get(method)
    return True if name.startswith(_MOUNT_PROPERTY_PREFIXES) else None


@dataclass(frozen=True)
class _Stop:
    """One stop: its kind and when it was first seen, on both clocks."""

    kind: str
    at_unix_ms: int
    seen_at: float


def _position(status: dict[str, Any]) -> tuple[float, float] | None:
    """Read where the mount points.

    Returns
    -------
    position : `tuple` [`float`, `float`] or `None`
        Altitude and azimuth in degrees, or `None` when they are not known.
    """
    altitude = angle_degrees(status.get("altitude"))
    azimuth = angle_degrees(status.get("azimuth"))
    return None if altitude is None or azimuth is None else (altitude, azimuth)


def _has_moved(before: tuple[float, float] | None, after: tuple[float, float] | None) -> bool:
    """Say whether the mount moved between two positions.

    Returns
    -------
    moved : `bool`
        `False` when a position is not known.
    """
    if before is None or after is None:
        return False
    turn = (after[1] - before[1] + 180.0) % 360.0 - 180.0
    across = turn * math.cos(math.radians(after[0]))
    return math.hypot(after[0] - before[0], across) > MOVED_DEGREES


class MountStopWatch:
    """Follow the polled status and keep the stop nobody asked for."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        """Start with nothing seen.

        Parameters
        ----------
        clock : callable, optional
            Seconds that only count forward.
        wall_clock : callable, optional
            Unix time in seconds.
        """
        self._clock = clock
        self._wall_clock = wall_clock
        # Requests, the background loop and the phone's socket share this.
        self._lock = threading.Lock()
        self._was_tracking = False
        self._position: tuple[float, float] | None = None
        # When the first poll of a possible stop was, on both clocks.
        self._first_seen: tuple[float, float] | None = None
        self._stop: _Stop | None = None
        # When the last mount command was asked for, and the last one that
        # can end tracking.
        self._motion_at: float | None = None
        self._stopping_at: float | None = None

    def note_command(self, may_stop: bool) -> None:
        """Note that this app was just asked to command the mount.

        Parameters
        ----------
        may_stop : `bool`
            Whether the command can end tracking.
        """
        with self._lock:
            self._motion_at = self._clock()
            if may_stop:
                self._stopping_at = self._motion_at
            self._forget_if_over()

    def observe(self, status: dict[str, Any]) -> None:
        """Take in one polled status.

        Parameters
        ----------
        status : `dict`
            The answer of the telescope service.
        """
        with self._lock:
            is_connected = status.get("connection_status") == "Connected"
            tracking = status.get("tracking_status")
            position = _position(status) if is_connected else None
            moved = _has_moved(self._position, position)
            self._position = position
            self._forget_if_over()
            if is_connected and tracking == "Tracking":
                self._was_tracking, self._first_seen, self._stop = True, None, None
                return
            # Parked at the wrong place has an alert of its own.
            is_parked = tracking in ("Parked", "Parked elsewhere")
            if is_connected and (is_parked or tracking not in _NOT_TRACKING or moved):
                # Parked, moving or in a state that is on its way elsewhere.
                self._was_tracking, self._first_seen, self._stop = False, None, None
                return
            was_tracking, self._was_tracking = self._was_tracking, False
            if self._stop is not None:
                return
            if self._first_seen is None:
                if was_tracking:
                    self._first_seen = (self._clock(), self._wall_clock())
                return
            # The second poll in a row.
            (seen_at, seen_unix), self._first_seen = self._first_seen, None
            if not self._was_asked_for(seen_at):
                kind = "tracking_ended" if is_connected else "telescope_lost"
                self._stop = _Stop(kind, round(seen_unix * 1000), seen_at)

    def current(self) -> dict[str, Any] | None:
        """Give the stop to report now.

        Returns
        -------
        stop : `dict` or `None`
            ``kind`` and ``at_unix_ms``, or `None`.
        """
        with self._lock:
            self._forget_if_over()
            stop = self._stop
        return None if stop is None else {"kind": stop.kind, "at_unix_ms": stop.at_unix_ms}

    def _was_asked_for(self, seen_at: float) -> bool:
        """Say whether a command explains a mount that stopped at `seen_at`.

        Returns
        -------
        asked : `bool`
            `True` after a recent command that can end tracking, or any
            command given since.
        """
        if self._stopping_at is not None and self._stopping_at >= seen_at - ASKED_SECONDS:
            return True
        return self._motion_at is not None and self._motion_at >= seen_at

    def _forget_if_over(self) -> None:
        """Drop a stop that is old or that a later command answered."""
        if self._stop is None:
            return
        is_old = self._clock() - self._stop.seen_at >= STOP_LASTS_SECONDS
        if is_old or (self._motion_at is not None and self._motion_at > self._stop.seen_at):
            self._stop = None
