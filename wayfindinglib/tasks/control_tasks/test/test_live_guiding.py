"""Purpose: Tests for live guiding: the drivers, the RMS, and the guide loop.

Description: Covers the pieces that replaced the backend's guiding
service:

- the ``internal`` driver merges the right ascension and declination
  pulses of one correction and turns pulse lengths into sky motion at the
  guide rate, adding nothing;
- the ``phd2`` driver prefers PHD2's guide steps and falls back on the
  mount's pulses;
- `poll` adds the samples to the monitor, computes the RMS error and stores
  nothing; `record_new_samples` stores them labelled with their source
  (pulse estimates are never stored as measurements);
- `run_loop` with the ``simulator`` driver sends its pulses through the
  delegation-checked pulse command, stops when asked or when tracking is
  lost, and does not start when the mount does not track;
- the driver registry offers the three protocols.
"""

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from astrometricslib.exceptions import ConfigurationError, ConflictError
from wayfindinglib.drivers.indi.guiding_driver import IndiGuidingDriver, samples_from_pulses
from wayfindinglib.drivers.interfaces.guiding_driver import GuideCommands, GuidingReading
from wayfindinglib.drivers.interfaces.registry import build_guiding_driver_registry
from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver
from wayfindinglib.drivers.phd2.phd2_events import SettlingSample
from wayfindinglib.drivers.simulators.guiding_simulator import SimulatedGuidingDriver
from wayfindinglib.models.session.telemetry import GuidingSample
from wayfindinglib.tasks.control_tasks import hardware_operations, live_guiding


def _session(pulses: list[dict[str, float]]) -> MagicMock:
    """Build an INDI session stand-in that reports some guide pulses.

    Returns
    -------
    session : `unittest.mock.MagicMock`
        Its `drain_external_pulses` returns `pulses` once, then nothing.
    """
    session = MagicMock()
    session.drain_external_pulses.side_effect = [pulses, []]
    return session


def _context(driver: Any) -> SimpleNamespace:
    """Build the parts of a `ControlContext` live guiding reads.

    Returns
    -------
    context : `types.SimpleNamespace`
        The driver, a fresh monitor and a recording log database.
    """
    return SimpleNamespace(
        guiding_driver=driver, live_guiding=live_guiding.LiveGuidingMonitor(), records=MagicMock()
    )


@pytest.fixture
def mount(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace the mount reads and the guide commands with recorders.

    Returns
    -------
    mount : `dict` [`str`, `Any`]
        ``tracking`` (the states to report, last one repeats), ``pulses``
        and ``exposures`` sent.
    """
    state: dict[str, Any] = {"tracking": ["Tracking"], "pulses": [], "exposures": []}

    def mount_status(context: Any) -> SimpleNamespace:
        """Report the next tracking state and a target name.

        Returns
        -------
        status : `types.SimpleNamespace`
            ``tracking_status`` and ``target_name``.
        """
        tracking = state["tracking"].pop(0) if len(state["tracking"]) > 1 else state["tracking"][0]
        return SimpleNamespace(tracking_status=tracking, target_name="M31")

    monkeypatch.setattr(hardware_operations, "mount_status", mount_status)
    monkeypatch.setattr(hardware_operations, "connect", lambda context: True)
    monkeypatch.setattr(
        hardware_operations,
        "pulse",
        lambda context, direction, ms: state["pulses"].append((direction, ms)) or True,
    )
    monkeypatch.setattr(
        hardware_operations,
        "guide_expose",
        lambda context, seconds, gain: state["exposures"].append((seconds, gain)) or True,
    )
    return state


def test_pulse_estimates_are_the_pulse_length_times_the_guide_rate() -> None:
    """250 ms west and 100 ms north become exactly 1.88 and 0.752 arcsec."""
    (sample,) = samples_from_pulses([{"time": 1.0, "pulse_w": 250.0, "pulse_n": 100.0}])
    assert sample.dra == pytest.approx(1.88)
    assert sample.ddec == pytest.approx(0.752)
    assert sample.snr is None


def test_an_axis_with_no_pulse_has_zero_estimate() -> None:
    """No drift is invented for an axis that received no pulse."""
    (sample,) = samples_from_pulses([{"time": 1.0, "pulse_w": 250.0}])
    assert sample.ddec == pytest.approx(0.0)


def test_close_pulses_merge_and_estimates_repeat() -> None:
    """Pulses 0.3 s apart are one correction; east and south are negative."""
    pulses = [{"time": 1.0, "pulse_e": 400.0}, {"time": 1.3, "pulse_s": 120.0}]
    first = samples_from_pulses(pulses)
    assert first == samples_from_pulses(pulses)
    (sample,) = first
    assert sample.dra == pytest.approx(-3.008)
    assert sample.ddec == pytest.approx(-0.902)


def test_poll_records_pulse_estimates_with_their_source(mount: dict) -> None:
    """Pulse samples are shown with an RMS, and later stored as estimates."""
    context = _context(IndiGuidingDriver(_session([{"time": 1.0, "pulse_w": 250.0}])))

    live_guiding.poll(context)

    status = context.live_guiding.status(now=2.0)
    assert status.is_guiding is True
    assert status.stats.rms_ra == pytest.approx(1.88)
    context.records.record_guiding_samples.assert_not_called()

    live_guiding.record_new_samples(context)
    (record,) = context.records.record_guiding_samples.call_args.args[0]
    assert record["source"] == "indi_pulse_estimate"
    assert record["target_name"] == "M31"
    assert record["dra"] == pytest.approx(1.88)


def test_phd2_steps_come_first_and_keep_their_own_rms(mount: dict) -> None:
    """PHD2's steps are used with PHD2's own RMS and stored as PHD2 data."""
    phd2 = MagicMock()
    phd2.guiding_state.return_value = "guiding"
    phd2.drain_guiding_samples.return_value = [
        GuidingSample(time=1.0, dra=0.25, ddec=-0.15, pulse_ra=45.0, pulse_dec=30.0, snr=28.5, rms_ra=0.18)
    ]
    context = _context(Phd2GuidingDriver(phd2, fallback=IndiGuidingDriver(_session([]))))

    live_guiding.poll(context)

    status = context.live_guiding.status(now=2.0)
    assert status.stats.rms_ra == pytest.approx(0.18)
    assert status.stats.rms_dec == pytest.approx(0.15)
    assert status.stats.snr == pytest.approx(28.5)
    context.guiding_driver.read_samples = AsyncMock(return_value=GuidingReading())
    live_guiding.record_new_samples(context)
    (record,) = context.records.record_guiding_samples.call_args.args[0]
    assert record["source"] == "phd2_live"


def test_phd2_falls_back_on_the_mounts_pulses(mount: dict) -> None:
    """With nothing from PHD2, the mount's pulses are read instead."""
    phd2 = MagicMock()
    phd2.drain_guiding_samples.return_value = []
    phd2.is_reachable.return_value = False
    context = _context(
        Phd2GuidingDriver(phd2, fallback=IndiGuidingDriver(_session([{"time": 1.0, "pulse_n": 100.0}])))
    )

    live_guiding.poll(context)

    assert len(context.live_guiding.status().history) == 1


def test_an_idle_guider_adds_nothing(mount: dict) -> None:
    """No pulses and no PHD2 steps give no samples and no record."""
    context = _context(IndiGuidingDriver(_session([])))

    live_guiding.poll(context)

    assert context.live_guiding.status().history == []
    assert context.live_guiding.status().is_guiding is False
    context.records.record_guiding_samples.assert_not_called()


def test_the_simulator_loop_guides_until_stopped(mount: dict) -> None:
    """The simulated loop exposes, sends gated pulses, and is not recorded."""
    driver = SimulatedGuidingDriver(IndiGuidingDriver(_session([])), random_source=np.random.default_rng(4))
    context = _context(driver)
    stop = threading.Event()
    cycles = {"count": 0}

    def sleep(seconds: float) -> None:
        """Count exposures; stop after five.

        Parameters
        ----------
        seconds : `float`
            Ignored.
        """
        cycles["count"] += 1
        if cycles["count"] >= 5:
            stop.set()

    live_guiding.run_loop(context, stop, exposure_s=2.0, gain=10.0, sleep=sleep)

    status = context.live_guiding.status()
    assert len(status.history) == 5
    assert mount["exposures"] == [(2.0, 10.0)] * 5
    assert all(direction in ("north", "south", "east", "west") for direction, _ in mount["pulses"])
    assert status.exposure_s == pytest.approx(2.0)
    assert status.stats.rms_total > 0
    context.records.record_guiding_samples.assert_not_called()


def test_the_loop_does_not_start_without_tracking(mount: dict) -> None:
    """A mount that never tracks refuses the loop with `ConflictError`."""
    mount["tracking"] = ["Idle"]
    context = _context(SimulatedGuidingDriver(IndiGuidingDriver(_session([]))))

    with pytest.raises(ConflictError, match="not tracking"):
        live_guiding.run_loop(context, threading.Event(), sleep=lambda seconds: None)
    assert context.live_guiding.running is False


def test_the_loop_stops_when_tracking_is_lost(mount: dict) -> None:
    """Three cycles in a row without tracking end the loop."""
    mount["tracking"] = ["Tracking", "Idle", "Idle", "Idle"]
    context = _context(SimulatedGuidingDriver(IndiGuidingDriver(_session([]))))

    live_guiding.run_loop(context, threading.Event(), sleep=lambda seconds: None)

    assert context.live_guiding.running is False
    assert mount["exposures"] == []


def test_phd2_and_internal_refuse_to_run_the_loop() -> None:
    """PHD2 runs its own loop; the internal guider cannot measure the star."""
    commands = GuideCommands(expose=lambda s, g: True, pulse=lambda d, ms: True, sleep=lambda s: None)
    with pytest.raises(ConflictError):
        asyncio.run(
            Phd2GuidingDriver(MagicMock(), IndiGuidingDriver(MagicMock())).run_cycle(1.0, None, commands)
        )
    with pytest.raises(ConfigurationError):
        asyncio.run(IndiGuidingDriver(MagicMock()).run_cycle(1.0, None, commands))


def test_the_registry_offers_the_three_protocols() -> None:
    """The guiding protocol setting can name phd2, internal or simulator."""
    assert set(build_guiding_driver_registry()) == {"phd2", "internal", "simulator"}


def _loop_context(driver: Any, authoritative: bool = True) -> SimpleNamespace:
    """Build a context that can start and stop this app's guide loop.

    Parameters
    ----------
    driver : `GuidingDriver`
        The guiding driver.
    authoritative : `bool`, optional
        Whether the policy lets `AUTOGUIDING` act.

    Returns
    -------
    context : `types.SimpleNamespace`
        The parts of a `ControlContext` `start_loop` and `stop_loop` use.
    """
    context = _context(driver)
    context.delegation_policy = lambda: SimpleNamespace(is_authoritative=lambda capability: authoritative)
    context.guide_loop_lock = threading.Lock()
    context.guide_loop_thread = None
    context.guide_loop_stop = None
    return context


def test_start_loop_runs_on_a_thread_until_stop_loop(mount: dict) -> None:
    """The loop starts at once, refuses a second start; stop ends it."""
    context = _loop_context(SimulatedGuidingDriver(IndiGuidingDriver(_session([]))))

    live_guiding.start_loop(context, exposure_s=0.01, sleep=lambda seconds: time.sleep(0.01))
    assert context.live_guiding.running is True
    with pytest.raises(ConflictError, match="already running"):
        live_guiding.start_loop(context, sleep=lambda seconds: None)

    live_guiding.stop_loop(context)
    assert not context.guide_loop_thread.is_alive()
    assert context.live_guiding.running is False


def test_start_loop_refuses_at_once_without_tracking(mount: dict) -> None:
    """A mount that does not track refuses before any thread starts."""
    mount["tracking"] = ["Idle"]
    context = _loop_context(SimulatedGuidingDriver(IndiGuidingDriver(_session([]))))

    with pytest.raises(ConflictError, match="not tracking"):
        live_guiding.start_loop(context, sleep=lambda seconds: None)
    assert context.guide_loop_thread is None


def test_monitor_mode_refuses_start_and_stop(mount: dict) -> None:
    """Without `AUTOGUIDING` authority neither call does anything."""
    from astrometricslib.exceptions import PermissionDeniedError

    context = _loop_context(SimulatedGuidingDriver(IndiGuidingDriver(_session([]))), authoritative=False)

    with pytest.raises(PermissionDeniedError):
        live_guiding.start_loop(context, sleep=lambda seconds: None)
    with pytest.raises(PermissionDeniedError):
        live_guiding.stop_loop(context)
    assert context.guide_loop_thread is None
    assert mount["exposures"] == []


def _reading(time: float, dra: float, ddec: float) -> GuidingSample:
    """Build a guide sample with no pulses.

    Returns
    -------
    sample : `GuidingSample`
        The sample.
    """
    return GuidingSample(time=time, dra=dra, ddec=ddec, pulse_ra=0.0, pulse_dec=0.0)


def test_a_pause_starts_the_running_error_again(mount: dict) -> None:
    """A large error before a slew does not stay in the next run's number."""
    monitor = live_guiding.LiveGuidingMonitor()
    monitor.add([_reading(time=float(t), dra=45.0, ddec=45.0) for t in range(0, 30, 3)])
    monitor.add([_reading(time=57.0, dra=1.0, ddec=-1.0), _reading(time=60.0, dra=1.0, ddec=1.0)])

    status = monitor.status(now=61.0)

    assert status.stats.rms_ra == pytest.approx(1.0)
    assert status.stats.rms_dec == pytest.approx(1.0)
    assert len(status.history) == 12


def test_long_guide_exposures_are_one_run(mount: dict) -> None:
    """Samples 30 s apart after others 30 s apart do not restart the window."""
    monitor = live_guiding.LiveGuidingMonitor()
    monitor.add([_reading(time=0.0, dra=3.0, ddec=0.0)])
    monitor.add([_reading(time=10.0, dra=3.0, ddec=0.0)])
    monitor.add([_reading(time=20.0, dra=3.0, ddec=0.0)])
    monitor.add([_reading(time=45.0, dra=1.0, ddec=0.0)])

    assert monitor.status(now=46.0).stats.rms_ra == pytest.approx((28 / 4) ** 0.5, abs=0.001)


def test_the_gain_is_the_cameras_while_another_program_guides(mount: dict) -> None:
    """Unknown stays unknown; the app's own loop reports the gain it uses."""
    monitor = live_guiding.LiveGuidingMonitor()

    assert monitor.status().gain is None
    assert monitor.status(camera_gain=50.0).gain == pytest.approx(50.0)
    monitor.start(1.0, 20.0)
    assert monitor.status(camera_gain=50.0).gain == pytest.approx(20.0)


def test_settling_samples_do_not_count_in_the_guiding_error() -> None:
    """The large errors while the guider settles never reach the number."""
    monitor = live_guiding.LiveGuidingMonitor()
    big = SettlingSample(time=100.0, dra=12.0, ddec=0.0, pulse_ra=0.0, pulse_dec=0.0)
    monitor.add([big])
    assert big.rms_ra is None
    assert monitor.status(now=100.0).stats.rms_total is None or monitor.status(now=100.0).stats.rms_total == 0
    good = GuidingSample(time=102.0, dra=1.0, ddec=0.0, pulse_ra=0.0, pulse_dec=0.0)
    monitor.add([good])
    assert good.rms_ra == pytest.approx(1.0)


def test_the_status_says_what_the_guider_does() -> None:
    """A guider's own word is reported; an empty one means not guiding."""
    monitor = live_guiding.LiveGuidingMonitor()
    monitor.guider_state = "calibrating"
    assert monitor.status(now=0.0).model_dump()["state"] == "calibrating"
    monitor.guider_state = ""
    assert monitor.status(now=0.0).model_dump()["state"] is None
