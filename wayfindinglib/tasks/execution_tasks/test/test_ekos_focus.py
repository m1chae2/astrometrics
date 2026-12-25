"""Purpose: Test having the telescope focus, and what is kept of it.

Description: The fake Ekos of the session tests answers the focus calls. The
log lines have the layout that KStars 3.8.6 wrote on the simulator.
"""

from datetime import UTC, datetime, timedelta

import pytest

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.tasks.control_tasks import ekos_focus
from wayfindinglib.tasks.control_tasks.ekos_focus import refocus
from wayfindinglib.tasks.control_tasks.night_reading import last_focus, temperature_change_since_focus
from wayfindinglib.tasks.execution_tasks.test.test_ekos_session import Rig, rig

__all__ = ["rig"]

_WORKS = [5, 5, 1]
"""The focus statuses of a focus that works."""

_FAILS = [5, 5, 2]
"""The focus statuses of a focus that fails."""


def _running(rig: Rig) -> object:
    """Start a night.

    Returns
    -------
    package : `ObservationPackage`
        The night's package.
    """
    package = rig.tonight()
    rig.observatory.run(package)
    rig.ekos.log.clear()
    rig.ekos.picture_ends = True
    return package


@pytest.fixture
def focusing_rig(rig: Rig) -> Rig:
    """Allow the focuser as well.

    Returns
    -------
    rig : `Rig`
        The rig.
    """
    from wayfindinglib.tasks.control_tasks import observing_run

    rig.allow(*observing_run.RUN_CAPABILITIES, ObservatoryCapability.AUTOFOCUS)
    return rig


def _log(*temperatures: float, minutes_ago: int = 0) -> str:
    """Write the focus lines of an analyze log.

    Returns
    -------
    text : `str`
        One autofocus at the first temperature, then the later temperatures.
    """
    start = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    lines = [f"AnalyzeStartTime,{start:%Y-%m-%d %H:%M:%S}.000,UTC"]
    lines.append(f"AutofocusComplete,1.0,{temperatures[0]},4,,Luminance,30011|3.3|3.3|0|29905|1.0|1.0|0,1,")
    lines += [f"Temperature,{number + 2}.0,{value}" for number, value in enumerate(temperatures[1:])]
    return "\n".join(lines)


def test_the_temperature_change_since_focus_is_signed(focusing_rig: Rig) -> None:
    """The last temperature minus the one at the autofocus."""
    focusing_rig.ekos.focus_log = _log(18.7, 17.0, 15.5)
    context = focusing_rig.observatory._context

    record = last_focus(context)

    assert (record.position, record.temperature_c, record.reason) == (29905, 18.7, "temperature")
    assert temperature_change_since_focus(context) == pytest.approx(-3.2)


@pytest.mark.parametrize("text", ["", "AnalyzeStartTime,2026-01-01 00:00:00.000,UTC\nTemperature,1.0,9.0"])
def test_no_autofocus_means_no_change(focusing_rig: Rig, text: str) -> None:
    """Without a good autofocus in this run of KStars it is unknown."""
    focusing_rig.ekos.focus_log = text

    assert temperature_change_since_focus(focusing_rig.observatory._context) is None


def test_an_idle_telescope_focuses(focusing_rig: Rig) -> None:
    """Only the focus tool is asked."""
    focusing_rig.ekos.focus_runs = list(_WORKS)

    refocus(focusing_rig.observatory._context)

    assert focusing_rig.ekos.log == ["Focus.start"]


def test_a_night_pauses_focuses_and_goes_on(focusing_rig: Rig) -> None:
    """The picture ends first, and the plan stays."""
    _running(focusing_rig)
    seen = []
    focusing_rig.ekos.focus_runs = list(_WORKS)
    focusing_rig.ekos.on_focus = lambda: seen.append(focusing_rig.ekos.capture)

    refocus(focusing_rig.observatory._context)

    assert focusing_rig.ekos.log == ["Capture.pause", "Focus.start", "Capture.toggleSequence"]
    assert set(seen) == {4}
    assert focusing_rig.ekos.capture == 2


def test_a_failed_focus_lets_the_night_go_on(focusing_rig: Rig) -> None:
    """At the old focus, and says so."""
    _running(focusing_rig)
    focusing_rig.ekos.focus_runs = list(_FAILS)

    with pytest.raises(HardwareError, match="old focus"):
        refocus(focusing_rig.observatory._context)

    state = focusing_rig.state()
    assert (state.state, state.message) == (
        "running",
        "Refocus failed. The night goes on at the old focus.",
    )
    assert focusing_rig.ekos.capture == 2


def test_a_resume_that_fails_leaves_the_night_paused(focusing_rig: Rig) -> None:
    """The message says so."""
    _running(focusing_rig)
    focusing_rig.ekos.focus_runs = list(_FAILS)
    focusing_rig.ekos.refuses_resume = True

    with pytest.raises(HardwareError, match="paused"):
        refocus(focusing_rig.observatory._context)

    assert focusing_rig.state().state == "paused"


def test_a_failed_focus_keeps_your_earlier_pause(focusing_rig: Rig) -> None:
    """Nothing resumes it."""
    _running(focusing_rig)
    focusing_rig.ekos.capture = 4
    focusing_rig.ekos.focus_runs = list(_FAILS)

    with pytest.raises(HardwareError, match=r"^Refocus failed\.$"):
        refocus(focusing_rig.observatory._context)

    assert focusing_rig.state().state == "paused"
    assert "Capture.toggleSequence" not in focusing_rig.ekos.log


def _cut_off(rig: Rig) -> None:
    """Have the app lose the telescope while it focuses."""
    _running(rig)
    rig.ekos.focus_runs = [5]

    def lose() -> None:
        """Drop the connection."""
        rig.ekos.offline = True

    rig.ekos.on_focus = lose
    with pytest.raises(ExternalServiceError):
        refocus(rig.observatory._context)
    rig.ekos.offline = False
    rig.ekos.on_focus = lambda: None


def test_a_left_behind_pause_is_resumed_at_the_next_read(
    focusing_rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also by a new app, and only once the focus has ended."""
    monkeypatch.setattr(ekos_focus, "_FOCUS_WAIT_SECONDS", 0.02)
    _cut_off(focusing_rig)
    focusing_rig.observatory = focusing_rig.restart()

    assert focusing_rig.state().step == "focusing"
    assert focusing_rig.ekos.capture == 4

    focusing_rig.ekos.focus = 1
    assert focusing_rig.state().state == "running"
    assert focusing_rig.ekos.capture == 2


def test_a_pause_pressed_on_a_left_behind_one_stays(
    focusing_rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is yours then."""
    monkeypatch.setattr(ekos_focus, "_FOCUS_WAIT_SECONDS", 0.02)
    _cut_off(focusing_rig)

    focusing_rig.observatory.pause()
    focusing_rig.ekos.focus = 1

    assert focusing_rig.state().state == "paused"
    assert focusing_rig.ekos.capture == 4


@pytest.mark.parametrize(("measured", "written"), [(None, "1.6"), (1.4, "1.4")])
def test_images_take_the_measured_or_the_derived_amount(
    focusing_rig: Rig, measured: float | None, written: str
) -> None:
    """One pixel of blur at f/5.4 and 3.76 um until nights show one."""
    focusing_rig.image_refocus_degc = measured

    focusing_rig.observatory.run(focusing_rig.tonight())

    sequence = next(iter(focusing_rig.ekos.files.values()))
    assert f"<RefocusOnTemperatureDelta enabled='true'>{written}<" in sequence
