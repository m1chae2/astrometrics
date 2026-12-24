"""Purpose: Build the status that ``/ws/monitor`` sends to a phone.

Description: A phone may see two things: the telescope status, with a stop
that nobody asked for (`MountStopWatch`), and the running jobs. The status
also names the INDI server the desktop uses, read from the settings, so the
phone app can connect to it itself. This module picks those fields, turns
placeholders into `None`, and drops any text that could hold a file path. It
only reads what the backend already holds (the last telescope poll, the
settings) and the job list. It never asks the telescope for anything.
Several phones share one read of the job list per second, and nothing is read
while no phone is connected.
"""

import asyncio
import math
import re
import socket
import time
from collections.abc import Callable
from typing import Any

from astrometricslib.drivers import is_loopback_host
from backend.services.coordinate_text import angle_degrees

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

#: Age of the newest guiding sample after which no guiding value is shown.
#: The same limit as ``GUIDING_SAMPLE_MAX_AGE_SECONDS`` in
#: ``ui/statusHeader/hooks/useGuidingRms.ts``.
GUIDING_SAMPLE_MAX_AGE_SECONDS = 60

_RIGHT_ASCENSION = re.compile(r"^(\d+)h (\d+)m (\d+(?:\.\d+)?)s$")
_DECLINATION = re.compile(r"^([+-])(\d+)° (\d+)′ (\d+(?:\.\d+)?)″$")

#: Fields that change all the time while the mount moves or guides.
_FAST_FIELDS = (
    "altitudeDegrees",
    "azimuthDegrees",
    "rightAscension",
    "declination",
    "guidingRmsArcsec",
)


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
    degrees = angle_degrees(value)
    return None if degrees is None else round(degrees, 4)


def _whole_seconds(pattern: re.Pattern[str], value: object) -> tuple[int, int, int, str] | None:
    """Split a coordinate text and round it to whole seconds.

    Returns
    -------
    parts : `tuple` or `None`
        The first part (hours or degrees), minutes, seconds and the sign, or
        `None` for a placeholder. A right ascension has no sign.
    """
    match = pattern.match(value) if isinstance(value, str) else None
    if match is None:
        return None
    *sign, first, minutes, seconds = match.groups()
    total = int(first) * 3600 + int(minutes) * 60 + int(float(seconds) + 0.5)
    first_part, rest = divmod(total, 3600)
    return (first_part, *divmod(rest, 60), "".join(sign))


def _right_ascension(value: object) -> str | None:
    """Give a right ascension such as ``16h 41m 14s``.

    Returns
    -------
    text : `str` or `None`
        The value with whole seconds, or `None` for a placeholder.
    """
    parts = _whole_seconds(_RIGHT_ASCENSION, value)
    if parts is None:
        return None
    hours, minutes, seconds, _ = parts
    return f"{hours % 24}h {minutes:02d}m {seconds:02d}s"


def _declination(value: object) -> str | None:
    """Give a declination such as ``+36° 28′ 46″``.

    Returns
    -------
    text : `str` or `None`
        The value with whole seconds, or `None` for a placeholder.
    """
    parts = _whole_seconds(_DECLINATION, value)
    if parts is None:
        return None
    degrees, minutes, seconds, sign = parts
    return f"{sign}{degrees}° {minutes:02d}′ {seconds:02d}″"


def _weather(value: object, unit: str) -> float | None:
    """Read a weather reading such as ``0.0°C``.

    The telescope status writes a reading with its unit. A missing weather
    device gives ``-``, and the status of an unreachable telescope gives a
    bare ``0.0``, so a value without its unit is no reading.

    Returns
    -------
    number : `float` or `None`
        The reading, or `None` when there is none.
    """
    if not isinstance(value, str) or not value.endswith(unit):
        return None
    return _number(value.removesuffix(unit))


def guiding_rms_arcsec(history: object, now_seconds: float) -> float | None:
    """Give the guiding error that the app's status header shows.

    This is ``computeGuidingRms`` of
    ``ui/statusHeader/hooks/useGuidingRms.ts``: the total of the newest
    sample, and nothing when that sample is old.

    Parameters
    ----------
    history : `object`
        The status's ``guidingHistory``, oldest first.
    now_seconds : `float`
        Unix time now.

    Returns
    -------
    total : `float` or `None`
        ``sqrt(rmsRa^2 + rmsDec^2)`` in arcseconds to 2 places, or `None`
        when there is no sample, it is older than
        `GUIDING_SAMPLE_MAX_AGE_SECONDS` or it lacks a number.
    """
    if not isinstance(history, list) or not history or not isinstance(history[-1], dict):
        return None
    newest = history[-1]
    ra, dec, sampled = (_number(newest.get(key)) for key in ("rmsRa", "rmsDec", "time"))
    if ra is None or dec is None or sampled is None:
        return None
    if now_seconds - sampled > GUIDING_SAMPLE_MAX_AGE_SECONDS:
        return None
    return round(math.hypot(ra, dec), 2)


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


def indi_server(hostname: str, port: int) -> dict[str, Any]:
    """Name the desktop's INDI server as a phone can reach it.

    No name is looked up.

    Parameters
    ----------
    hostname : `str`
        The telescope hostname of the settings.
    port : `int`
        The INDI port of the settings.

    Returns
    -------
    server : `dict`
        ``host`` and ``port``. ``host`` is `None` when the server is on this
        computer: the phone then uses the address it reaches the desktop at.
    """
    name = hostname.strip().lower().rstrip(".")
    own = socket.gethostname().lower()
    is_this_computer = not name or is_loopback_host(name) or name in (own, f"{own}.local")
    return {"host": None if is_this_computer else hostname.strip(), "port": port}


def telescope_summary(
    status: dict[str, Any] | None,
    stop: dict[str, Any] | None = None,
    now_seconds: float | None = None,
    server: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn the last telescope status into the phone's telescope part.

    Parameters
    ----------
    status : `dict` or `None`
        The last answer of the telescope service, or `None` before the first
        poll.
    stop : `dict` or `None`, optional
        A stop nobody asked for, from `MountStopWatch.current`.
    now_seconds : `float`, optional
        Unix time now, to judge the age of the guiding sample.
    server : `dict` or `None`, optional
        The desktop's INDI server, from `indi_server`.

    Returns
    -------
    telescope : `dict`
        The fields of the protocol. A disconnected telescope has `None` for
        everything but ``isConnected``, ``tracking`` and ``stop``.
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
        "cameraTemperatureCelsius": _number(str(held.get("cameraTemperature")).removesuffix("°C")),
        "rightAscension": _right_ascension(held.get("ra")),
        "declination": _declination(held.get("dec")),
        "guidingRmsArcsec": guiding_rms_arcsec(
            held.get("guidingHistory"), time.time() if now_seconds is None else now_seconds
        ),
        "outsideTemperatureCelsius": _weather(held.get("temperature"), "°C"),
        "humidityPercent": _weather(held.get("humidity"), "%"),
        "stop": stop,
        "indiServer": server if is_connected else None,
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
    """Copy a snapshot without the position and guiding readings.

    Parameters
    ----------
    snapshot : `dict`
        A snapshot from `MonitorFeed.snapshot`.

    Returns
    -------
    rest : `dict`
        What is left, to tell a move from any other change.
    """
    telescope = {key: value for key, value in snapshot["telescope"].items() if key not in _FAST_FIELDS}
    return {**snapshot, "telescope": telescope}


class MonitorFeed:
    """Give the current status, sharing each job list read between phones."""

    def __init__(
        self,
        read_jobs: Callable[[], list[Any]],
        read_telescope: Callable[[], dict[str, Any] | None],
        read_stop: Callable[[], dict[str, Any] | None] = lambda: None,
        read_indi_server: Callable[[], tuple[str, int] | None] = lambda: None,
    ) -> None:
        """Keep the readers.

        Parameters
        ----------
        read_jobs : callable
            Lists the running jobs. It runs on a worker thread.
        read_telescope : callable
            Gives the telescope status the backend already holds, without
            asking the telescope.
        read_stop : callable, optional
            Gives the stop nobody asked for, or `None`, without asking the
            telescope.
        read_indi_server : callable, optional
            Gives the hostname and port of the INDI server in the settings,
            or `None`.
        """
        self._read_jobs = read_jobs
        self._read_telescope = read_telescope
        self._read_stop = read_stop
        self._read_indi_server = read_indi_server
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
        address = self._read_indi_server()
        return {
            "version": MONITOR_VERSION,
            "telescope": telescope_summary(
                self._read_telescope(),
                self._read_stop(),
                server=None if address is None else indi_server(*address),
            ),
            "jobs": self._jobs,
        }
