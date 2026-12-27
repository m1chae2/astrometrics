"""Purpose: Test that a park is followed until the mount stands parked."""

import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ExternalServiceError, HardwareError
from wayfindinglib.observatory.control import park_watch
from wayfindinglib.observatory.control.park_watch import ParkWatch


class Mount:
    """A mount that answers with one state after the other."""

    def __init__(self, *states: object) -> None:
        """Take the states; the last one stays."""
        self.states = list(states)
        self.parks = self.stops = 0
        self.refuses = False

    async def park_state(self) -> object:
        """Give the next state.

        Returns
        -------
        state : `object`
            Or raise it, when it is an error.
        """
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(state, Exception):
            raise state
        return state

    async def park(self) -> bool:
        """Count a new try.

        Returns
        -------
        is_taken : `bool`
            Always, or a refusal.

        Raises
        ------
        HardwareError
            When it is set to refuse.
        """
        self.parks += 1
        if self.refuses:
            raise HardwareError("refused")
        return True

    async def abort_motion(self) -> bool:
        """Count a stop.

        Returns
        -------
        is_taken : `bool`
            Always.
        """
        self.stops += 1
        return True


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """Look often, and give up soon."""
    monkeypatch.setattr(park_watch, "_POLL_SECONDS", 0.005)
    monkeypatch.setattr(park_watch, "_LONGEST_PARK_SECONDS", 0.1)


def _context(mount: Mount) -> SimpleNamespace:
    """Build what the watch needs.

    Returns
    -------
    context : `types.SimpleNamespace`
        With the app in command.
    """
    policy = SimpleNamespace(is_authoritative=lambda capability: True)
    return SimpleNamespace(mount_driver=mount, mount_commands=1, delegation_policy=lambda: policy)


def _watch(context: SimpleNamespace, meanwhile: Callable[[], None] = lambda: None) -> str | None:
    """Watch one park to its end.

    Returns
    -------
    failure : `str` or `None`
        What the person is told.
    """
    watch = ParkWatch()
    watch.begin(context)
    meanwhile()
    watch._thread.join(timeout=5.0)
    assert not watch._thread.is_alive()
    return watch.failure(context)


@pytest.mark.parametrize(
    "states",
    [
        ("parking", "parking", "parked"),
        ("parking", ExternalServiceError("no route"), "parked"),
        (None,),
    ],
    ids=["parked", "link lost for a moment", "cannot say"],
)
def test_a_park_that_arrives_needs_nothing(states: tuple) -> None:
    """Nor does a mount that cannot say how far it is."""
    mount = Mount(*states)
    assert _watch(_context(mount)) is None
    assert (mount.parks, mount.stops) == (0, 0)


def test_a_park_that_ends_elsewhere_is_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second one arrives."""
    mount = Mount("parking", "elsewhere", "parking", "parked")
    assert _watch(_context(mount)) is None
    assert (mount.parks, mount.stops) == (1, 0)


@pytest.mark.parametrize("state", ["elsewhere", "parking"], ids=["stops on the way", "takes too long"])
def test_after_three_tries_the_mount_is_stopped_and_the_person_told(state: str) -> None:
    """The next command of the app takes the sentence away."""
    mount = Mount(state)
    context = _context(mount)
    watch = ParkWatch()
    watch.begin(context)
    watch._thread.join(timeout=5.0)
    assert (mount.parks, mount.stops) == (2, 1)
    assert "did not park after several tries" in str(watch.failure(context))
    context.mount_commands += 1
    assert watch.failure(context) is None


def test_a_refused_second_try_is_told() -> None:
    """The driver has stopped the mount already."""
    mount = Mount("elsewhere")
    mount.refuses = True
    assert "did not park" in str(_watch(_context(mount)))


def test_another_program_is_not_fought() -> None:
    """The mount follows the sky again, and this app did not ask."""
    mount = Mount("parking", "moved_away")
    assert "did not ask for it" in str(_watch(_context(mount)))
    assert (mount.parks, mount.stops) == (0, 0)


def test_a_mount_that_is_out_of_reach_is_told() -> None:
    """Nobody knows whether it parked."""
    assert "did not say" in str(_watch(_context(Mount(ExternalServiceError("no route")))))


def test_a_stop_by_the_person_ends_the_watch() -> None:
    """It is no failure, and nothing is sent after it."""
    mount = Mount("parking")
    context = _context(mount)

    def stop() -> None:
        """Press Stop, after which the mount stands elsewhere."""
        time.sleep(0.02)
        context.mount_commands += 1
        mount.states = ["elsewhere"]

    assert _watch(context, stop) is None
    assert (mount.parks, mount.stops) == (0, 0)
