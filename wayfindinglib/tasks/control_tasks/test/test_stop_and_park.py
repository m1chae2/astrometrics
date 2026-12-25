"""Purpose: Tests for the guiding that Park Telescope stops.

Description: `stop_run` with ``park=True`` stops this app's guide loop and
PHD2 before it parks. The commands are replaced by a list that shows their
order, so nothing is sent.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import ExternalServiceError
from wayfindinglib.drivers.phd2.guiding_driver import Phd2GuidingDriver
from wayfindinglib.drivers.phd2.phd2_guiding_service import PHD2GuidingService
from wayfindinglib.tasks.control_tasks import hardware_operations, live_guiding, observing_run


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect the commands instead of sending them.

    Returns
    -------
    sent : `list` [`str`]
        The commands, in order.
    """
    commands: list[str] = []
    monkeypatch.setattr(hardware_operations, "require_authoritative", lambda context, capability: None)
    monkeypatch.setattr(hardware_operations, "stop_own_capture", lambda context: commands.append("camera"))
    monkeypatch.setattr(live_guiding, "stop_loop", lambda context: commands.append("guide loop"))
    monkeypatch.setattr(hardware_operations, "park", lambda context: commands.append("park"))
    return commands


def _context(client: Any, may_guide: bool = True) -> Any:
    """Build a context whose guider is PHD2.

    Returns
    -------
    context : `types.SimpleNamespace`
        What `stop_run` reads.
    """
    return SimpleNamespace(
        observing_run=observing_run.ObservingRun(),
        delegation_policy=lambda: SimpleNamespace(is_authoritative=lambda capability: may_guide),
        has_guiding_driver=True,
        guiding_driver=Phd2GuidingDriver(PHD2GuidingService(client), fallback=MagicMock()),
    )


def test_a_park_stops_phd2_first(sent: list[str]) -> None:
    """PHD2 sends no corrections while the mount parks."""
    client = MagicMock(is_connected=True)
    session = client.open_session.return_value.__enter__.return_value
    session.stop_capture.side_effect = lambda timeout: sent.append("PHD2")
    observing_run.stop_run(_context(client), park=True)
    assert sent == ["camera", "guide loop", "PHD2", "park"]


def test_a_silent_phd2_does_not_prevent_the_park(sent: list[str]) -> None:
    """The mount is parked even if PHD2 does not answer."""
    client = MagicMock(is_connected=True)
    session = client.open_session.return_value.__enter__.return_value
    session.stop_capture.side_effect = ExternalServiceError("PHD2 did not answer.")
    observing_run.stop_run(_context(client), park=True)
    assert sent[-1] == "park"


@pytest.mark.parametrize(
    ("is_connected", "may_guide", "park"), [(False, True, True), (True, False, True), (True, True, False)]
)
def test_phd2_is_left_alone(sent: list[str], is_connected: bool, may_guide: bool, park: bool) -> None:
    """Not connected, guided by another program, or only the exposures end."""
    client = MagicMock(is_connected=is_connected)
    observing_run.stop_run(_context(client, may_guide), park=park)
    client.open_session.assert_not_called()
    assert ("park" in sent) == park
