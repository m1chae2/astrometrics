"""Purpose: Say how the telescope computer and its power did, night by night.

Description: Three things copied from the telescope computer are read here:

* its own log (the journal): low-voltage warnings, USB devices that dropped
  out, and restarts of the computer;
* the names of the Ekos and PHD2 log files: each file is one start of the
  program, so a second one in a night is a restart;
* the file of the recorder (``drivers/health_recorder.sh``), which the app
  puts there (`observatory.control.computer_setup`): supply voltage, energy
  used and processor temperature.

The computer has no clock of its own, so its times can be wrong until it
reaches a time server. Each log entry also says how long the computer had been
running. The last entry of a start of the computer gives the difference
between that and the clock, and every time of that start is worked out from
it. A start that never reached a time server stays wrong.

`collect_health` copies, reads and stores one record per night in
``wayfinding.db``. A night keeps what was stored when a later copy cannot read
it again.
"""

from __future__ import annotations

import glob
import itertools
import json
import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from wayfindinglib.models.session.equipment_performance import HealthEvent, NightHealth
from wayfindinglib.shared.camera_profiles import find_camera

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "JOURNAL_STARTS_READ",
    "Journal",
    "Sample",
    "collect_health",
    "night_health",
    "parse_journal",
    "parse_samples",
    "program_starts",
]

logger = logging.getLogger(__name__)

JOURNAL_STARTS_READ = 8
"""How many of the computer's last starts are read from its journal."""

_DISCONNECTED = re.compile(r"^usb (\S+): USB disconnect")
_PRODUCT = re.compile(r"^usb (\S+): Product: (.+)$")
_LOW_VOLTAGE = re.compile(r"under-?voltage detected", re.IGNORECASE)
_EKOS_LOG = re.compile(r"ekos-(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})\.analyze$")
_PHD2_LOG = re.compile(r"PHD2_GuideLog_(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})\.txt$")

_DEVICE_MARKS = (
    ("eaf", "Focuser"),
    ("efw", "Filter wheel"),
    ("ppb", "Power box"),
    ("pegasus", "Power box"),
)
"""Words in a USB product name that say what the device is."""


@dataclass(frozen=True)
class Start:
    """One start of the telescope computer, as its journal holds it.

    Attributes
    ----------
    start_id : `str`
        The id the computer gave this start, without dashes.
    began, ended : `float`
        When it started and when its last log entry was written, in seconds
        since 1970, corrected for a wrong clock.
    lines : `tuple`
        The matching log lines: seconds since the start, and the message.
    """

    start_id: str
    began: float
    ended: float
    lines: tuple[tuple[float, str], ...]


@dataclass(frozen=True)
class Journal:
    """The starts of the computer that were read, oldest first."""

    starts: tuple[Start, ...]


@dataclass(frozen=True)
class Sample:
    """One line of the recorder's file.

    Attributes
    ----------
    clock_s : `float`
        The computer's clock, in seconds since 1970.
    running_s : `float`
        How long the computer had been running.
    start_id : `str`
        The id of that start, without dashes.
    voltage_v, energy_wh, temperature_c : `float` or `None`
        The readings. The energy is the power box's running count.
    """

    clock_s: float
    running_s: float
    start_id: str
    voltage_v: float | None
    energy_wh: float | None
    temperature_c: float | None


def parse_journal(text: str) -> Journal | None:
    """Read the journal lines that the telescope computer sent.

    Parameters
    ----------
    text : `str`
        The word ``JOURNAL``, then one JSON log entry per line. An entry
        without a message only says when a start's log ends.

    Returns
    -------
    journal : `Journal` or `None`
        `None` when the computer did not let its journal be read.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "JOURNAL":
        return None
    newest: dict[str, tuple[float, float]] = {}
    messages: dict[str, list[tuple[float, str]]] = {}
    for line in lines[1:]:
        try:
            entry = json.loads(line)
            start_id = str(entry["_BOOT_ID"]).replace("-", "")
            running = int(entry["__MONOTONIC_TIMESTAMP"]) / 1e6
            clock = int(entry["__REALTIME_TIMESTAMP"]) / 1e6
        except KeyError, TypeError, ValueError:
            continue
        if start_id not in newest or running >= newest[start_id][0]:
            newest[start_id] = (running, clock)
        if isinstance(entry.get("MESSAGE"), str):
            messages.setdefault(start_id, []).append((running, entry["MESSAGE"]))
    starts = [
        Start(
            start_id=start_id,
            began=clock - running,
            ended=clock,
            lines=tuple(sorted(messages.get(start_id, []))),
        )
        for start_id, (running, clock) in newest.items()
    ]
    return Journal(starts=tuple(sorted(starts, key=lambda start: start.began)))


def parse_samples(lines: Iterable[str]) -> list[Sample]:
    """Read the lines of the recorder's file.

    Parameters
    ----------
    lines : `~collections.abc.Iterable` [`str`]
        ``clock,running,start id,volts,watt hours,degrees``. A reading that
        was not available is empty.

    Returns
    -------
    samples : `list` [`Sample`]
        The lines that could be read.
    """
    samples = []
    for line in lines:
        parts = line.strip().split(",")
        if len(parts) != 6:
            continue
        try:
            values = [None if not part else float(part) for part in (*parts[:2], *parts[3:])]
        except ValueError:
            continue
        clock, running, voltage, energy, temperature = values
        if clock is None or running is None:
            continue
        samples.append(Sample(clock, running, parts[2].replace("-", ""), voltage, energy, temperature))
    return samples


def program_starts(logs_dir: str) -> list[tuple[float, str]]:
    """Find when KStars and PHD2 started, from the names of their log files.

    Parameters
    ----------
    logs_dir : `str`
        The folder of the copied logs.

    Returns
    -------
    starts : `list` [`tuple` [`float`, `str`]]
        The moment, in seconds since 1970, and the event a second start of a
        night is (``kstars_restart`` or ``phd2_restart``), oldest first.
    """
    found = []
    for path in glob.glob(os.path.join(logs_dir, "*")):
        for pattern, kind in ((_EKOS_LOG, "kstars_restart"), (_PHD2_LOG, "phd2_restart")):
            match = pattern.search(os.path.basename(path))
            if not match:
                continue
            day, hour, minute, second = match.groups()
            moment = datetime.fromisoformat(f"{day}T{hour}:{minute}:{second}")
            found.append((moment.timestamp(), kind))
    return sorted(found)


def _nights_between(began: float, ended: float) -> list[str]:
    """List the observing nights that a stretch of time touches.

    Returns
    -------
    nights : `list` [`str`]
        The nights, oldest first.
    """
    first = date.fromisoformat(observing_night_id(began))
    last = date.fromisoformat(observing_night_id(max(began, ended)))
    return [(first + timedelta(days=step)).isoformat() for step in range((last - first).days + 1)]


def _journal_events(journal: Journal, device_words: Callable[[str | None], str | None]) -> list[HealthEvent]:
    """Find the events the journal holds.

    Returns
    -------
    events : `list` [`HealthEvent`]
        Low voltage, lost devices and restarts of the computer.
    """
    events = []
    previous: Start | None = None
    for start in journal.starts:
        # A start is a restart when the computer was already running that
        # night. Switching it on for the night is not one.
        if previous is not None and observing_night_id(previous.ended) == observing_night_id(start.began):
            events.append(HealthEvent(time=datetime.fromtimestamp(start.began, UTC), kind="computer_restart"))
        previous = start
        products: dict[str, str] = {}
        for running, message in start.lines:
            moment = datetime.fromtimestamp(start.began + running, UTC)
            if product := _PRODUCT.match(message):
                products[product.group(1)] = product.group(2).strip()
            elif lost := _DISCONNECTED.match(message):
                events.append(HealthEvent(
                    time=moment, kind="device_lost", device=device_words(products.get(lost.group(1)))
                ))  # fmt: skip
            elif _LOW_VOLTAGE.search(message):
                events.append(HealthEvent(time=moment, kind="low_voltage"))
    return events


def _energy_used(counts: Sequence[float]) -> float | None:
    """Add up the energy from the power box's running count.

    The count starts again from zero when the power box loses power, so a
    count lower than the one before it is all new energy.

    Returns
    -------
    energy_wh : `float` or `None`
        The energy between the first and last reading; `None` without two.
    """
    if len(counts) < 2:
        return None
    used = sum(after - before if after >= before else after for before, after in itertools.pairwise(counts))
    return round(used, 1)


def night_health(
    journal: Journal | None,
    samples: Sequence[Sample],
    starts: Sequence[tuple[float, str]],
    device_words: Callable[[str | None], str | None],
) -> dict[str, NightHealth]:
    """Put each night's record together.

    Parameters
    ----------
    journal : `Journal` or `None`
        The computer's journal; `None` when it could not be read.
    samples : `~collections.abc.Sequence` [`Sample`]
        The recorder's readings.
    starts : `~collections.abc.Sequence`
        The program starts, from `program_starts`.
    device_words : `~collections.abc.Callable`
        Names a USB product in the words the screen shows.

    Returns
    -------
    nights : `dict` [`str`, `NightHealth`]
        The record of each night that the journal or the recorder covers.
    """
    began = {start.start_id: start.began for start in journal.starts} if journal else {}
    by_night: dict[str, list[tuple[float, Sample]]] = {}
    for sample in samples:
        moment = began[sample.start_id] + sample.running_s if sample.start_id in began else sample.clock_s
        by_night.setdefault(observing_night_id(moment), []).append((moment, sample))
    nights = set(by_night)
    events: list[HealthEvent] = []
    if journal is not None:
        for start in journal.starts:
            nights.update(_nights_between(start.began, start.ended))
        events = _journal_events(journal, device_words)
        by_program: dict[tuple[str, str], list[float]] = {}
        for moment, kind in starts:
            by_program.setdefault((observing_night_id(moment), kind), []).append(moment)
        events.extend(
            HealthEvent(time=datetime.fromtimestamp(moment, UTC), kind=kind)
            for (_, kind), moments in by_program.items()
            for moment in moments[1:]
        )
    records = {}
    for night in sorted(nights):
        readings = [sample for _, sample in sorted(by_night.get(night, []), key=lambda entry: entry[0])]
        voltages = [sample.voltage_v for sample in readings if sample.voltage_v]
        temperatures = [sample.temperature_c for sample in readings if sample.temperature_c is not None]
        records[night] = NightHealth(
            lowest_voltage_v=min(voltages, default=None),
            energy_used_wh=_energy_used([s.energy_wh for s in readings if s.energy_wh is not None]),
            highest_temperature_c=max(temperatures, default=None),
            events=None if journal is None else sorted(
                (event for event in events if observing_night_id(event.time.timestamp()) == night),
                key=lambda event: event.time,
            ),
        )  # fmt: skip
    return records


def _device_words(context: ControlContext, product: str | None) -> str | None:
    """Name a USB device as the screen calls it.

    Returns
    -------
    words : `str` or `None`
        ``Guide camera``, ``Main camera``, another kind of device, or the
        product's own name. `None` when the journal did not name it.
    """
    if not product:
        return None
    try:
        camera = find_camera(context.astrometrics, product)
        guide, main = context.active_guide_camera(), context.active_camera()
    except AstrometricsError as error:
        logger.debug("Could not tell which camera %s is: %s", product, error)
        camera = guide = main = None
    if camera is not None:
        if guide is not None and camera.name == guide.name:
            return "Guide camera"
        if main is not None and camera.name == main.name:
            return "Main camera"
    return next((words for mark, words in _DEVICE_MARKS if mark in product.lower()), product)


def _merged(new: NightHealth, stored: str | None) -> NightHealth:
    """Keep a stored value that a later copy could not read again.

    Returns
    -------
    health : `NightHealth`
        The new record, with the gaps filled from the stored one.
    """
    if stored is None:
        return new
    old = NightHealth.model_validate_json(stored)
    return new.model_copy(
        update={name: getattr(old, name) for name in NightHealth.model_fields if getattr(new, name) is None}
    )


def collect_health(context: ControlContext, logs_dir: str) -> list[str]:
    """Copy the computer's health data and store one record per night.

    Nothing on the telescope computer is changed. A journal or a recorder
    file that cannot be read is left out.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote driver and the records.
    logs_dir : `str`
        The folder of the copied logs.

    Returns
    -------
    nights : `list` [`str`]
        The nights whose record was worked out.
    """
    driver = context.remote_transfer_driver
    read_journal = getattr(driver, "read_health_journal", None)
    download_record = getattr(driver, "download_health_record", None)
    if read_journal is None or download_record is None:
        return []
    text = ""
    record_dir = os.path.join(logs_dir, "health")
    try:
        text = read_journal(JOURNAL_STARTS_READ)
        download_record(record_dir)
    except (AstrometricsError, OSError) as error:
        logger.info("The telescope computer's health data was not copied: %s", error)
    journal = parse_journal(text) if isinstance(text, str) else None
    samples: list[Sample] = []
    for path in sorted(glob.glob(os.path.join(record_dir, "health*.csv"))):
        with open(path, encoding="utf-8", errors="replace") as handle:
            samples.extend(parse_samples(handle))
    records = night_health(
        journal, samples, program_starts(logs_dir), lambda product: _device_words(context, product)
    )
    if not records:
        return []
    stored: Mapping[str, str] = context.records.get_night_health_records()
    # With as many starts as were asked for, the oldest one's first night may
    # have had an earlier start that was not read.
    partial = None
    if journal is not None and len(journal.starts) >= JOURNAL_STARTS_READ:
        partial = observing_night_id(journal.starts[0].began)
    for night, health in records.items():
        if night == partial and night in stored:
            continue
        context.records.record_night_health(night, _merged(health, stored.get(night)).model_dump_json())
    return sorted(records)
