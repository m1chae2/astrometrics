"""Purpose: Tests for the automatic download of finished camera frames.

Description: Checks `AutoDownloadService` with a fake sync service, a fake
clock and fake timers (no hardware, no ssh, no real waiting).
"""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from backend.services.observatory import auto_download_service as module
from backend.services.observatory.auto_download_service import AutoDownloadService


class FakeTimer:
    """A timer that fires only when a test says so."""

    def __init__(self, interval: float, function: Callable[[], None]) -> None:
        """Remember the delay and the function."""
        self.interval = interval
        self.function = function
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        """Mark the timer started."""
        self.started = True

    def cancel(self) -> None:
        """Mark the timer cancelled."""
        self.cancelled = True

    def fire(self) -> None:
        """Call the function unless the timer was cancelled."""
        if not self.cancelled:
            self.function()


class FakeSyncService:
    """Records start_sync calls; a test finishes them by hand."""

    def __init__(self) -> None:
        """Start with nothing running."""
        self.running: set[str] = set()
        self.started: list[tuple[str, Callable[[str, Any], None] | None]] = []
        self.log_syncs = 0
        self.log_reply: dict = {"started": True}
        self.log_error: Exception | None = None

    def start_automatic_log_sync(self) -> dict:
        """Count the log sync start, or fail or say busy as a test asks.

        Returns
        -------
        reply : `dict`
            The reply the test set.
        """
        if self.log_error is not None:
            raise self.log_error
        if self.log_reply.get("started"):
            self.log_syncs += 1
        return self.log_reply

    def is_syncing(self, object_id: str) -> bool:
        """Return whether `object_id` is marked running.

        Returns
        -------
        running : `bool`
            `True` while marked running.
        """
        return object_id in self.running

    def start_automatic_sync(
        self, object_id: str, on_finished: Callable[[str, Any], None] | None = None
    ) -> dict:
        """Record the start and mark the target running.

        Returns
        -------
        reply : `dict`
            A started reply.
        """
        if object_id in self.running:
            return {"started": False, "target_id": object_id, "reason": "already running"}
        self.started.append((object_id, on_finished))
        self.running.add(object_id)
        return {"started": True}


class Rig:
    """A service wired to fakes."""

    def __init__(self, enabled: bool = True) -> None:
        """Build the service."""
        self.enabled = enabled
        self.now = 1000.0
        self.timers: list[FakeTimer] = []
        self.idle_timers: list[FakeTimer] = []
        self.sync = FakeSyncService()
        self.service = AutoDownloadService(
            sync_service=self.sync,
            is_enabled=lambda: self.enabled,
            timer_factory=self._make_timer,
            clock=lambda: self.now,
        )

    def _make_timer(self, interval: float, function: Callable[[], None]) -> FakeTimer:
        """Make and keep a fake timer.

        Returns
        -------
        timer : `FakeTimer`
            The new timer.
        """
        timer = FakeTimer(interval, function)
        if interval == module.IDLE_FINAL_LOG_SYNC_SECONDS:
            self.idle_timers.append(timer)
        else:
            self.timers.append(timer)
        return timer

    def frame(self, target: str | None = "M 31") -> None:
        """Send one complete frame: exposing, then idle."""
        self.service.on_camera_status("Exposing (1s)", target)
        self.service.on_camera_status("Idle", target)


def test_sync_starts_after_the_delay() -> None:
    """A frame end sets one delayed timer; firing it starts the sync."""
    rig = Rig()
    rig.frame()
    assert [timer.interval for timer in rig.timers] == [module.FILE_WRITE_DELAY_SECONDS]
    assert rig.timers[0].started
    assert rig.sync.started == []
    rig.timers[0].fire()
    assert [name for name, _ in rig.sync.started] == ["M 31"]


def test_no_target_or_setting_off_means_no_sync() -> None:
    """No target, or the setting off, means nothing is scheduled."""
    rig = Rig()
    rig.frame(None)
    assert rig.timers == []
    off = Rig(enabled=False)
    off.frame()
    assert off.timers == [] and off.sync.started == []
    # Turned off after the timer was set: the fire does nothing.
    rig.frame()
    rig.enabled = False
    rig.timers[0].fire()
    assert rig.sync.started == []


def test_second_frame_while_waiting_adds_no_second_timer() -> None:
    """One pending timer per target."""
    rig = Rig()
    rig.frame()
    rig.frame()
    assert len(rig.timers) == 1


def test_running_sync_defers_and_runs_once_after() -> None:
    """A running sync defers the start; one sync starts after."""
    rig = Rig()
    rig.sync.running.add("M 31")
    rig.frame()
    rig.timers[0].fire()
    assert rig.sync.started == []
    assert rig.timers[1].interval == module.BUSY_RECHECK_SECONDS
    rig.sync.running.clear()
    rig.timers[1].fire()
    assert len(rig.sync.started) == 1


def test_minimum_interval_between_starts() -> None:
    """A start within the interval waits for the interval to end."""
    rig = Rig()
    rig.frame()
    rig.timers[0].fire()
    rig.sync.running.clear()
    rig.now += 2.0
    rig.frame()
    rig.timers[1].fire()
    assert len(rig.sync.started) == 1
    assert rig.timers[2].interval == pytest.approx(module.MINIMUM_INTERVAL_SECONDS - 2.0)
    rig.now += module.MINIMUM_INTERVAL_SECONDS - 2.0
    rig.timers[2].fire()
    assert len(rig.sync.started) == 2


def test_different_targets_are_independent() -> None:
    """Each target has its own timer."""
    rig = Rig()
    rig.frame("M 31")
    rig.frame("M 13")
    assert len(rig.timers) == 2


def test_finish_only_logs_and_sends_no_event() -> None:
    """The finish listener sends no event; the sync service does."""
    rig = Rig()
    rig.frame()
    rig.timers[0].fire()
    on_finished = rig.sync.started[0][1]
    assert on_finished is not None
    on_finished("M 31", SimpleNamespace(transferred=3))
    on_finished("M 31", None)


def test_stop_cancels_timers_and_refuses_new_ones() -> None:
    """Shutdown cancels what is pending and nothing is scheduled afterward."""
    rig = Rig()
    rig.frame()
    rig.service.stop()
    assert rig.timers[0].cancelled
    rig.frame("M 13")
    assert len(rig.timers) == 1
    rig.timers[0].fire()
    assert rig.sync.started == []


def _finish_frame_sync(rig: Rig, target: str = "M 31") -> None:
    """Fire the frame timer and finish the sync it started."""
    rig.timers[-1].fire()
    on_finished = rig.sync.started[-1][1]
    assert on_finished is not None
    rig.sync.running.clear()
    on_finished(target, SimpleNamespace(transferred=1))


def test_log_sync_follows_a_frame_sync_only_after_five_minutes() -> None:
    """The first frame sync starts a log sync; one soon after does not."""
    rig = Rig()
    rig.frame()
    _finish_frame_sync(rig)
    assert rig.sync.log_syncs == 1
    rig.now += 100.0
    rig.frame()
    _finish_frame_sync(rig)
    assert rig.sync.log_syncs == 1
    rig.now += module.GUIDE_LOG_MINIMUM_INTERVAL_SECONDS
    rig.frame()
    _finish_frame_sync(rig)
    assert rig.sync.log_syncs == 2


def test_final_log_sync_runs_after_imaging_stops() -> None:
    """Each frame end keeps one idle timer; firing it while Idle syncs logs."""
    rig = Rig()
    rig.frame()
    rig.frame()
    assert len(rig.idle_timers) == 2
    assert rig.idle_timers[0].cancelled
    rig.now += module.IDLE_FINAL_LOG_SYNC_SECONDS
    rig.idle_timers[-1].fire()
    assert rig.sync.log_syncs == 1


def _finish(rig: Rig, added: int | None) -> None:
    """Fire the newest timer and finish its sync with this many new frames."""
    rig.timers[-1].fire()
    on_finished = rig.sync.started[-1][1]
    assert on_finished is not None
    rig.sync.running.clear()
    on_finished("M 31", None if added is None else SimpleNamespace(transferred=added))


@pytest.mark.parametrize("nothing", [0, None])
def test_a_file_that_comes_late_is_fetched_by_a_later_look(nothing: int | None) -> None:
    """The last frame of a target has no later frame to start a sync."""
    rig = Rig()
    rig.frame()
    _finish(rig, nothing)

    rig.now += 100.0
    assert [timer.interval for timer in rig.timers[1:]] == [module.LOOK_AGAIN_SECONDS[0]]
    _finish(rig, 1)

    assert len(rig.sync.started) == 2
    assert len(rig.timers) == 2


def test_the_last_frame_of_the_night_belongs_to_the_target_it_was_begun_on() -> None:
    """The session ends before the frame is seen to end."""
    rig = Rig()
    rig.service.on_camera_status("Exposing (3s)", "M 31")
    rig.service.on_camera_status("Exposing (1s)", None)
    rig.service.on_camera_status("Idle", None)
    rig.timers[0].fire()

    assert [target for target, _ in rig.sync.started] == ["M 31"]


def test_a_frame_seen_to_end_on_the_next_target_belongs_to_the_one_before() -> None:
    """The next target can be named before the last frame's end is seen."""
    rig = Rig()
    rig.service.on_camera_status("Exposing (3s)", "M 31")
    rig.service.on_camera_status("Idle", "M 13")
    rig.timers[0].fire()
    rig.service.on_camera_status("Exposing (3s)", "M 13")
    rig.service.on_camera_status("Idle", "M 13")
    rig.timers[1].fire()

    assert [target for target, _ in rig.sync.started] == ["M 31", "M 13"]


def test_a_frame_without_a_target_is_not_given_an_old_one() -> None:
    """A picture taken by hand after the session starts no download."""
    rig = Rig()
    rig.frame("M 31")
    rig.frame(None)

    assert len(rig.timers) == 1


def test_the_app_stops_looking_until_the_next_frame() -> None:
    """A focus picture is never saved, so the looks must come to an end."""
    rig = Rig()
    rig.frame()
    for _ in range(1 + len(module.LOOK_AGAIN_SECONDS)):
        _finish(rig, 0)
        rig.now += 100.0
    waits = [module.FILE_WRITE_DELAY_SECONDS, *module.LOOK_AGAIN_SECONDS]
    assert [timer.interval for timer in rig.timers] == waits

    rig.frame()
    _finish(rig, 0)

    assert rig.timers[-1].interval == module.LOOK_AGAIN_SECONDS[0]


def test_the_last_target_is_synced_once_more_after_imaging_stops() -> None:
    """It fetches a last frame that came later than every look."""
    rig = Rig()
    rig.frame()
    _finish(rig, 1)
    rig.now += module.IDLE_FINAL_LOG_SYNC_SECONDS
    rig.idle_timers[-1].fire()

    _finish(rig, 1)

    assert [target for target, _ in rig.sync.started] == ["M 31", "M 31"]


def test_final_log_sync_waits_while_a_frame_is_exposing() -> None:
    """A camera that is exposing again is not the end of imaging."""
    rig = Rig()
    rig.frame()
    rig.service.on_camera_status("Exposing (500s)", "M 31")
    rig.idle_timers[-1].fire()
    assert rig.sync.log_syncs == 0


def test_setting_off_means_no_log_sync() -> None:
    """With the setting off neither the follow-up nor the final sync runs."""
    rig = Rig()
    rig.frame()
    rig.timers[0].fire()
    rig.enabled = False
    on_finished = rig.sync.started[0][1]
    assert on_finished is not None
    on_finished("M 31", None)
    rig.idle_timers[-1].fire()
    assert rig.sync.log_syncs == 0


def test_busy_log_sync_is_skipped_quietly() -> None:
    """A busy answer starts nothing, logs nothing and keeps no start time."""
    rig = Rig()
    rig.sync.log_reply = {"started": False, "reason": "already running"}
    rig.frame()
    _finish_frame_sync(rig)
    rig.sync.log_reply = {"started": True}
    rig.frame()
    _finish_frame_sync(rig)
    assert rig.sync.log_syncs == 1


def test_failing_log_sync_warns_and_frames_continue(caplog: pytest.LogCaptureFixture) -> None:
    """A failed log start logs one warning; the next frame still downloads."""
    rig = Rig()
    rig.sync.log_error = RuntimeError("no network")
    rig.frame()
    _finish_frame_sync(rig)
    assert [record.levelname for record in caplog.records if "guide log" in record.message] == ["WARNING"]
    rig.now += 60.0
    rig.frame()
    rig.timers[-1].fire()
    assert len(rig.sync.started) == 2


def test_stop_cancels_the_idle_timer() -> None:
    """Shutdown cancels the last log sync timer too."""
    rig = Rig()
    rig.frame()
    rig.service.stop()
    assert rig.idle_timers[0].cancelled


def test_pending_timer_count_follows_the_timers() -> None:
    """The count is the waiting timers, and zero after a stop."""
    rig = Rig()
    assert rig.service.pending_timer_count() == 0
    rig.frame()
    assert rig.service.pending_timer_count() == 1
    rig.service.stop()
    assert rig.service.pending_timer_count() == 0


def test_the_logs_are_copied_once_when_the_telescope_is_first_reached() -> None:
    """Later polls that reach it start nothing more."""
    rig = Rig()
    for _ in range(3):
        rig.service.on_computer_reached()
    assert rig.sync.log_syncs == 1


def test_first_reach_copies_nothing_when_automatic_download_is_off() -> None:
    """The setting that stops automatic copies stops this one too."""
    rig = Rig(enabled=False)
    rig.service.on_computer_reached()
    assert rig.sync.log_syncs == 0


def test_a_first_copy_that_cannot_start_never_raises() -> None:
    """The status poll goes on."""
    rig = Rig()
    rig.sync.log_error = RuntimeError("no thread")
    rig.service.on_computer_reached()
    assert rig.sync.log_syncs == 0
