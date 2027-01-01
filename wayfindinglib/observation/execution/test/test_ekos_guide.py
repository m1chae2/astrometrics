"""Purpose: Test starting and stopping the guiding of a telescope with Ekos.

Description: The fake Ekos of the session tests answers, with a guide tool
added here. Its status numbers are those of KStars 3.8.6. The app's clock for
waiting is replaced, so no test waits.
"""

from collections.abc import Sequence
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import (
    ConflictError,
    ExternalServiceError,
    HardwareError,
    PermissionDeniedError,
)
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import ekos_guide
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig
from wayfindinglib.observatory.control import hardware_operations

__all__ = ["rig"]

_GUIDES = [5, 8, 9, 11, 12]
"""The statuses of a start that works: looping, star, calibration, guiding."""


class _GuideTool:
    """Ekos's guide tool in front of the fake Ekos."""

    def __init__(self, rig: Rig) -> None:
        """Start at rest."""
        self.rig = rig
        self.status = 1
        self.runs: list[int] = list(_GUIDES)
        self.asked: list[str] = []
        self.started = False
        self.align = 0
        self.tracking = "Tracking"
        self.on_look = lambda: None
        self._others = rig.ekos.run
        rig.ekos.run = self.run

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Answer the guide tool's calls, and pass the others on.

        Returns
        -------
        replies : `list` [`Reply`]
            One for each call.
        """
        return [self._answer(call) for call in calls]

    def _answer(self, call: Call) -> Reply:
        """Answer one call.

        Returns
        -------
        reply : `Reply`
            The answer.
        """
        tool = call.path.rsplit("/", 1)[1]
        if call.method == "Get" and (tool, call.arguments[1]) == ("Guide", "status"):
            if self.started and self.runs:
                self.status = self.runs.pop(0)
                self.on_look()
            return Reply(ok=True, values=[{"type": "i", "data": self.status}])
        if call.method == "Get" and (tool, call.arguments[1]) == ("Guide", "logText"):
            return Reply(ok=True, values=[["06:00 Guide star lost."]])
        if call.method == "Get" and (tool, call.arguments[1]) == ("Align", "status"):
            return Reply(ok=True, values=[{"type": "i", "data": self.align}])
        if call.method == "Set" and tool == "Guide":
            self.asked.append(f"set {call.arguments[1]}={call.arguments[3]}")
            return Reply(ok=True)
        if tool == "Guide":
            self.asked.append(call.method)
            self.started = call.method == "guide"
            if call.method == "connectGuider":
                self.status = 2
            if call.method == "abort":
                self.status, self.runs = 1, []
            return Reply(ok=True, values=[True])
        return self._others([call])[0]


@pytest.fixture
def tool(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> _GuideTool:
    """Give a connected telescope that tracks, with no night.

    Returns
    -------
    tool : `_GuideTool`
        The guide tool.
    """
    rig.allow(ObservatoryCapability.AUTOGUIDING)
    guide = _GuideTool(rig)
    monkeypatch.setattr(
        hardware_operations,
        "mount_status",
        lambda context: SimpleNamespace(tracking_status=guide.tracking),
    )
    monkeypatch.setattr(type(rig.observatory._context), "active_telescope", lambda self: None)
    seconds = iter(range(100_000))
    clock = SimpleNamespace(monotonic=lambda: float(next(seconds)), sleep=lambda _seconds: None)
    monkeypatch.setattr(ekos_guide, "time", clock)
    return guide


def test_start_returns_when_it_guides(tool: _GuideTool) -> None:
    """Ekos is asked to guide, with the exposure given."""
    tool.rig.observatory.guiding.start(exposure_s=2.0)

    assert tool.asked == ["set exposure=2.0", "guide"]
    assert tool.status == 12


def test_a_guider_that_is_not_connected_is_connected_first(tool: _GuideTool) -> None:
    """Then it guides."""
    tool.status = 3

    tool.rig.observatory.guiding.start()

    assert tool.asked == ["connectGuider", "guide"]


def test_guiding_already_is_left_alone(tool: _GuideTool) -> None:
    """Nothing is sent."""
    tool.status = 12

    tool.rig.observatory.guiding.start()

    assert tool.asked == []


def test_a_guider_that_gives_up_is_said(tool: _GuideTool) -> None:
    """With what the guide tool wrote last."""
    tool.runs = [5, 8, 1]

    with pytest.raises(HardwareError, match="Guide star lost"):
        tool.rig.observatory.guiding.start()


def test_a_calibration_without_end_is_stopped(tool: _GuideTool) -> None:
    """The guider does not stay busy."""
    tool.runs = [9] * 2000

    with pytest.raises(HardwareError, match="in time"):
        tool.rig.observatory.guiding.start()

    assert tool.asked[-1] == "abort"


def test_a_stop_ends_a_start_that_waits(tool: _GuideTool) -> None:
    """The stop wins."""
    tool.runs = [9] * 50
    tool.on_look = lambda: len(tool.runs) == 40 and tool.rig.observatory.guiding.stop()

    with pytest.raises(ConflictError, match="stopped"):
        tool.rig.observatory.guiding.start()


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"tracking": "Parked"}, "parked"),
        ({"tracking": "Parked elsewhere"}, "parked"),
        ({"tracking": "Parking"}, "moving"),
        ({"tracking": "Slewing"}, "moving"),
        ({"tracking": "Idle"}, "not tracking"),
        ({"align": 4}, "aligning"),
        ({"status": 9}, "starting already"),
    ],
)
def test_start_is_refused_with_why(tool: _GuideTool, change: dict, words: str) -> None:
    """Nothing is sent to the guider."""
    vars(tool).update(change)

    with pytest.raises(ConflictError, match=words):
        tool.rig.observatory.guiding.start()

    assert tool.asked == []


def test_a_night_keeps_its_guider(tool: _GuideTool) -> None:
    """Ekos guides during a night by itself."""
    tool.rig.ekos.status = 2

    with pytest.raises(ConflictError, match="night"):
        tool.rig.observatory.guiding.start()


def test_a_closed_program_is_said_and_stop_does_nothing(tool: _GuideTool) -> None:
    """Capture does not open it either."""
    tool.rig.ekos.open = False

    with pytest.raises(ConflictError, match="Open the observing software"):
        tool.rig.observatory.guiding.start()
    tool.rig.observatory.guiding.stop()

    assert tool.asked == []


def test_stop_aborts_even_with_the_mount_parked(tool: _GuideTool) -> None:
    """Stop needs nothing else to be true."""
    tool.tracking = "Parked"
    tool.status = 12

    tool.rig.observatory.guiding.stop()

    assert tool.asked == ["abort"]


def test_monitor_mode_sends_nothing(tool: _GuideTool) -> None:
    """Start and stop are both refused."""
    tool.rig.allow()

    with pytest.raises(PermissionDeniedError):
        tool.rig.observatory.guiding.start()
    with pytest.raises(PermissionDeniedError):
        tool.rig.observatory.guiding.stop()

    assert tool.asked == []


def test_stop_is_refused_during_a_night(tool: _GuideTool) -> None:
    """Ekos would only start guiding again, at the cost of a picture."""
    tool.rig.ekos.status = 2
    tool.status = 12

    with pytest.raises(ConflictError, match="Use Stop to end the night"):
        tool.rig.observatory.guiding.stop()

    assert tool.asked == []


def test_without_ekos_a_start_is_refused_and_a_stop_does_nothing(
    tool: _GuideTool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The built-in test telescope has no guider of its own."""
    monkeypatch.setattr(ekos_guide, "transport_for", lambda _context: None)

    with pytest.raises(ExternalServiceError, match="cannot be reached"):
        tool.rig.observatory.guiding.start()
    tool.rig.observatory.guiding.stop()

    assert tool.asked == []
