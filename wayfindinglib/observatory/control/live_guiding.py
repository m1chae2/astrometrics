"""Purpose: Follow the guiding going on now, and run this app's guide loop.

Description: `LiveGuidingMonitor` keeps the newest guide samples and the
running guiding error. Each new sample's root-mean-square (RMS) error
over the kept samples is the usual measure of guiding accuracy, in
arcseconds. When a guider reports its own RMS (PHD2 does), that value
is kept.

Two tasks feed the monitor, both through the active guiding driver
(`ControlContext.guiding_driver`):

- `poll` reads what another guider (PHD2, or KStars/Ekos through the
  mount's pulses) measured since the last call and adds it to the monitor.
  It writes nothing to the database, so a status read may call it:
  `observatory.get_status(parts=["guiding"]).guiding` does.
  `record_new_samples` stores the samples, labelled with where they came
  from. The recorder that hears of new samples calls it
  (`external_alignment.ExternalRecorder`).
- `run_loop` runs this app's own guide loop until asked to stop or until
  the mount stops tracking: one `run_cycle` of the driver after another.
  Every pulse goes through `hardware_operations.pulse`, so it needs
  `AUTOGUIDING` to be `AUTHORITATIVE`. `start_loop` and `stop_loop`, the
  work behind `observatory.guiding.start` and `stop`, run it on a thread the
  context keeps. The loop's samples are shown but
  not recorded, because only the simulator can run it today.
"""

from __future__ import annotations

import itertools
import logging
import math
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

from astrometricslib.exceptions import AstrometricsError, ConflictError, ExternalServiceError, HardwareError
from astrometricslib.parameters import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
    WhenMissing,
    factor_for,
    resolve_parameter,
)
from wayfindinglib.drivers.guide_pulses import rms_arcsec
from wayfindinglib.drivers.interfaces.guiding_driver import GuideCommands
from wayfindinglib.drivers.phd2.phd2_events import SettlingSample
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.telemetry import GuidingSample, GuidingStats, LiveGuidingStatus
from wayfindinglib.observatory.control import hardware_operations

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

__all__ = ["LiveGuidingMonitor", "poll", "record_new_samples", "run_loop", "start_loop", "stop_loop"]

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

TRACKING_CHECKS = TunedParameter(
    name="wayfinding.tracking_checks",
    default=5,
    unit="checks",
    description="How many times the loop checks that the mount tracks before it starts.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="WAY-D140",
    when_missing=WhenMissing.REFUSE,
)
"""How many times the loop checks that the mount tracks before it starts."""

TRACKING_RETRY_SECONDS = TunedParameter(
    name="wayfinding.tracking_retry_seconds",
    default=0.5,
    unit="seconds",
    description="Wait between the tracking checks.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="WAY-D140",
    when_missing=WhenMissing.REFUSE,
)
"""Wait between those checks."""

LOST_TRACKING_LIMIT = TunedParameter(
    name="wayfinding.lost_tracking_limit",
    default=3,
    unit="cycles",
    description="Cycles in a row without tracking after which the guide loop stops.",
    role=ParameterRole.HARDWARE_LIMIT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="WAY-D140",
    when_missing=WhenMissing.REFUSE,
)
"""Cycles in a row without tracking after which the loop stops."""

RETRY_SECONDS = 1.0
"""Wait after a cycle that could not run, before the next try."""


class _LiveStatus(LiveGuidingStatus):
    """The live status with what the guider is doing."""

    state: str | None = None
    """``"calibrating"``, ``"settling"``, ``"guiding"``, ``"lost"``, or `None`
    when it does not guide or that is not known."""


class LiveGuidingMonitor:
    """The newest guide samples, the running RMS and the loop's settings."""

    def __init__(self) -> None:
        """Start with no samples, no loop, a 1 second exposure and gain 0."""
        self._lock = threading.Lock()
        self._history: deque[GuidingSample] = deque(maxlen=HISTORY_LIMIT)
        self._unrecorded: deque[tuple[GuidingSample, str | None]] = deque(maxlen=UNRECORDED_LIMIT)
        self._stats = GuidingStats()
        self._run_start = -math.inf
        self.running = False
        self.exposure_s = 1.0
        self.gain = 0.0
        # What the guider says it does: "" for not guiding, `None` when it
        # says nothing.
        self.guider_state: str | None = None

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

    def start(self, exposure_s: float | None, gain: float | None) -> None:
        """Mark the loop as running, keep its settings and clear the samples.

        Parameters
        ----------
        exposure_s : `float` or `None`
            Guide exposure length. `None` keeps the last one.
        gain : `float` or `None`
            Guide camera gain. `None` keeps the last one.
        """
        with self._lock:
            if exposure_s is not None:
                self.exposure_s = exposure_s
            if gain is not None:
                self.gain = gain
            self._history.clear()
            self._stats = GuidingStats()
            self.running = True

    def stop(self) -> None:
        """Mark the loop as stopped."""
        self.running = False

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
            Guiding counts as active while the loop runs or while another
            guider's newest sample is under `ACTIVE_WINDOW_SECONDS` old.
        """
        now = time.time() if now is None else now
        with self._lock:
            history = list(self._history)
            stats = self._stats.model_copy()
        recent = bool(history) and now - history[-1].time < resolve_parameter(ACTIVE_WINDOW_SECONDS).value
        state = "guiding" if self.running else self.guider_state
        if state is None and recent:
            state = "guiding"
        return _LiveStatus(
            state=state or None,
            is_guiding=self.running or recent,
            stats=stats,
            history=history,
            exposure_s=self.exposure_s,
            gain=self.gain if self.running else camera_gain,
        )


def poll(context: ControlContext) -> None:
    """Read another guider's new samples into the monitor. A read.

    Nothing is stored; see `record_new_samples`. Does nothing while this
    app's own loop runs: its samples would mix with the loop's.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the guiding driver and the monitor.
    """
    monitor = context.live_guiding
    if monitor.running:
        return
    driver = context.guiding_driver
    reading = hardware_operations._run_sync(driver.read_samples())
    ask_state = getattr(driver, "guiding_state", None)
    monitor.guider_state = None if ask_state is None else ask_state()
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


def _tracking_status(context: ControlContext) -> str:
    """Read the mount's tracking state.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver.

    Returns
    -------
    status : `str`
        Such as ``"Tracking"``, ``"Idle"`` or ``"Parked"``.
    """
    return hardware_operations.mount_status(context).tracking_status


def _wait_for_tracking(context: ControlContext, sleep: Callable[[float], None]) -> None:
    """Wait briefly for the mount to report that it tracks.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the mount driver.
    sleep : `Callable` [[`float`], `None`]
        Waits between checks.

    Raises
    ------
    ConflictError
        If the mount does not track after `TRACKING_CHECKS` checks.
    """
    tracking_retry_seconds = resolve_parameter(TRACKING_RETRY_SECONDS).value
    status = "Unknown"
    for _ in range(resolve_parameter(TRACKING_CHECKS).value):
        status = _tracking_status(context)
        if status == "Tracking":
            return
        hardware_operations.connect(context)
        sleep(tracking_retry_seconds)
    raise ConflictError(
        f"Cannot start guiding: the mount is not tracking (status: {status}).", details={"status": status}
    )


def run_loop(
    context: ControlContext,
    stop: threading.Event,
    exposure_s: float | None = None,
    gain: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    check_tracking: bool = True,
) -> None:
    """Run this app's guide loop until `stop` is set or tracking is lost.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the policy and the monitor.
    stop : `threading.Event`
        Set it to end the loop after the current cycle.
    exposure_s : `float`, optional
        Guide exposure length. The last one used when omitted.
    gain : `float`, optional
        Guide camera gain. The last one used when omitted.
    sleep : `Callable` [[`float`], `None`], optional
        Waits; tests pass one that returns at once.
    check_tracking : `bool`, optional
        Wait for the mount to track first. `start_loop` has already done
        so and passes `False`.

    Notes
    -----
    Raises `ConflictError` if the mount does not track when the loop
    starts or the guiding driver runs its own loop (PHD2), and
    `ConfigurationError` if the guiding driver cannot run this loop.
    """
    if check_tracking:
        _wait_for_tracking(context, sleep)
    monitor = context.live_guiding
    monitor.start(exposure_s, gain)
    commands = GuideCommands(
        expose=lambda seconds, camera_gain: hardware_operations.guide_expose(context, seconds, camera_gain),
        pulse=lambda direction, duration_ms: hardware_operations.pulse(context, direction, duration_ms),
        sleep=sleep,
    )
    lost_tracking = 0
    lost_tracking_limit = resolve_parameter(LOST_TRACKING_LIMIT).value
    logger.info("Guide loop started: %s s exposures, gain %s", monitor.exposure_s, monitor.gain)
    try:
        while not stop.is_set():
            status = _tracking_status(context)
            if status != "Tracking":
                lost_tracking += 1
                if lost_tracking >= lost_tracking_limit:
                    logger.warning("Guide loop stopped: the mount stopped tracking (%s).", status)
                    return
                sleep(RETRY_SECONDS)
                continue
            lost_tracking = 0
            try:
                sample = hardware_operations._run_sync(
                    context.guiding_driver.run_cycle(monitor.exposure_s, monitor.gain, commands)
                )
            except (HardwareError, ExternalServiceError) as error:
                logger.warning("Guide cycle failed, retrying: %s", error)
                sleep(RETRY_SECONDS)
                continue
            if sample is None:
                logger.warning("The guide camera did not start an exposure; retrying.")
                sleep(RETRY_SECONDS)
                continue
            monitor.add([sample])
    finally:
        monitor.stop()
        logger.info("Guide loop finished")


def start_loop(
    context: ControlContext,
    exposure_s: float | None = None,
    gain: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Start this app's guide loop on a thread of its own.

    The checks run here, before the thread starts, so a refusal reaches
    the caller: monitor mode, a loop that already runs, and a mount that
    does not track. A failure later in the loop is logged by the thread.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the drivers, the policy, the monitor and the loop's thread.
    exposure_s : `float`, optional
        Guide exposure length in seconds. The last one used when omitted.
    gain : `float`, optional
        Guide camera gain. The last one used when omitted.
    sleep : `Callable` [[`float`], `None`], optional
        Waits; tests pass one that returns at once.

    Raises
    ------
    ConflictError
        If this app's guide loop already runs.

    Notes
    -----
    Raises `PermissionDeniedError` unless `AUTOGUIDING` is
    `AUTHORITATIVE`, and `ConflictError` if the mount does not track.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    with context.guide_loop_lock:
        thread = context.guide_loop_thread
        if thread is not None and thread.is_alive():
            raise ConflictError("This app's guide loop is already running.")
        _wait_for_tracking(context, sleep)
        stop = threading.Event()
        context.live_guiding.start(exposure_s, gain)

        def guide() -> None:
            """Run the loop; the top of a background thread."""
            try:
                run_loop(context, stop, exposure_s, gain, sleep, check_tracking=False)
            except AstrometricsError as error:
                logger.log(logging.getLevelName(error.log_level), "Guiding stopped: %s", error)
            except Exception:  # the top of a background thread: log it, never lose it
                logger.exception("Guide loop failed")
            finally:
                context.live_guiding.stop()

        context.guide_loop_stop = stop
        context.guide_loop_thread = threading.Thread(target=guide, name="guiding", daemon=True)
        context.guide_loop_thread.start()


def stop_loop(context: ControlContext, timeout_s: float = 5.0) -> None:
    """Stop this app's guide loop and wait for its thread to end.

    Monitor mode refuses a stop too (user decision of 2026-10-24, issue
    #95, decision U4), so the loop is left alone unless the capability is
    `AUTHORITATIVE`. Stopping when no loop runs does nothing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the policy and the loop's thread.
    timeout_s : `float`, optional
        Longest wait for the thread to end, in seconds.

    Notes
    -----
    Raises `PermissionDeniedError` unless `AUTOGUIDING` is
    `AUTHORITATIVE`.
    """
    hardware_operations.require_authoritative(context, ObservatoryCapability.AUTOGUIDING)
    with context.guide_loop_lock:
        stop, thread = context.guide_loop_stop, context.guide_loop_thread
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout_s)
