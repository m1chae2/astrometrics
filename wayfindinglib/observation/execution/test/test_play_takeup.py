"""Purpose: Test how the app has the play of the mount's RA gears taken up.

Description: The fake Ekos of the session tests and the fake alignment tool of
the centering tests answer. The script itself is tested in
``wayfindinglib/drivers/ekos/test/test_play_files.py``; here the fake only
notes that it was started, and answers its files.
"""

import time
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from astrometricslib.parameters import resolve_parameter
from wayfindinglib.drivers.ekos import play_files
from wayfindinglib.observation.execution import play_takeup
from wayfindinglib.observation.execution.test.test_ekos_align import (
    IS_DONE,
    WORKS,
    AlignTool,
    off_by,
    tool,
)
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig

__all__ = ["rig", "tool"]


def set_play(rig: Rig, arcmin: str) -> None:
    """Set the play of the mount in the settings."""
    rig.butler.config.update_config({"Wayfinding.Control": {"mount_ra_play_arcmin": arcmin}})


def started(rig: Rig) -> list[tuple[str, ...]]:
    """Pick the starts of the take-up script.

    Returns
    -------
    arguments : `list` [`tuple` [`str`, ...]]
        Those of each start.
    """
    return [arguments for script, arguments in rig.ekos.detached if script.endswith(play_files.SCRIPT_NAME)]


def test_without_the_setting_nothing_is_taken_up(rig: Rig) -> None:
    """A missing setting means off."""
    config = rig.butler.config
    value = resolve_parameter(play_takeup.MOUNT_RA_PLAY_ARCMIN, configuration=config).value
    assert value == pytest.approx(0.0)

    rig.observatory.start(rig.tonight())

    assert started(rig) == []
    assert not any(path.endswith(play_files.SCRIPT_NAME) for path in rig.ekos.files)


@pytest.mark.parametrize(("value", "play"), [("30", "30"), ("90", "60"), ("-5", None), ("half", None)])
def test_a_night_starts_the_script_with_the_play_within_its_limits(
    rig: Rig, value: str, play: str | None
) -> None:
    """Never more than 1 degree; nothing for a value that means nothing."""
    set_play(rig, value)

    rig.observatory.start(rig.tonight())

    if play is None:
        assert started(rig) == []
        return
    [(mode, asked, floor, port, send_id)] = started(rig)
    assert (mode, asked) == ("watch", play)
    # 2 degrees above the horizon margin, or above the telescope's own limit.
    assert float(floor) >= 4.0
    assert int(port) == rig.butler.config.get_indi_port()
    assert any(path.endswith("night-send") and text == send_id for path, text in rig.ekos.files.items())


def test_a_script_that_cannot_start_does_not_hold_up_the_night(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The night runs as it would without the setting."""
    set_play(rig, "30")
    run_detached = rig.ekos.run_detached

    def refuse(script: str, *arguments: str) -> None:
        """Fail for the take-up script only.

        Raises
        ------
        ExternalServiceError
            As a telescope computer that cannot be reached.
        """
        if script.endswith(play_files.SCRIPT_NAME):
            raise ExternalServiceError("no route", report="status")
        run_detached(script, *arguments)

    monkeypatch.setattr(rig.ekos, "run_detached", refuse)

    result = rig.observatory.start(rig.tonight())

    assert result.outcome == "ran"
    assert "will not be taken up" in caplog.text


@pytest.fixture
def answering(tool: AlignTool, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Give a centering with the play set, and a script that answers.

    Returns
    -------
    answering : `types.SimpleNamespace`
        ``tool``; ``outcome``, what the script reports after a take-up; and
        ``is_listening``, whether it says that it has the step count.
    """
    set_play(tool.rig, "30")
    answer = SimpleNamespace(tool=tool, outcome="taken 30.0", is_listening=True)
    write_files = tool.rig.ekos.write_files

    def write(files: dict[str, str]) -> None:
        """Answer the request for the take-up."""
        write_files(files)
        for path, text in files.items():
            if path.endswith(play_files.GO_NAME) and not text.startswith("end "):
                done = path.removesuffix(play_files.GO_NAME) + play_files.DONE_NAME
                write_files({done: f"{text} {answer.outcome}\n"})

    monkeypatch.setattr(tool.rig.ekos, "write_files", write)
    run_detached = tool.rig.ekos.run_detached

    def run(script: str, *arguments: str) -> None:
        """Say that the script of a centering listens."""
        run_detached(script, *arguments)
        if arguments[0] == "center" and answer.is_listening:
            ready = script.removesuffix(play_files.SCRIPT_NAME) + play_files.READY_NAME
            write_files({ready: f"{arguments[-1]}\n"})

    monkeypatch.setattr(tool.rig.ekos, "run_detached", run)
    seconds = iter(range(1_000_000))
    clock = SimpleNamespace(monotonic=lambda: next(seconds) * 0.5, sleep=lambda _: None, time=time.time)
    monkeypatch.setattr(play_takeup, "time", clock)
    return answer


def go(rig: Rig) -> str:
    """Read what the script was last told.

    Returns
    -------
    words : `str`
        The content of its file.
    """
    return next(text for path, text in rig.ekos.files.items() if path.endswith(play_files.GO_NAME))


CENTERED = [(WORKS, None), (IS_DONE, off_by(3.0, -4.0))]


def test_after_a_centering_the_play_is_taken_up_and_checked(answering: SimpleNamespace) -> None:
    """One more picture without a slew; Ekos is set back to slewing."""
    tool = answering.tool
    tool.script = [list(CENTERED), [(WORKS, None), (IS_DONE, off_by(20.0, 10.0))]]

    tool.center()

    [(mode, play, _floor, _port, token)] = started(tool.rig)
    assert (mode, play) == ("center", "30")
    assert tool.sent == ["slew"]
    assert tool.asked[3:] == ["setSolverAction 2", "captureAndSolve", "setSolverAction 1"]
    assert go(tool.rig) == f"end {token}"


def test_a_telescope_that_moved_ends_the_take_ups_and_is_centered_again(
    answering: SimpleNamespace,
) -> None:
    """A third of 30 arcminutes is 600 arcseconds."""
    tool = answering.tool
    tool.script = [list(CENTERED), [(WORKS, None), (IS_DONE, off_by(1700.0, 0.0))], list(CENTERED)]

    tool.center()

    assert [arguments[0] for arguments in started(tool.rig)] == ["center", "off"]
    assert "1700 arcsec off" in started(tool.rig)[1][1]
    assert tool.asked.count("captureAndSolve") == 3


@pytest.mark.parametrize("outcome", ["nothing", "blocked", "off"])
def test_without_a_take_up_no_more_picture_is_taken(answering: SimpleNamespace, outcome: str) -> None:
    """There is nothing to check."""
    tool = answering.tool
    answering.outcome = outcome
    tool.script = [list(CENTERED)]

    tool.center()

    assert tool.asked.count("captureAndSolve") == 1


def test_a_check_picture_without_a_solution_leaves_the_centering(answering: SimpleNamespace) -> None:
    """Nothing is known, so nothing changes."""
    tool = answering.tool
    tool.script = [list(CENTERED), [(WORKS, None), (2, None)]]

    tool.center()

    assert [arguments[0] for arguments in started(tool.rig)] == ["center"]


def test_a_script_that_does_not_listen_is_not_waited_for(
    answering: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    """The centering goes on, and nothing is taken up."""
    tool = answering.tool
    answering.is_listening = False
    tool.script = [list(CENTERED)]

    tool.center()

    assert "is not listening" in caplog.text
    assert tool.asked.count("captureAndSolve") == 1
    [(*_, token)] = started(tool.rig)
    assert go(tool.rig) == f"end {token}"


def test_a_centering_that_fails_ends_the_script(answering: SimpleNamespace) -> None:
    """Nothing is taken up."""
    tool = answering.tool
    tool.script = [[(WORKS, off_by(0.0, 100.0 + place)) for place in range(9)]]

    with pytest.raises(HardwareError, match="could not center"):
        tool.center(max_iterations=2)

    [(*_, token)] = started(tool.rig)
    assert go(tool.rig) == f"end {token}"
