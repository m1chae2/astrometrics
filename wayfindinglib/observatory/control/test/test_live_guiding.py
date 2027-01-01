"""Purpose: Tests for live guiding: the drivers and the RMS.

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
- the driver registry offers the three protocols.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from wayfindinglib.drivers.indi.guiding_driver import IndiGuidingDriver, samples_from_pulses
from wayfindinglib.drivers.interfaces.guiding_driver import GuidingReading
from wayfindinglib.drivers.interfaces.registry import build_guiding_driver_registry
from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver
from wayfindinglib.drivers.phd2.phd2_events import SettlingSample
from wayfindinglib.models.session.telemetry import GuidingSample
from wayfindinglib.observatory.control import hardware_operations, live_guiding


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


def test_the_registry_offers_the_three_protocols() -> None:
    """The guiding protocol setting can name phd2, internal or simulator."""
    assert set(build_guiding_driver_registry()) == {"phd2", "internal", "simulator"}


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
    """Unknown stays unknown."""
    monitor = live_guiding.LiveGuidingMonitor()

    assert monitor.status().gain is None
    assert monitor.status(camera_gain=50.0).gain == pytest.approx(50.0)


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


def test_the_status_carries_what_the_guider_warns_about(mount: dict) -> None:
    """The backend words it from the code."""
    warnings = [{"code": "ra_correction", "text": "PHD2 is not able ...", "since": 5.0}]
    driver = MagicMock()
    driver.read_samples = AsyncMock(return_value=GuidingReading(samples=[], source=None))
    driver.guiding_state.return_value = "guiding"
    driver.guider_warnings.return_value = warnings
    context = _context(driver)

    live_guiding.poll(context)

    assert context.live_guiding.status(now=10.0).model_dump()["warnings"] == warnings


def test_phd2s_samples_are_aged_by_when_they_came(monkeypatch: pytest.MonkeyPatch) -> None:
    """A telescope computer with a slow clock does not stop guiding."""
    monkeypatch.setattr(live_guiding.time, "time", lambda: 1_800_000_000.0)
    monitor = live_guiding.LiveGuidingMonitor()
    old = GuidingSample(time=1_799_000_000.0, dra=0.5, ddec=0.5, pulse_ra=0.0, pulse_dec=0.0)

    monitor.add_external([old], "phd2_live")

    assert monitor.status(now=1_800_000_001.0).is_guiding
    assert not monitor.status(now=1_800_000_400.0).is_guiding


def test_other_samples_are_aged_by_their_own_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """A log read late stays as old as it says."""
    monkeypatch.setattr(live_guiding.time, "time", lambda: 1_800_000_000.0)
    monitor = live_guiding.LiveGuidingMonitor()
    old = GuidingSample(time=1_799_000_000.0, dra=0.5, ddec=0.5, pulse_ra=0.0, pulse_dec=0.0)

    monitor.add_external([old], "ekos_analyze_log")

    assert not monitor.status(now=1_800_000_001.0).is_guiding
