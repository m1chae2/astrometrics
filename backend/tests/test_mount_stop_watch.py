"""Purpose: Tests for `MountStopWatch`, the stop nobody asked for.

Description: Each test feeds made-up telescope statuses with a made-up clock
and made-up command times. No telescope is involved.
"""

from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.container import Container
from backend.public_interface import RPC_METHODS
from backend.routers import rpc_router
from backend.services.observatory import mount_stop_watch
from backend.services.observatory.mount_stop_watch import (
    ASKED_SECONDS,
    STOP_LASTS_SECONDS,
    MountStopWatch,
    mount_command_in_request,
)
from backend.services.observatory.telescope_service import TelescopeService

UNIX_START = 1_800_000_000.0


def status(tracking: str = "Tracking", altitude: int = 45, **changes: Any) -> dict[str, Any]:
    """Build a connected telescope's status.

    Returns
    -------
    status : `dict`
        The fields the watch reads.
    """
    return {
        "connectionStatus": "Connected",
        "trackingStatus": tracking,
        "altitude": f"{altitude}° 0′ 0.0″",
        "azimuth": "120° 0′ 0.0″",
        "parked": False,
        **changes,
    }


TRACKING = status()
IDLE = status("Idle")
LOST = {"connectionStatus": "Disconnected", "trackingStatus": "Idle", "altitude": "0.0", "azimuth": "0.0"}


class World:
    """A made-up clock with a watch over it."""

    def __init__(self) -> None:
        """Start with nothing seen."""
        self.now = 1000.0
        self.watch = MountStopWatch(lambda: self.now, lambda: UNIX_START + self.now)

    def command(self, *, may_stop: bool = True) -> None:
        """Ask the app to command the mount now."""
        self.watch.note_command(may_stop)

    def poll(self, *statuses: dict[str, Any]) -> dict[str, Any] | None:
        """Feed statuses two seconds apart.

        Returns
        -------
        stop : `dict` or `None`
            What the watch reports after the last one.
        """
        for each in statuses:
            self.now += 2.0
            self.watch.observe(each)
        return self.watch.current()


@pytest.fixture
def world() -> World:
    """Give a fresh world.

    Returns
    -------
    world : `World`
        Clock and watch.
    """
    return World()


@pytest.mark.parametrize(
    ("after", "kind"),
    [(IDLE, "tracking_ended"), (status("Not Tracking"), "tracking_ended"), (LOST, "telescope_lost")],
)
def test_two_polls_report_a_stop(world: World, after: dict, kind: str) -> None:
    """Report it on the second poll, with the time of the first."""
    assert world.poll(TRACKING, after) is None
    first_poll_ms = round((UNIX_START + world.now) * 1000)

    assert world.poll(after) == {"kind": kind, "atUnixMs": first_poll_ms}
    assert world.poll(after, after)["atUnixMs"] == first_poll_ms


def test_one_odd_poll_is_nothing(world: World) -> None:
    """One poll that is not tracking, or not connected, reports nothing."""
    assert world.poll(TRACKING, IDLE, TRACKING, LOST, TRACKING, IDLE) is None


def test_a_backend_that_starts_on_a_still_mount_reports_nothing(world: World) -> None:
    """A stop needs tracking seen first."""
    assert world.poll(IDLE, IDLE, IDLE, LOST, LOST) is None


@pytest.mark.parametrize(
    "after",
    [
        status("Parked"),
        status("Idle", parked=True),
        status("Slewing"),
        status("Parking"),
        status("Unknown"),
    ],
)
def test_parked_and_passing_states_are_not_a_stop(world: World, after: dict) -> None:
    """Parking, slewing and unreadable states report nothing."""
    assert world.poll(TRACKING, after, after, after) is None


def test_a_slew_is_not_a_stop(world: World) -> None:
    """A moving mount reads as not tracking, and may settle before tracking."""
    slewing = [status("Idle", altitude) for altitude in (45, 50, 55, 55)]

    assert world.poll(TRACKING, *slewing, TRACKING) is None


def test_a_move_on_the_second_poll_is_not_a_stop(world: World) -> None:
    """The first poll of a slew can still read the start position."""
    assert world.poll(TRACKING, IDLE, status("Idle", 50), status("Idle", 50)) is None


@pytest.mark.parametrize("seconds_before", [0.0, ASKED_SECONDS - 5.0])
def test_a_stop_that_was_asked_for_is_not_reported(world: World, seconds_before: float) -> None:
    """A command shortly before explains the stop."""
    world.poll(TRACKING)
    world.command()
    world.now += seconds_before

    assert world.poll(IDLE, IDLE, IDLE) is None


def test_a_command_between_the_two_polls_explains_it(world: World) -> None:
    """A command given while the stop is being confirmed counts."""
    world.poll(TRACKING, IDLE)
    world.command(may_stop=False)

    assert world.poll(IDLE) is None


@pytest.mark.parametrize(("seconds_before", "may_stop"), [(ASKED_SECONDS + 5.0, True), (1.0, False)])
def test_an_old_or_harmless_command_does_not_explain_a_stop(
    world: World, seconds_before: float, may_stop: bool
) -> None:
    """An old command, or one such as tracking on, explains nothing."""
    world.poll(TRACKING)
    world.command(may_stop=may_stop)
    world.now += seconds_before

    assert world.poll(IDLE, IDLE)["kind"] == "tracking_ended"


@pytest.mark.parametrize("end", [TRACKING, status("Parked"), status("Idle", 50)])
def test_a_stop_ends_when_the_mount_tracks_parks_or_moves(world: World, end: dict) -> None:
    """The warning goes away with the reason for it."""
    assert world.poll(TRACKING, IDLE, IDLE) is not None

    assert world.poll(end) is None
    assert world.poll(end) is None


def test_a_stop_ends_at_a_command(world: World) -> None:
    """Any command ends it at once, without a poll."""
    world.poll(TRACKING, IDLE, IDLE)
    world.now += 1.0
    world.command(may_stop=False)

    assert world.watch.current() is None
    assert world.poll(IDLE) is None


def test_a_stop_ends_by_itself(world: World) -> None:
    """It is not shown for longer than the limit."""
    world.poll(TRACKING, IDLE, IDLE)
    world.now += STOP_LASTS_SECONDS - 10.0
    assert world.watch.current() is not None

    world.now += 10.0
    assert world.poll(IDLE, IDLE) is None


def test_the_service_feeds_the_watch_from_its_poll_only() -> None:
    """`poll` notes what it read; a plain status read does not."""
    service = TelescopeService(wayfinder=MagicMock())
    statuses = iter([TRACKING, IDLE, IDLE])
    service.get_status = lambda: next(statuses)

    for _ in range(3):
        polled = service.poll()

    assert service.get_unasked_stop()["kind"] == "tracking_ended"
    # The same stop is part of the status that the screens and the phone get.
    assert polled["unaskedStop"] == service.get_unasked_stop()


def test_a_watch_that_fails_leaves_the_poll_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A status detail never breaks the poll or the phone's feed."""
    service = TelescopeService(wayfinder=MagicMock())
    broken = MagicMock(side_effect=RuntimeError("no"))
    monkeypatch.setattr(service._stop_watch, "observe", broken)
    monkeypatch.setattr(service._stop_watch, "current", broken)
    service.get_status = lambda: dict(TRACKING)

    assert service.poll() == TRACKING
    assert service.get_unasked_stop() is None


def _call(path: str, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
    """Build a script's ``library:call`` request on the observatory.

    Returns
    -------
    request : `tuple`
        The method and its parameters.
    """
    return "library:call", {"library": "wayfinder", "path": path, "args": list(args), "kwargs": kwargs}


@pytest.mark.parametrize(
    ("request_", "may_stop"),
    [
        (("telescope:park", {}), True),
        (("telescope:unpark", {}), False),
        (("telescope:set_tracking", {"enabled": False}), True),
        (("telescope:set_tracking", {"enabled": True}), False),
        (("telescope:alignment_stop", {}), True),
        (("sequencer:stop", {"park": False}), True),
        (("sequencer:begin", {}), False),
        (("telescope:set_indi_property", {"property_name": "TELESCOPE_PARK"}), True),
        (("telescope:set_indi_property", {"property_name": "CCD_COOLER"}), None),
        (("telescope:status", {}), None),
        (("telescope:set_filter", {"filter_name": "L"}), None),
        (_call("observatory.mount.slew", "M 13"), True),
        (_call("observatory.mount.set_tracking", on=False), True),
        (_call("observatory.mount.set_tracking", True), False),
        (_call("observatory.mount.set_slew_rate", 1), None),
        (_call("observatory.stop", park=True), True),
        (_call("observatory.equipment.set_device_property", "Mount", "CONNECTION"), True),
        (_call("observatory.equipment.set_device_property", "Cam", name="CCD_COOLER"), None),
        (_call("observatory.get_status"), None),
        (("library:call", {"library": "astrometrics", "path": "observatory.stop"}), None),
    ],
)
def test_requests_that_command_the_mount(request_: tuple[str, dict], may_stop: bool | None) -> None:
    """Each request is a stopping command, a harmless one, or none."""
    assert mount_command_in_request(*request_) is may_stop


def test_the_listed_methods_exist() -> None:
    """A renamed RPC method cannot drop out of the list unnoticed."""
    assert set(mount_stop_watch._MOUNT_METHODS) <= set(RPC_METHODS)


@pytest.mark.anyio
async def test_the_dispatch_notes_a_command(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request through the RPC dispatch reaches the watch."""
    note = MagicMock()
    monkeypatch.setattr(initialized_container.telescope_service._stop_watch, "note_command", note)

    async def nothing(method: str, params: dict) -> None:
        """Stand in for the handler, so no device is touched."""

    monkeypatch.setattr(rpc_router.rpc_registry, "execute", nothing)

    await rpc_router.dispatch_rpc("telescope:park", {})
    await rpc_router.dispatch_rpc("target:list", {})

    note.assert_called_once_with(True)
