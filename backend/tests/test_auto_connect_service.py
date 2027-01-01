"""Purpose: Test what the backend shows while it connects the telescope.

Description: In most tests the library's call is a stand-in that raises what
the library raises, so no telescope is needed. They check the words for the
status header, that looks are spaced and held back during a session, and that
nothing is logged as an error. One test runs the public library call on the
fake telescope of the library's tests, through to the telescope status, and
one checks that the app's own services are put together.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from backend.container import container
from backend.services.observatory import auto_connect_service
from backend.services.observatory.auto_connect_service import AutoConnectService
from backend.services.observatory.telescope_service import TelescopeService
from wayfindinglib.observation.execution.test.test_ekos_auto_connect import Scene
from wayfindinglib.observation.execution.test.test_ekos_session import Rig as EkosRig
from wayfindinglib.observation.execution.test.test_ekos_session import rig

__all__ = ["rig"]


def _failure(part: str, gave_up: bool, missing: list[str]) -> HardwareError:
    """Build the status of a failed try, as the library raises it.

    Returns
    -------
    error : `HardwareError`
        The status.
    """
    details = {"part": part, "missing": missing, "gave_up": gave_up}
    return HardwareError("The telescope's devices did not connect.", details=details, report="status")


class Rig:
    """A service over a library call that does what the test says."""

    def __init__(self) -> None:
        """Start with a call that finds nothing to do."""
        self.raises: Exception | None = None
        self.connects = False
        self.calls = 0
        self.busy = False
        self.now = 1000.0
        self.shown: list[dict[str, Any]] = []
        self.service = AutoConnectService(
            connect=self._connect,
            is_busy=lambda: self.busy,
            on_change=self.shown.append,
            clock=lambda: self.now,
        )

    def _connect(self, *, on_connecting: Callable[[], None]) -> None:
        """Stand in for the library's call, and raise what is in `raises`."""
        self.calls += 1
        if self.connects:
            on_connecting()
        if self.raises is not None:
            raise self.raises

    def look(self) -> None:
        """Look, and wait for the thread of the look."""
        self.service.look()
        # Not found by its name in `threading.enumerate`: a thread leaves that
        # list a moment before it has ended, and the next look would skip.
        thread = self.service._thread
        if thread is not None:
            thread.join(5.0)


def test_it_says_connecting_while_a_try_is_under_way() -> None:
    """The words come before the call returns, and go when it worked."""
    rig = Rig()
    rig.connects = True

    rig.service.run_once()

    assert [notes["connection_note"] for notes in rig.shown] == ["Connecting", None]


@pytest.mark.parametrize(
    ("error", "connection_note", "guiding_note"),
    [
        (_failure("devices", False, ["Mount"]), "Connecting", None),
        (_failure("devices", True, []), "Not connected", None),
        (_failure("devices", True, ["ZWO CCD", "Mount"]), "Not connected: check ZWO CCD, Mount", None),
        (_failure("clock", False, []), "Connecting", None),
        (_failure("clock", True, []), "Not connected: check the telescope computer's clock", None),
        (_failure("guider", False, ["PHD2"]), None, None),
        (_failure("guider", True, ["PHD2"]), None, "PHD2 not connected"),
        (ExternalServiceError("No route", report="status"), None, None),
        (OSError("disk full"), None, None),
    ],
    ids=[
        "trying",
        "gave up",
        "names",
        "waiting for the clock",
        "clock",
        "guider trying",
        "guider gave up",
        "offline",
        "note not kept",
    ],
)
def test_a_failure_is_words_and_never_an_error(
    error: Exception,
    connection_note: str | None,
    guiding_note: str | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing is logged above info."""
    rig = Rig()
    rig.raises = error

    with caplog.at_level(logging.DEBUG):
        rig.service.run_once()

    assert rig.service.notes() == {"connection_note": connection_note, "guiding_note": guiding_note}
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_the_words_go_once_there_is_nothing_more_to_say() -> None:
    """A connect by hand makes the library return normally."""
    rig = Rig()
    rig.raises = _failure("devices", True, [])
    rig.service.run_once()
    rig.raises = None

    rig.service.run_once()
    rig.service.run_once()

    assert rig.service.notes() == {"connection_note": None, "guiding_note": None}
    assert len(rig.shown) == 2


def test_looks_are_spaced_and_wait_for_a_session() -> None:
    """No call while a session runs or is being started."""
    rig = Rig()
    rig.busy = True
    rig.look()
    assert rig.calls == 0

    rig.busy = False
    rig.look()
    rig.look()
    assert rig.calls == 1

    rig.now += auto_connect_service.LOOK_SECONDS
    rig.look()
    assert rig.calls == 2


def test_from_the_switch_on_to_the_telescope_status(
    rig: EkosRig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The public call, the watcher and the status, over one fake telescope.

    A camera that does not come is tried, given up and named. After the
    telescope was switched off and on, everything connects and the words go.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    scene = Scene(rig, monkeypatch)
    out_of_reach = SimpleNamespace(
        observatory=SimpleNamespace(get_status=_no_telescope),
        astrometrics=SimpleNamespace(equipment=SimpleNamespace(get_default=lambda: None)),
    )
    telescope = TelescopeService(wayfinder=out_of_reach)
    shown: list[dict[str, Any]] = []
    service = AutoConnectService(
        connect=scene.observatory.equipment.connect_after_start,
        is_busy=lambda: False,
        on_change=shown.append,
    )
    telescope.set_connection_notes(service.notes)

    scene.ekos.devices_come = False
    service.run_once()
    assert telescope.get_status()["connection_note"] == "Connecting"
    for _ in range(3):
        scene.now += 200.0
        service.run_once()
    status = telescope.get_status()
    assert status["connection_note"] == "Not connected: check ZWO CCD ASI533MM Pro"

    scene.ekos.switch_on_again()
    scene.ekos.devices_come = True
    service.run_once()

    status = telescope.get_status()
    assert (status["connection_note"], status["guiding_note"]) == (None, None)
    assert shown[-1] == {"connection_note": None, "guiding_note": None}
    assert scene.phd2.connected
    assert set(scene.ekos.commands()) == {"Ekos.start", "Ekos.connectDevices", "KStars.setOption"}


def _no_telescope(**_parts: object) -> None:
    """Fail as a read of a telescope out of reach does.

    Raises
    ------
    OSError
        Always.
    """
    raise OSError("No route to the telescope")


def test_the_app_is_put_together_with_the_library_call() -> None:
    """The container wires the watcher, and its words reach the status."""
    watcher = container.auto_connect_service

    assert watcher._connect == container.wayfinder.observatory.equipment.connect_after_start
    assert container.telescope_service._connection_notes == watcher.notes
    # The built-in test telescope has no Ekos, so a look finds nothing to do.
    watcher.run_once()
    assert watcher.notes() == {"connection_note": None, "guiding_note": None}
