"""Purpose: Build the status that ``/ws/monitor`` sends to a phone.

Description: A phone may see two things: the telescope status and the running
jobs. This module picks those fields, turns placeholders into `None`, and
drops any text that could hold a file path. It only reads what the backend
already holds (the last telescope poll) and the job list. It never asks the
telescope for anything. Several phones share one read of the job list per
second, and nothing is read while no phone is connected.
"""

import asyncio
import re
import time
from collections.abc import Callable
from typing import Any

#: The protocol version a phone app checks.
MONITOR_VERSION = 1

#: Seconds one read of the job list is shared for.
JOBS_CACHE_SECONDS = 1.0

#: The longest message sent to a phone.
MESSAGE_LIMIT = 200

#: The name a person reads for each job type.
JOB_TYPE_NAMES = {
    "analysis": "Analysis",
    "capture": "Capture",
    "diagnostics": "Check",
    "equipment": "Equipment update",
    "frames": "Frame changes",
    "preview": "Preview picture",
    "quality": "Frame measurement",
    "reindex": "Library reindex",
    "stacking": "Stacking",
    "star": "Star update",
    "target": "Target update",
}

#: Job "targets" that are not a target.
_PLACEHOLDER_TARGETS = frozenset({"global", "equipment", "calibration", "frames"})

#: A file name ending that only a file has.
_FILE_SUFFIX = re.compile(r"\.(fits?|fts|db|json|log|txt|csv|jpe?g|png|tiff?|seq|ssf|py)\b", re.IGNORECASE)

#: A slash that is not between two digits (``3/10`` counts, not a path).
_SLASH_NOT_IN_A_COUNT = re.compile(r"(?<!\d)/|/(?!\d)")

_ANGLE = re.compile(r"^\s*([+-])?(\d+)°\s*(\d+)′\s*(\d+(?:\.\d+)?)″\s*$")


def safe_name(value: object) -> str | None:
    """Give a name (a target, filter or camera state) if it can be sent.

    A comet's name may hold a slash (``C/2023 A3``), so one slash inside a
    name is allowed.

    Parameters
    ----------
    value : `object`
        The name the backend holds.

    Returns
    -------
    name : `str` or `None`
        The name, or `None` when it is empty, a placeholder or could be a
        file path.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text in ("", "-", "None", "Unknown"):
        return None
    if text.startswith(("/", "~", ".")) or "\\" in text or text.count("/") > 1 or _FILE_SUFFIX.search(text):
        return None
    return text[:MESSAGE_LIMIT]


def safe_message(value: object) -> str | None:
    """Give a job's message if it holds no file path.

    Parameters
    ----------
    value : `object`
        The message the job stored.

    Returns
    -------
    message : `str` or `None`
        The message, or `None` when it is empty or could name a file or
        folder.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = " ".join(value.split())
    if "\\" in text or "~" in text or _SLASH_NOT_IN_A_COUNT.search(text) or _FILE_SUFFIX.search(text):
        return None
    return text[:MESSAGE_LIMIT]


def _degrees(value: object) -> float | None:
    """Read an altitude or azimuth such as ``45° 12′ 30.0″``.

    Returns
    -------
    degrees : `float` or `None`
        The angle in decimal degrees to 4 places, or `None` for a
        placeholder.
    """
    match = _ANGLE.match(value) if isinstance(value, str) else None
    if match is None:
        return None
    sign, degrees, minutes, seconds = match.groups()
    angle = int(degrees) + int(minutes) / 60 + float(seconds) / 3600
    return round(-angle if sign == "-" else angle, 4)


def _number(value: object) -> float | None:
    """Read a temperature that may be a number or a text.

    Returns
    -------
    number : `float` or `None`
        The value, or `None` when it is not a finite number.
    """
    if not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if number - number == 0 else None


def telescope_summary(status: dict[str, Any] | None) -> dict[str, Any]:
    """Turn the last telescope status into the phone's telescope part.

    Parameters
    ----------
    status : `dict` or `None`
        The last answer of the telescope service, or `None` before the first
        poll.

    Returns
    -------
    telescope : `dict`
        The fields of the protocol. A disconnected telescope has `None` for
        everything but ``isConnected`` and ``tracking``.
    """
    status = status or {}
    is_connected = status.get("connectionStatus") == "Connected"
    held = status if is_connected else {}
    return {
        "isConnected": is_connected,
        "tracking": safe_name(held.get("trackingStatus")) or "Unknown",
        "targetName": safe_name(held.get("targetName")),
        "altitudeDegrees": _degrees(held.get("altitude")),
        "azimuthDegrees": _degrees(held.get("azimuth")),
        "filterName": safe_name(held.get("filter")),
        "cameraStatus": safe_name(held.get("cameraStatus")),
        "cameraTemperatureCelsius": _number(held.get("cameraTemperature")),
    }


def job_summary(job: Any) -> dict[str, Any]:
    """Turn one job record into the phone's job entry.

    Parameters
    ----------
    job : `~typing.Any`
        A job record of the job list.

    Returns
    -------
    entry : `dict`
        The fields of the protocol.
    """
    target = None if job.target_id in _PLACEHOLDER_TARGETS else safe_name(job.target_id)
    return {
        "id": str(job.id),
        "type": JOB_TYPE_NAMES.get(job.job_type, "Job"),
        "targetName": target,
        "status": str(job.status),
        "progressCurrent": int(job.progress_current or 0),
        "progressTotal": int(job.progress_total or 0),
        "message": safe_message(job.message),
    }


def without_position(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Copy a snapshot without the altitude and azimuth.

    Parameters
    ----------
    snapshot : `dict`
        A snapshot from `MonitorFeed.snapshot`.

    Returns
    -------
    rest : `dict`
        What is left, to tell a move from any other change.
    """
    telescope = dict(snapshot["telescope"])
    telescope.pop("altitudeDegrees", None)
    telescope.pop("azimuthDegrees", None)
    return {**snapshot, "telescope": telescope}


class MonitorFeed:
    """Give the current status, sharing each job list read between phones."""

    def __init__(
        self,
        read_jobs: Callable[[], list[Any]],
        read_telescope: Callable[[], dict[str, Any] | None],
    ) -> None:
        """Keep the two readers.

        Parameters
        ----------
        read_jobs : callable
            Lists the running jobs. It runs on a worker thread.
        read_telescope : callable
            Gives the telescope status the backend already holds, without
            asking the telescope.
        """
        self._read_jobs = read_jobs
        self._read_telescope = read_telescope
        self._jobs: list[dict[str, Any]] = []
        self._jobs_read_at = float("-inf")
        self._lock = asyncio.Lock()

    async def snapshot(self) -> dict[str, Any]:
        """Build the message a phone receives.

        Returns
        -------
        snapshot : `dict`
            ``version``, ``telescope`` and ``jobs``.
        """
        async with self._lock:
            if time.monotonic() - self._jobs_read_at >= JOBS_CACHE_SECONDS:
                jobs = await asyncio.to_thread(self._read_jobs)
                self._jobs = [job_summary(job) for job in jobs]
                self._jobs_read_at = time.monotonic()
        return {
            "version": MONITOR_VERSION,
            "telescope": telescope_summary(self._read_telescope()),
            "jobs": self._jobs,
        }
