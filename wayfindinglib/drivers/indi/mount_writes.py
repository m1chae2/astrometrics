"""Purpose: Say what a write to an INDI device would do.

Description: INDI has no "is this dangerous?" flag: a move, a stop and a
display setting are all property writes. `classify_write` sorts each one by
the property's name and by the values about to be sent. The gate
(`motion_gate`) then decides which checks it needs.

A write to a mount that is not in one of the lists below is
``CANNOT_BE_CHECKED``. Drivers offer many ways to move that differ from mount
to mount (home positions, satellite tracking, go-to presets, custom track
rates), so the safe answer to an unknown name is no.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, auto

from astrometricslib.exceptions import HardwareError

__all__ = [
    "MOTION_KINDS",
    "MOTION_PROPERTIES",
    "MOUNT_MARKER_PROPERTIES",
    "PendingWrite",
    "StopTimes",
    "StoppedBeforeSendError",
    "WriteKind",
    "classify_write",
]

ElementValue = float | bool | str


class WriteKind(Enum):
    """What a write would do."""

    HARMLESS = auto()
    STOP = auto()
    PARK = auto()
    UNPARK = auto()
    COORDINATES = auto()
    COORDINATE_MODE = auto()
    JOG = auto()
    TRACKING_ON = auto()
    GUIDE_PULSE = auto()
    SITE = auto()
    TIME = auto()
    ENCLOSURE_CLOSE = auto()
    CANNOT_BE_CHECKED = auto()


@dataclass(frozen=True)
class PendingWrite:
    """One write that is about to be sent.

    Attributes
    ----------
    device_name, property_name : `str`
        Where it goes.
    values : `dict` [`str`, `float` or `bool` or `str`]
        The value of each element that would be sent.
    """

    device_name: str
    property_name: str
    values: Mapping[str, ElementValue]

    def turned_on(self) -> list[str]:
        """Return the names of the switch elements that would be on.

        Returns
        -------
        names : `list` [`str`]
            Element names, in capitals.
        """
        return [name.upper() for name, value in self.values.items() if value is True]


MOUNT_MARKER_PROPERTIES = frozenset({
    "EQUATORIAL_EOD_COORD",
    "EQUATORIAL_COORD",
    "HORIZONTAL_COORD",
    "TELESCOPE_PARK",
    "TELESCOPE_MOTION_NS",
    "TELESCOPE_MOTION_WE",
    "TELESCOPE_TRACK_STATE",
    "TELESCOPE_ABORT_MOTION",
})
"""A device that reports one of these is a mount."""

_ABORT_PROPERTIES = frozenset({
    "TELESCOPE_ABORT_MOTION",
    "ABORT_MOTION",
    "ABORT",
    "DOME_ABORT_MOTION",
    "CCD_ABORT_EXPOSURE",
    "GUIDER_ABORT_EXPOSURE",
    "FOCUS_ABORT_MOTION",
})
_MOUNT_ABORT_PROPERTIES = frozenset({"TELESCOPE_ABORT_MOTION", "ABORT_MOTION", "ABORT"})

MOTION_KINDS = frozenset({
    WriteKind.COORDINATES,
    WriteKind.JOG,
    WriteKind.TRACKING_ON,
    WriteKind.UNPARK,
    WriteKind.PARK,
})
"""The writes that set a mount in motion, which a stop ends."""

MOTION_PROPERTIES = frozenset({"TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE"})
"""The switches of a hand move, one for each axis."""

_GUIDE_PROPERTIES = frozenset({"TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"})
_PARK_PROPERTIES = frozenset({"TELESCOPE_PARK", "PARK"})
_UNCHECKABLE_ANYWHERE = frozenset({
    "EQUATORIAL_COORD",
    "HORIZONTAL_COORD",
    "TARGET_EOD_COORD",
    "TELESCOPE_HOME",
    "TELESCOPE_TRACK_RATE",
    "TELESCOPE_PARK_OPTION",
    "TELESCOPE_PARK_POSITION",
    "TELESCOPE_PIER_SIDE",
    "SAT_TRACKING_STAT",
    "TIME_LST",
})

_HARMLESS_MOUNT_PROPERTIES = frozenset({
    "CONNECTION",
    "CONNECTION_MODE",
    "DEVICE_PORT",
    "DEVICE_BAUD_RATE",
    "DEVICE_ADDRESS",
    "DEVICE_AUTO_SEARCH",
    "DEVICE_PORT_SCAN",
    "DEVICE_LAN_SEARCH",
    "POLLING_PERIOD",
    "DEBUG",
    "DEBUG_LEVEL",
    "LOGGING_LEVEL",
    "LOG_OUTPUT",
    "ACTIVE_DEVICES",
    "TELESCOPE_INFO",
    "TELESCOPE_SLEW_RATE",
    "GUIDE_RATE",
    # Which syncs an EQMod driver keeps. Its handler only stores the choice.
    "ALIGNSYNCMODE",
})
_CHECKED_TRACK_MODES = frozenset({"TRACK_SIDEREAL", "TRACK_SOLAR", "TRACK_LUNAR"})
_CHECKED_COORDINATE_MODES = frozenset({"TRACK", "SLEW", "SYNC"})


def _classify_park(write: PendingWrite) -> WriteKind:
    """Sort a write to the park switch.

    Parameters
    ----------
    write : `PendingWrite`
        The write.

    Returns
    -------
    kind : `WriteKind`
        ``PARK`` only when nothing but park is switched on.
    """
    switched_on = write.turned_on()
    return WriteKind.PARK if switched_on == ["PARK"] else WriteKind.UNPARK


def _classify_enclosure(write: PendingWrite) -> WriteKind:
    """Sort a write to a dome or roof.

    Parameters
    ----------
    write : `PendingWrite`
        The write.

    Returns
    -------
    kind : `WriteKind`
        ``ENCLOSURE_CLOSE`` for anything that can close a roof on the
        telescope. ``DOME_MOTION`` counts, because roll-off roofs use it to
        open and close.
    """
    switched_on = write.turned_on()
    name = write.property_name
    if name == "DOME_MOTION":
        return WriteKind.ENCLOSURE_CLOSE if switched_on else WriteKind.STOP
    closes = (name == "DOME_SHUTTER" and switched_on != ["SHUTTER_OPEN"]) or (
        name == "DOME_PARK" and switched_on != ["UNPARK"]
    )
    return WriteKind.ENCLOSURE_CLOSE if closes else WriteKind.HARMLESS


def _classify_tracking(write: PendingWrite) -> WriteKind:
    """Sort a write to the tracking switch.

    Parameters
    ----------
    write : `PendingWrite`
        The write.

    Returns
    -------
    kind : `WriteKind`
        ``STOP`` only when nothing but "off" is switched on.
    """
    switched_on = write.turned_on()
    only_off = bool(switched_on) and all("OFF" in name or "IDLE" in name for name in switched_on)
    return WriteKind.STOP if only_off else WriteKind.TRACKING_ON


def classify_write(write: PendingWrite, *, is_mount: bool) -> WriteKind:
    """Sort one write by what it would do.

    Parameters
    ----------
    write : `PendingWrite`
        The write.
    is_mount : `bool`
        Whether the device is, or may be, a mount.

    Returns
    -------
    kind : `WriteKind`
        What the write would do.
    """
    name = write.property_name
    if name in _ABORT_PROPERTIES:
        return WriteKind.STOP
    if name in _PARK_PROPERTIES:
        return _classify_park(write)
    if name == "EQUATORIAL_EOD_COORD":
        return WriteKind.COORDINATES
    if name in MOTION_PROPERTIES:
        return WriteKind.JOG if write.turned_on() else WriteKind.STOP
    if name == "TELESCOPE_TRACK_STATE":
        return _classify_tracking(write)
    if name in _GUIDE_PROPERTIES:
        return WriteKind.GUIDE_PULSE if any(write.values.values()) else WriteKind.STOP
    if name == "GEOGRAPHIC_COORD":
        return WriteKind.SITE
    if name == "TIME_UTC":
        return WriteKind.TIME
    if name == "ON_COORD_SET":
        checked = set(write.turned_on()) <= _CHECKED_COORDINATE_MODES
        return WriteKind.COORDINATE_MODE if checked else WriteKind.CANNOT_BE_CHECKED
    if name == "TELESCOPE_TRACK_MODE":
        checked = set(write.turned_on()) <= _CHECKED_TRACK_MODES
        return WriteKind.HARMLESS if checked else WriteKind.CANNOT_BE_CHECKED
    if name == "ALIGNLIST" and write.turned_on() == ["ALIGNLISTCLEAR"]:
        # An EQMod driver forgets its syncs, and turns no motor. The other
        # switches of the list load or add syncs, so they stay refused.
        return WriteKind.HARMLESS
    if name.startswith("DOME_"):
        return _classify_enclosure(write)
    if name in _UNCHECKABLE_ANYWHERE:
        return WriteKind.CANNOT_BE_CHECKED
    if is_mount and name not in _HARMLESS_MOUNT_PROPERTIES:
        return WriteKind.CANNOT_BE_CHECKED
    return WriteKind.HARMLESS


class StoppedBeforeSendError(HardwareError):
    """A command was not sent, because the mount was stopped meanwhile."""


@dataclass(frozen=True)
class StopTimes:
    """When each kind of stop was last asked for.

    The times are those of `wayfindinglib.drivers.request_time.asked_at`.

    Attributes
    ----------
    abort, hand_move_end, tracking_off : `int`
        The times, 0 for never.
    """

    abort: int = 0
    hand_move_end: int = 0
    tracking_off: int = 0

    def after(self, property_name: str, asked_at: int) -> StopTimes:
        """Return the times after one more stop.

        Parameters
        ----------
        property_name : `str`
            The property the stop goes to.
        asked_at : `int`
            When it was asked for.

        Returns
        -------
        times : `StopTimes`
            The new times.
        """
        return StopTimes(
            max(self.abort, asked_at if property_name in _MOUNT_ABORT_PROPERTIES else 0),
            max(self.hand_move_end, asked_at if property_name in MOTION_PROPERTIES else 0),
            max(self.tracking_off, asked_at if property_name == "TELESCOPE_TRACK_STATE" else 0),
        )

    def cancels(self, kind: WriteKind, asked_at: int) -> bool:
        """Say whether a later stop ends a command.

        Parameters
        ----------
        kind : `WriteKind`
            What the command does.
        asked_at : `int`
            When the command was asked for.

        Returns
        -------
        is_cancelled : `bool`
            `True` when the command must not go out any more.
        """
        return (
            (kind in MOTION_KINDS and asked_at < self.abort)
            or (kind is WriteKind.JOG and asked_at < self.hand_move_end)
            or (kind is WriteKind.TRACKING_ON and asked_at < self.tracking_off)
        )
