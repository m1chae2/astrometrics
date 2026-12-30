"""Tests of the simulator setup that Settings starts."""

import json
import sys
import time

import pytest

from astrometricslib.exceptions import ConfigurationError
from backend.launch_contract import LAUNCHER_VARIABLE, MISSING_PROGRAMS_VARIABLE, SETUP_COMMAND_VARIABLE
from backend.services.observatory.observatory_source_service import ObservatorySourceService
from backend.services.observatory.simulator_setup import SimulatorSetupRunner, _step_text


def _environment(script: str) -> dict[str, str]:
    """Give an environment whose setup command is a small Python script.

    Returns
    -------
    environ : `dict` [`str`, `str`]
        As the Windows launcher makes it, without the simulator.
    """
    command = json.dumps([sys.executable, "-u", "-c", script])
    return {SETUP_COMMAND_VARIABLE: command, LAUNCHER_VARIABLE: "1", MISSING_PROGRAMS_VARIABLE: "WSL"}


def _finish(runner: SimulatorSetupRunner) -> dict:
    """Wait for the setup to end.

    Returns
    -------
    status : `dict`
        Its last status.
    """
    deadline = time.monotonic() + 30
    while runner.status["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    return dict(runner.status)


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("print('STEP: One')", {"state": "done", "text": ""}),
        ("raise SystemExit(3010 if __import__('os').name == 'nt' else 0)", None),
        ("print('ERROR: No network.'); raise SystemExit(1)", {"state": "failed", "text": "No network."}),
        ("raise SystemExit(2)", {"state": "failed", "text": "The log says why."}),
    ],
)
def test_the_exit_code_says_how_it_ended(script: str, expected: dict | None) -> None:
    """A code that Linux cannot give (3010) is checked on Windows only."""
    runner = SimulatorSetupRunner(_environment(script))
    assert runner.status["state"] == "offered"
    runner.start()
    if expected is None:
        expected = {"state": "restart" if sys.platform == "win32" else "done", "text": ""}
    assert _finish(runner) == expected


def test_the_step_is_shown_and_a_second_start_does_nothing() -> None:
    """The user can press the button twice."""
    runner = SimulatorSetupRunner(_environment("print('STEP: One'); __import__('time').sleep(2)"))
    runner.start()
    deadline = time.monotonic() + 30
    while not runner.status["text"].endswith("One") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert runner.start() == {"state": "running", "text": "1% · One"}
    assert _finish(runner)["state"] == "done"


def test_the_percentage_only_grows_and_never_says_it_is_done() -> None:
    """A setup can print more lines than the measured one did."""
    shown = [int(_step_text("One", count).split("%")[0]) for count in range(0, 4000, 10)]
    assert shown == sorted(shown)
    assert shown[0] == 0 and shown[-1] == 99


def test_a_program_that_is_not_there_fails_the_setup() -> None:
    """The reason is the system's own."""
    runner = SimulatorSetupRunner({SETUP_COMMAND_VARIABLE: json.dumps(["no-such-program-here"])})
    runner.start()
    assert _finish(runner)["state"] == "failed"


@pytest.mark.parametrize("command", ["", "not json", "{}"])
def test_no_command_means_no_setup(command: str) -> None:
    """Linux has its programs from the package manager."""
    runner = SimulatorSetupRunner({SETUP_COMMAND_VARIABLE: command})
    assert runner.status["state"] == "unavailable"
    with pytest.raises(ConfigurationError):
        runner.start()


def test_the_simulator_can_be_chosen_after_the_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """No restart of the app is needed between the two."""
    monkeypatch.setattr(ObservatorySourceService, "_lacks_indi", staticmethod(lambda: False))
    service = ObservatorySourceService(_environment("print('STEP: One')"), launch_reader=lambda: None)
    assert service.get_source()["available"] is False
    service.set_up_simulator()
    _finish(service._setup)
    state = service.get_source()
    assert (state["available"], state["missing_programs"], state["setup"]["state"]) == (True, [], "done")


def test_the_source_cannot_change_while_the_setup_runs() -> None:
    """The restart would cut the setup off."""
    environ = _environment("__import__('time').sleep(2)") | {MISSING_PROGRAMS_VARIABLE: ""}
    service = ObservatorySourceService(environ, launch_reader=lambda: None)
    service.set_up_simulator()
    with pytest.raises(ConfigurationError, match="setup of the simulator"):
        service.set_source("real")
    _finish(service._setup)
