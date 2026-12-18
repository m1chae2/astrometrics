"""Purpose: Check that warm-ups wait for a quiet heavy lane.

Description: Tests `user_call`, `heavy_lane_is_quiet`,
`wait_for_quiet_heavy_lane` and `run_background` in
`backend.services.infrastructure.heavy_lane`.
"""

import asyncio
import threading
import time

import pytest

from backend.services.infrastructure import heavy_lane


@pytest.fixture(autouse=True)
def fresh_lane_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with no user heavy call on record."""
    monkeypatch.setattr(heavy_lane, "_user_calls_running", 0)
    monkeypatch.setattr(heavy_lane, "_last_user_call_time", float("-inf"))


def test_a_lane_with_no_user_calls_is_quiet() -> None:
    """With no user heavy call on record, the lane is quiet."""
    assert heavy_lane.heavy_lane_is_quiet(0.5)


def test_the_lane_is_not_quiet_during_or_just_after_a_user_call() -> None:
    """A running call, and the quiet period after it, both count as busy."""

    async def scenario() -> tuple[bool, bool, bool]:
        """Read the lane at three moments.

        Returns
        -------
        quiet : `tuple` [`bool`, `bool`, `bool`]
            Quietness during the call, just after it, and after the period.
        """
        async with heavy_lane.user_call():
            during = heavy_lane.heavy_lane_is_quiet(0.05)
        just_after = heavy_lane.heavy_lane_is_quiet(0.05)
        await asyncio.sleep(0.08)
        return during, just_after, heavy_lane.heavy_lane_is_quiet(0.05)

    assert asyncio.run(scenario()) == (False, False, True)


def test_waiting_ends_early_when_the_lane_goes_quiet() -> None:
    """The wait returns `True` soon after the last user call ends."""

    async def scenario() -> tuple[bool, float]:
        """Run a short user call, then wait for quiet.

        Returns
        -------
        result : `tuple` [`bool`, `float`]
            Whether the lane went quiet, and the seconds waited.
        """
        async with heavy_lane.user_call():
            pass
        started = time.monotonic()
        was_quiet = await heavy_lane.wait_for_quiet_heavy_lane(0.1, 5.0, 0.01)
        return was_quiet, time.monotonic() - started

    was_quiet, waited = asyncio.run(scenario())
    assert was_quiet
    assert waited < 1.0


def test_waiting_gives_up_at_the_limit_while_the_user_stays_busy() -> None:
    """A user call that never ends cannot hold a warm-up forever."""

    async def scenario() -> bool:
        """Wait for quiet while a user call is running.

        Returns
        -------
        was_quiet : `bool`
            Whether the lane went quiet.
        """
        async with heavy_lane.user_call():
            return await heavy_lane.wait_for_quiet_heavy_lane(0.1, 0.2, 0.01)

    assert asyncio.run(scenario()) is False


def test_the_lane_is_not_quiet_until_the_quiet_period_after_ready() -> None:
    """After ready the lane is busy for the quiet period; calls restart it."""

    async def scenario() -> tuple[bool, bool, bool]:
        """Read the lane after the ready mark, after a call, and later.

        Returns
        -------
        quiet : `tuple` [`bool`, `bool`, `bool`]
            Quietness right after ready, after a call inside the period,
            and after a full period with no call.
        """
        heavy_lane.note_lane_ready()
        right_after = heavy_lane.heavy_lane_is_quiet(0.1)
        await asyncio.sleep(0.07)
        async with heavy_lane.user_call():
            pass
        await asyncio.sleep(0.07)
        pushed_back = heavy_lane.heavy_lane_is_quiet(0.1)
        await asyncio.sleep(0.05)
        return right_after, pushed_back, heavy_lane.heavy_lane_is_quiet(0.1)

    assert asyncio.run(scenario()) == (False, False, True)


def test_a_light_call_pushes_the_quiet_period_back_and_a_polled_one_does_not() -> None:
    """Any RPC call restarts the quiet period, except the timer polls."""
    from backend.routers import rpc_router

    async def scenario() -> tuple[bool, bool]:
        """Run one light call and one polled call, each from a quiet lane.

        Returns
        -------
        quiet : `tuple` [`bool`, `bool`]
            Quietness right after the light call, and right after the
            polled call (which came first).
        """
        await rpc_router.run_in_lane("telescope:status", lambda: None)
        after_polled = heavy_lane.heavy_lane_is_quiet(0.5)
        await rpc_router.run_in_lane("system:get_config", lambda: None)
        return heavy_lane.heavy_lane_is_quiet(0.5), after_polled

    assert "telescope:status" in rpc_router.POLLED_METHODS
    assert asyncio.run(scenario()) == (False, True)


def test_a_long_running_light_call_keeps_the_lane_busy() -> None:
    """A light call still running holds the lane busy past the quiet period."""
    from backend.routers import rpc_router

    async def scenario() -> tuple[bool, bool]:
        """Read the lane while a slow light call runs, and after it ends.

        Returns
        -------
        quiet : `tuple` [`bool`, `bool`]
            Quietness during the call (after more than the quiet period)
            and just after it ends.
        """
        task = asyncio.create_task(rpc_router.run_in_lane("ingestion:scan", lambda: time.sleep(0.3)))
        await asyncio.sleep(0.2)
        during = heavy_lane.heavy_lane_is_quiet(0.05)
        await task
        return during, heavy_lane.heavy_lane_is_quiet(0.05)

    assert asyncio.run(scenario()) == (False, False)


def test_a_long_background_step_does_not_hold_up_heavy_requests() -> None:
    """Heavy requests finish at once while a long background step runs."""
    heavy_lane._heavy_lane_limiters.clear()
    heavy_lane._background_lane_limiters.clear()
    release = threading.Event()

    async def scenario() -> tuple[list[str], bool]:
        """Run two heavy calls and a second background step beside a slow one.

        Returns
        -------
        answers : `tuple` [`list` [`str`], `bool`]
            The heavy calls' answers, and whether the second background
            step was still waiting when they finished.
        """
        slow = asyncio.create_task(heavy_lane.run_background(release.wait, 10.0))
        queued = asyncio.create_task(heavy_lane.run_background(lambda: "later"))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        answers = await asyncio.wait_for(
            asyncio.gather(
                *(heavy_lane.run_heavy(lambda: "ok") for _ in range(heavy_lane.HEAVY_LANE_SLOTS + 2))
            ),
            timeout=2.0,
        )
        assert time.monotonic() - started < 1.0
        still_waiting = not queued.done()
        release.set()
        await asyncio.gather(slow, queued)
        return list(answers), still_waiting

    answers, still_waiting = asyncio.run(scenario())
    heavy_lane._heavy_lane_limiters.clear()
    heavy_lane._background_lane_limiters.clear()

    assert answers == ["ok"] * (heavy_lane.HEAVY_LANE_SLOTS + 2)
    assert still_waiting
