"""Purpose: Follow the guiding going on now.

Description: `LiveGuidingMonitor` keeps the newest guide samples and the
running guiding error. Each new sample's root-mean-square (RMS) error
over the kept samples is the usual measure of guiding accuracy, in
arcseconds. When a guider reports its own RMS (PHD2 does), that value
is kept.

The monitor is fed through the active guiding driver
(`ControlContext.guiding_driver`): `poll` reads what the guider (PHD2, or
KStars/Ekos through the mount's pulses) measured since the last call. It
writes nothing to the database, so a status read may call it, as
`observatory.get_status(parts=["guiding"]).guiding` does.
`record_new_samples` stores the samples, labelled with where they came
from. The recorder that hears of new samples calls it
(`external_alignment.ExternalRecorder`).
"""

from __future__ import annotations

import itertools
import logging
import math
import statistics
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from pydantic import Field

from astrometricslib.parameters import (
    EquipmentKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
    WhenMissing,
    factor_for,
    resolve_parameter,
)
from wayfindinglib.drivers.guide_pulses import rms_arcsec
from wayfindinglib.drivers.phd2.phd2_events import SettlingSample
from wayfindinglib.models.session.telemetry import (
    GuidingSample,
    GuidingSampleSource,
    GuidingStats,
    LiveGuidingStatus,
)
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = [
    "LiveGuidingMonitor",
    "poll",
    "record_new_samples",
]

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 100
"""How many of the newest samples the monitor keeps. The running error is
taken over these, but only those of the present guiding run. 100 is what
PHD2's own graph shows unless its user changes it."""

RUN_GAP_MINIMUM_SECONDS = 20.0
"""A pause between samples of at least this long can start a new guiding run.
The shortest stop and start seen with PHD2 took 27 seconds."""

RUN_GAP_FRAMES = 5
"""A new run also needs a pause of at least this many usual sample spacings,
so a long guide exposure is not taken for a pause."""

UNRECORDED_LIMIT = 1000
"""How many samples may wait to be recorded. The backend records them at least
every 10 s. A program that never records them keeps only the newest."""

ACTIVE_WINDOW_SECONDS = TunedParameter(
    name="wayfinding.active_window_seconds",
    default=factor_for(5.0, RunBasis.GUIDE_CYCLE_SECONDS),
    unit="× guide cycle",
    description="A guide sample newer than this means another guider is guiding now.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.MOUNT}),
    register_entry="WAY-D140",
    when_missing=WhenMissing.REFUSE,
    basis=RunBasis.GUIDE_CYCLE_SECONDS,
    reference_value=5.0,
)
"""A sample newer than this means another guider is guiding now."""


class _LiveStatus(LiveGuidingStatus):
    """The live status with what the guider is doing."""

    state: str | None = None
    """``"calibrating"``, ``"settling"``, ``"guiding"``, ``"lost"``, or `None`
    when it does not guide or that is not known."""
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    """What the guider warns about: ``code``, its own ``text`` and ``since``
    (Unix seconds) of each."""


class LiveGuidingMonitor:
    """The newest guide samples and the running RMS."""

    def __init__(self) -> None:
        """Start with no samples."""
        self._lock = threading.Lock()
        self._history: deque[GuidingSample] = deque(maxlen=HISTORY_LIMIT)
        self._unrecorded: deque[tuple[GuidingSample, str | None]] = deque(maxlen=UNRECORDED_LIMIT)
        self._stats = GuidingStats()
        self._run_start = -math.inf
        # When PHD2's newest sample came here. Its own time is that of the
        # telescope computer, whose clock can be wrong.
        self._came_at: float | None = None
        self.exposure_s = 1.0
        # What the guider says it does: "" for not guiding, `None` when it
        # says nothing.
        self.guider_state: str | None = None
        self.guider_warnings: list[dict[str, Any]] = []

    def add(self, samples: list[GuidingSample]) -> None:
        """Add new samples and update the running error.

        A sample without its own RMS gets the RMS of the kept samples of
        its guiding run up to and including it, rounded to a thousandth of
        an arcsecond. A long pause starts a new run (see `_starts_run`), so
        the error of an earlier run or of a slew does not stay in the number.
        A sample taken while the guider settles is kept but not counted, and
        gets no error of its own.

        Parameters
        ----------
        samples : `list` [`GuidingSample`]
            New samples, oldest first.
        """
        with self._lock:
            for sample in samples:
                if self._starts_run(sample):
                    self._run_start = sample.time
                    self._stats = GuidingStats()
                self._history.append(sample)
                if isinstance(sample, SettlingSample):
                    continue
                run = [
                    item
                    for item in self._history
                    if item.time >= self._run_start and not isinstance(item, SettlingSample)
                ]
                if sample.rms_ra is None:
                    sample.rms_ra = round(rms_arcsec(item.dra for item in run), 3)
                if sample.rms_dec is None:
                    sample.rms_dec = round(rms_arcsec(item.ddec for item in run), 3)
                self._stats.rms_ra = sample.rms_ra
                self._stats.rms_dec = sample.rms_dec
                self._stats.rms_total = math.hypot(sample.rms_ra, sample.rms_dec)
                if sample.snr is not None:
                    self._stats.snr = sample.snr
                if sample.star_mass is not None:
                    self._stats.star_mass = sample.star_mass

    def _starts_run(self, sample: GuidingSample) -> bool:
        """Say whether a sample comes after a pause that ended a guiding run.

        Parameters
        ----------
        sample : `GuidingSample`
            The sample about to be kept.

        Returns
        -------
        starts : `bool`
            `True` for the first sample, and after a pause longer than both
            `RUN_GAP_MINIMUM_SECONDS` and `RUN_GAP_FRAMES` usual spacings of
            the present run.
        """
        if not self._history:
            return True
        times = [item.time for item in self._history if item.time >= self._run_start]
        spacings = [later - earlier for earlier, later in itertools.pairwise(times)]
        usual = statistics.median(spacings) if spacings else 0.0
        return sample.time - times[-1] > max(RUN_GAP_MINIMUM_SECONDS, RUN_GAP_FRAMES * usual)

    def add_external(self, samples: list[GuidingSample], source: str | None) -> None:
        """Add another guider's samples, and keep them to be recorded.

        Parameters
        ----------
        samples : `list` [`GuidingSample`]
            New samples, oldest first.
        source : `str` or `None`
            Where they came from.
        """
        self.add(samples)
        with self._lock:
            self._came_at = time.time() if source == GuidingSampleSource.PHD2_LIVE.value else None
            self._unrecorded.extend((sample, source) for sample in samples)

    def take_unrecorded(self) -> list[tuple[GuidingSample, str | None]]:
        """Return and clear the samples that were not recorded yet.

        Returns
        -------
        samples : `list` [`tuple` [`GuidingSample`, `str` or `None`]]
            Each sample with its source, oldest first.
        """
        with self._lock:
            samples = list(self._unrecorded)
            self._unrecorded.clear()
        return samples

    def status(self, now: float | None = None, camera_gain: float | None = None) -> LiveGuidingStatus:
        """Report the guiding going on now.

        Parameters
        ----------
        now : `float`, optional
            The current Unix time. The clock when omitted.
        camera_gain : `float`, optional
            The gain the guide camera reports, for when another program
            guides. `None` when it is not known.

        Returns
        -------
        status : `LiveGuidingStatus`
            Guiding counts as active while the guider's newest sample is
            under `ACTIVE_WINDOW_SECONDS` old.
        """
        now = time.time() if now is None else now
        with self._lock:
            history = list(self._history)
            stats = self._stats.model_copy()
            came_at = self._came_at
        # PHD2's samples are aged by when they came.
        recent = bool(history) and (
            now - (history[-1].time if came_at is None else came_at)
            < resolve_parameter(ACTIVE_WINDOW_SECONDS).value
        )
        state = self.guider_state
        if state is None and recent:
            state = "guiding"
        return _LiveStatus(
            state=state or None,
            warnings=list(self.guider_warnings),
            is_guiding=recent,
            stats=stats,
            history=history,
            exposure_s=self.exposure_s,
            gain=camera_gain,
        )


def poll(context: ControlContext) -> None:
    """Read another guider's new samples into the monitor. A read.

    Nothing is stored; see `record_new_samples`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guiding driver and the monitor.
    """
    monitor = context.live_guiding
    driver = context.guiding_driver
    reading = hardware_operations._run_sync(driver.read_samples())
    ask_state = getattr(driver, "guiding_state", None)
    monitor.guider_state = None if ask_state is None else ask_state()
    ask_warnings = getattr(driver, "guider_warnings", None)
    monitor.guider_warnings = [] if ask_warnings is None else ask_warnings()
    if reading.samples:
        monitor.add_external(reading.samples, reading.source.value if reading.source else None)


def record_new_samples(context: ControlContext) -> None:
    """Store what another guider measured since the last call.

    Takes in the newest samples first, then stores every one that a status
    read or this call took in and that was not stored yet.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guiding driver, the monitor and the log database.
    """
    poll(context)
    samples = context.live_guiding.take_unrecorded()
    if not samples:
        return
    target_name = hardware_operations.mount_status(context).target_name
    context.records.record_guiding_samples([
        {**sample.model_dump(), "target_name": target_name, "source": source} for sample, source in samples
    ])
