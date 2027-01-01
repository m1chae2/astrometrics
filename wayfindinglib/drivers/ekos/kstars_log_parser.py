"""Purpose: Read dithers and polar alignment results from a KStars text log.

Description: With logging on in Ekos, KStars writes one ``log_<time>.txt``
per run on the telescope computer. Each line starts with a local time and
a time-zone abbreviation, for example
``[2026-10-02T21:35:25.235 MDT INFO ][ org.kde.kstars.ekos.guide] - "..."``.
The guider logs each dither (a small deliberate move of the guide star
between exposures) in a fixed sequence of messages. This module turns that
sequence into one `DitherEvent` per dither, recording whether it worked and
how long the guider waited afterwards.

The messages it reads are:

1. ``Dithering by 2.5 pixels.`` starts the dither.
2. ``Warning: Dithering failed.`` means the guide star never reached its new
   position within the allowed tries. Guiding carries on anyway.
3. ``Post-dither settling for 30 seconds...`` is the wait before the next
   exposure may start.
4. ``Dithering completed successfully.`` ends the dither, whether or not
   step 2 happened.

Ekos's Polar Alignment Assistant, in the alignment module, writes what it
measured, as angles such as ``00° 42' 28"``:

1. ``Starting Polar Alignment Assistant process`` begins a run.
2. ``Polar Alignment Error:  <total>. Azimuth: <az>  Altitude: <alt>`` is the
   first measurement, after its three pictures.
3. ``PAA Refresh(n): Corrected az: <az> alt: <alt> total:  <total>`` follows
   each picture taken while the mount is being adjusted. The last one is what
   the mount was left with.
4. ``Stopping Polar Alignment Assistant process`` ends the run.
"""

import logging
import os
import re
from datetime import UTC, datetime, timedelta, timezone

from wayfindinglib.drivers.ekos.analyze_log_parser import UTC_OFFSET_HOURS_BY_ABBREVIATION
from wayfindinglib.models.session.live_session_status import DitherEvent

logger = logging.getLogger(__name__)

_LINE_PATTERN = re.compile(r"^\[(?P<time>\d{4}-\d{2}-\d{2}T[\d:.]+) (?P<zone>[A-Z]{2,4}) [A-Z]+ ?\]")
"""The start of a KStars log line: local time, then a zone abbreviation."""

_ANGLE = r"\s*(-?)\s*(\d+)\D+?(\d+)'\s*([\d.]+)"
"""An angle as Ekos writes it: sign, degrees, minutes and seconds."""

_FIRST_ERROR_PATTERN = re.compile(rf"Polar Alignment Error:{_ANGLE}.*?Azimuth:{_ANGLE}.*?Altitude:{_ANGLE}")
_REFRESH_PATTERN = re.compile(rf"PAA Refresh\(\d+\): Corrected az:{_ANGLE}.*?alt:{_ANGLE}.*?total:{_ANGLE}")
_PAA_START = "Starting Polar Alignment Assistant process"
_PAA_STOP = "Stopping Polar Alignment Assistant process"

_DITHER_START_PATTERN = re.compile(r"Dithering by (?P<amplitude>[\d.]+) pixels")
_SETTLE_PATTERN = re.compile(r"Post-dither settling for (?P<seconds>[\d.]+) seconds")


def _line_to_epoch(time_text: str, zone_abbreviation: str) -> float | None:
    """Convert a log line's local time to seconds since the Unix epoch.

    Parameters
    ----------
    time_text : `str`
        The ISO-style local time, for example ``2026-10-02T21:35:25.235``.
    zone_abbreviation : `str`
        The zone abbreviation that followed it, for example ``MDT``.

    Returns
    -------
    epoch_seconds : `float` or `None`
        The instant in UTC seconds, or `None` if the zone or time is
        unreadable.
    """
    offset_hours = UTC_OFFSET_HOURS_BY_ABBREVIATION.get(zone_abbreviation)
    if offset_hours is None:
        return None
    try:
        local_time = datetime.fromisoformat(time_text)
    except ValueError:
        return None
    return local_time.replace(tzinfo=timezone(timedelta(hours=offset_hours))).astimezone(UTC).timestamp()


def parse_dither_events(file_path: str) -> list[DitherEvent]:
    """Read every dither from one KStars text log.

    Parameters
    ----------
    file_path : `str`
        Path to a ``log_*.txt`` file.

    Returns
    -------
    events : `list` [`DitherEvent`]
        One event per dither, in time order. Empty if the file is missing
        or holds no dithers. A dither the log cuts off (the file ends
        before its last message) keeps `succeeded=None`.
    """
    if not os.path.isfile(file_path):
        return []
    events: list[DitherEvent] = []
    current: DitherEvent | None = None
    with open(file_path, "rb") as log_file:
        lines = log_file.read().decode("utf-8", errors="replace").replace("\x00", "").split("\n")

    for line in lines:
        if "org.kde.kstars.ekos.guide" not in line:
            continue
        header = _LINE_PATTERN.match(line)
        if header is None:
            continue
        timestamp = _line_to_epoch(header.group("time"), header.group("zone"))
        if timestamp is None:
            continue

        start_match = _DITHER_START_PATTERN.search(line)
        if start_match is not None:
            current = DitherEvent(timestamp=timestamp, amplitude_px=float(start_match.group("amplitude")))
            events.append(current)
        elif current is None:
            continue
        elif "Dithering failed" in line:
            current.succeeded = False
        elif (settle_match := _SETTLE_PATTERN.search(line)) is not None:
            current.settle_s = float(settle_match.group("seconds"))
        elif "Dithering completed successfully" in line:
            if current.succeeded is None:
                current.succeeded = True
            current.duration_s = timestamp - current.timestamp
            current = None
    return events


def _arcsec(sign: str, degrees: str, minutes: str, seconds: str) -> float:
    """Turn an angle of the log into arcseconds.

    Returns
    -------
    arcsec : `float`
        The angle, negative when the log puts a minus before it.
    """
    value = int(degrees) * 3600.0 + int(minutes) * 60.0 + float(seconds)
    return -value if sign else value


def _measurement(line: str) -> dict[str, float] | None:
    """Read the errors a line of the assistant gives, when it gives them.

    Returns
    -------
    errors : `dict` or `None`
        ``total_error_arcsec``, ``az_error_arcsec`` and ``alt_error_arcsec``.
    """
    if match := _REFRESH_PATTERN.search(line):
        angles = [_arcsec(*match.groups()[start : start + 4]) for start in (0, 4, 8)]
        azimuth, altitude, total = angles
    elif match := _FIRST_ERROR_PATTERN.search(line):
        angles = [_arcsec(*match.groups()[start : start + 4]) for start in (0, 4, 8)]
        total, azimuth, altitude = angles
    else:
        return None
    return {"total_error_arcsec": total, "az_error_arcsec": azimuth, "alt_error_arcsec": altitude}


def parse_polar_alignments(file_path: str) -> list[dict[str, float]]:
    """Read what each run of the Polar Alignment Assistant ended with.

    Parameters
    ----------
    file_path : `str`
        Path to a ``log_*.txt`` file.

    Returns
    -------
    runs : `list` [`dict`]
        One for each run that measured something, in time order:
        ``timestamp``, when the run began by the telescope computer's clock,
        in Unix seconds, and ``total_error_arcsec``, ``az_error_arcsec`` and
        ``alt_error_arcsec`` of its last measurement, after the refreshes or,
        with none, the first. Empty if the file is missing.
    """
    if not os.path.isfile(file_path):
        return []
    runs: list[dict[str, float]] = []
    started: float | None = None
    last: dict[str, float] | None = None
    with open(file_path, "rb") as log_file:
        for raw in log_file:
            # A log holds hundreds of thousands of other lines.
            if b"org.kde.kstars.ekos.align" not in raw:
                continue
            line = raw.decode("utf-8", errors="replace")
            header = _LINE_PATTERN.match(line)
            timestamp = None if header is None else _line_to_epoch(header.group("time"), header.group("zone"))
            if timestamp is None:
                continue
            if _PAA_START in line or _PAA_STOP in line:
                if last is not None:
                    runs.append(last)
                started, last = (timestamp if _PAA_START in line else None), None
            elif errors := _measurement(line):
                # A log that begins inside a run has no start line.
                started = timestamp if started is None else started
                last = {"timestamp": started, **errors}
    if last is not None:
        runs.append(last)
    return runs
