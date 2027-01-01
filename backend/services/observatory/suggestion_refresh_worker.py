"""Purpose: Run the suggestion refresh one run at a time.

Description: The planning library's `planner.suggest` creates, updates and
deletes suggested observations for tonight, adds calibration items to tonight's
checklist and gives a night that Ekos ran its observations. It reads the
quality numbers, so it should run when they change: after a quality
measurement run and after a frame sync.

Those triggers can arrive in bursts (a sync measures several targets), so this
worker keeps one set of targets that changed and one background thread:

* `request` adds targets to the set and starts the thread if none is running.
  It never waits and never raises.
* The thread takes the whole set, runs the refresh for those targets, and
  looks again. Targets that arrived during the run are handled by one more run.
  So at most one run is going and one is waiting, however many triggers come.
* A request with no target names means "refresh everything". It wins over any
  named targets in the same batch.
* A refresh that fails is logged, and its targets are tried again later: after
  a minute, then twice as long each time, up to half an hour. A new request
  tries at once. A failure never reaches the caller of `request`, so it cannot
  break an announcement.
* `watch_nights` asks for a refresh of everything when the program starts and
  when a new observing night begins, after any session is over.

The worker compares the suggestions before and after a run. When something
changed, it sends ``observations:changed``
with the counts (kind ``refreshed``) and the ids of the removed suggestions
(`deletedObservationIds`). If the run added checklist items, it also sends
``plan:changed`` for tonight's schedule.
"""

import logging
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError, ConfigurationError
from backend.services.error_logging import log_failure
from backend.services.infrastructure.background_logging import background_log_context
from backend.services.observatory.plan_service import PLANNED_STATUSES

logger = logging.getLogger(__name__)

RETRY_FIRST_SECONDS = 60.0
"""How long after a failed refresh it is tried again."""

RETRY_LONGEST_SECONDS = 1800.0
"""The longest wait between tries of a refresh that keeps failing."""

NIGHT_CHECK_SECONDS = 60.0
"""How often the night is looked at."""


class SuggestionRefreshWorker:
    """Run the suggestion refresh in the background, coalescing triggers."""

    def __init__(
        self, wayfinder: Any, socket_manager: Any = None, retry_first_s: float = RETRY_FIRST_SECONDS
    ) -> None:
        """Keep the Wayfinder that does the work and the event sender.

        Parameters
        ----------
        wayfinder : `wayfindinglib.Wayfinder`
            The shared Wayfinder.
        socket_manager : `SocketManager`, optional
            Sends events to the app windows. With none, nothing is announced.
        retry_first_s : `float`, optional
            How long after a failed refresh it is tried again.
        """
        self._retry_first_s = retry_first_s
        # Set by a request, to end the wait before another try.
        self._wake = threading.Event()
        self._stop_watching = threading.Event()
        self._is_session_going: Callable[[], bool] = lambda: False
        self._wayfinder = wayfinder
        self._socket_manager = socket_manager
        self._lock = threading.Lock()
        self._pending_targets: set[str] = set()
        self._refresh_everything = False
        self._has_pending = False
        self._thread: threading.Thread | None = None
        self._said = ""

    def request(self, target_ids: Iterable[str] | None = None) -> None:
        """Ask for a refresh. Returns at once and never raises.

        Parameters
        ----------
        target_ids : `Iterable` [`str`], optional
            The targets whose data changed. `None` or empty means refresh
            everything.
        """
        try:
            names = [] if target_ids is None else list(target_ids)
            with self._lock:
                if names:
                    self._pending_targets.update(names)
                else:
                    self._refresh_everything = True
                self._has_pending = True
                self._wake.set()
                if self._thread is not None and self._thread.is_alive():
                    return
                self._thread = threading.Thread(target=self._run, name="suggestion-refresh", daemon=True)
                self._thread.start()
        except Exception:  # a trigger must never fail the announcement that sent it
            logger.exception("Could not start the suggestion refresh")

    def watch_nights(
        self,
        is_session_going: Callable[[], bool],
        clock: Callable[[], float] = time.time,
        check_s: float = NIGHT_CHECK_SECONDS,
    ) -> None:
        """Refresh everything now and as each new night begins.

        It returns at once. While a session runs or is paused, the refresh
        waits until it is over.

        Parameters
        ----------
        is_session_going : callable
            Says whether a session holds the telescope. It reads no device.
        clock : callable, optional
            Gives the present time, in seconds since 1970.
        check_s : `float`, optional
            How often the night is looked at.
        """
        self._is_session_going = is_session_going
        self._stop_watching.clear()

        def watch() -> None:
            """Ask once for each night; the top of the thread."""
            asked = None
            while not self._stop_watching.is_set():
                try:
                    # The night of the schedule, which the suggestions are for.
                    night = observing_night_id(clock())
                    if night != asked and not is_session_going():
                        self.request()
                        asked = night
                except Exception:  # the watch must outlive one bad look
                    logger.exception("Could not check for a new night")
                self._stop_watching.wait(check_s)

        threading.Thread(target=watch, name="suggestion-nights", daemon=True).start()

    def stop_watching(self) -> None:
        """Stop looking for a new night (used by tests)."""
        self._stop_watching.set()

    def wait_until_idle(self, timeout: float = 10.0) -> bool:
        """Wait for the running thread to finish (used by tests).

        Parameters
        ----------
        timeout : `float`, optional
            The most seconds to wait.

        Returns
        -------
        idle : `bool`
            `True` if no run was going when the wait ended.
        """
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def _take_batch(self) -> tuple[bool, list[str] | None]:
        """Take the pending set, or say there is none.

        Returns
        -------
        found : `bool`
            `False` when nothing is waiting (the thread then ends).
        target_ids : `list` [`str`] or `None`
            The targets to refresh, or `None` for everything.
        """
        with self._lock:
            if not self._has_pending:
                self._thread = None
                return False, None
            everything = self._refresh_everything
            targets = sorted(self._pending_targets)
            self._pending_targets = set()
            self._refresh_everything = False
            self._has_pending = False
        return True, None if everything else targets

    def _run(self) -> None:
        """Run batches until none is waiting; the top of the thread."""
        delay_s = 0.0
        while True:
            found, target_ids = self._take_batch()
            if not found:
                return
            try:
                with background_log_context("suggestion-refresh"):
                    counts, changed_schedule = self._suggest(self._targets(target_ids))
            except ConfigurationError as error:
                # Such as no site set: a retry would not help; nothing failed.
                if str(error) != self._said:
                    self._said = str(error)
                    logger.info("No suggestions are made: %s", error.message)
                delay_s = 0.0
                continue
            except AstrometricsError as error:
                log_failure(logger, error, "The suggestion refresh failed")
                delay_s = self._wait_to_try_again(target_ids, delay_s)
                continue
            except Exception:  # the top of a background thread: log it, keep the worker alive
                logger.exception("The suggestion refresh failed")
                delay_s = self._wait_to_try_again(target_ids, delay_s)
                continue
            delay_s = 0.0
            try:
                self._announce(counts, changed_schedule)
            except Exception:  # an announcement must never stop the worker
                logger.exception("Could not announce the suggestion refresh")

    def _wait_to_try_again(self, target_ids: list[str] | None, last_delay_s: float) -> float:
        """Keep a failed batch and wait before it is tried again.

        Parameters
        ----------
        target_ids : `list` [`str`] or `None`
            The targets of the run that failed, or `None` for everything.
        last_delay_s : `float`
            The wait before that run, or 0 for the first try.

        Returns
        -------
        delay_s : `float`
            The wait taken now.
        """
        delay_s = min(max(last_delay_s * 2, self._retry_first_s), RETRY_LONGEST_SECONDS)
        with self._lock:
            asked_meanwhile = self._has_pending
            if target_ids is None:
                self._refresh_everything = True
            else:
                self._pending_targets.update(target_ids)
            self._has_pending = True
            self._wake.clear()
        if not asked_meanwhile:
            self._wake.wait(delay_s)
        # A session that began meanwhile is left alone until it is over.
        while self._is_session_going():
            self._wake.clear()
            self._wake.wait(delay_s)
        return delay_s

    def _targets(self, target_ids: list[str] | None) -> list[Target] | None:
        """Turn the target ids of a batch into the targets the library takes.

        Parameters
        ----------
        target_ids : `list` [`str`] or `None`
            The ids, or `None` for every target.

        Returns
        -------
        targets : `list` [`Target`] or `None`
            The library targets. An id the library no longer holds stays a
            bare target with that id, so the refresh notes that it has no
            report instead of failing the whole batch.
        """
        if target_ids is None:
            return None
        targets = self._wayfinder.astrometrics.targets
        return [targets.get(target_id) or Target(id=target_id) for target_id in target_ids]

    def _stored(self, night: str) -> tuple[dict[str, int], Any]:
        """Read the suggestions and tonight's schedule.

        Parameters
        ----------
        night : `str`
            Tonight.

        Returns
        -------
        revisions, schedule : `dict` [`str`, `int`], `ObservationSchedule`
            The revision of each suggestion by id, dismissed ones too, and
            the schedule the user planned (`None` with none).
        """
        planner = self._wayfinder.planner
        suggestions = planner.observations.query(status=["suggested", "dismissed"])
        schedules = planner.schedules.query(night=night, status=PLANNED_STATUSES, limit=1)
        return {item.id: item.revision for item in suggestions}, next(iter(schedules), None)

    def _records(self) -> dict[str, int]:
        """Read which observations hold pictures, and how often each changed.

        Returns
        -------
        revisions : `dict` [`str`, `int`]
            The revision of each observation with a night, by id.
        """
        found = self._wayfinder.planner.observations.query()
        return {item.id: item.revision for item in found if item.night is not None}

    def _suggest(self, targets: list[Target] | None) -> tuple[dict[str, Any], Any]:
        """Run the library's `suggest` for tonight and see what changed.

        Parameters
        ----------
        targets : `list` [`Target`] or `None`
            The targets, or `None` for all.

        Returns
        -------
        counts, changed_schedule : `dict` [`str`, `Any`],
        `ObservationSchedule`
            The counts of the event with the removed ids, and tonight's
            schedule if its checklist grew or darks moved onto it (else
            `None`).
        """
        night = observing_night_id(time.time())
        before, schedule_before = self._stored(night)
        recorded_before = self._records()
        self._wayfinder.planner.suggest(night, targets=targets)
        after, schedule = self._stored(night)
        recorded = self._records()
        # A suggestion the user accepted meanwhile left the list, but is there.
        deleted = [
            key
            for key in before.keys() - after.keys()
            if self._wayfinder.planner.observations.get(key) is None
        ]
        items_before = 0 if schedule_before is None else len(schedule_before.checklist)
        items_added = 0 if schedule is None else max(0, len(schedule.checklist) - items_before)
        # Darks that an earlier night did not finish move onto tonight's.
        darks_moved = getattr(schedule, "calibration", []) != getattr(schedule_before, "calibration", [])
        counts = {
            "added": len(after.keys() - before.keys()),
            "updated": sum(before[key] != after[key] for key in before.keys() & after.keys()),
            "deleted": len(deleted),
            # Past nights the run made records of.
            "recorded": sum(recorded_before.get(key) != revision for key, revision in recorded.items()),
            "checklist_items_added": items_added,
            "deleted_observation_ids": sorted(deleted),
        }
        return counts, schedule if items_added or darks_moved else None

    def _announce(self, counts: dict[str, Any], changed_schedule: Any) -> None:
        """Send the events for one finished refresh.

        Parameters
        ----------
        counts : `dict` [`str`, `Any`]
            What changed.
        changed_schedule : `ObservationSchedule` or `None`
            Tonight's schedule, if its checklist grew or darks moved onto it.
        """
        if self._socket_manager is None or not (any(counts.values()) or changed_schedule is not None):
            return
        if any(counts.values()):
            self._socket_manager.broadcast_ui_event_sync(
                "observations:changed",
                {"observation_id": None, "target_id": None, "kind": "refreshed", **counts},
            )
        if changed_schedule is not None:
            what = "checklist_added" if counts["checklist_items_added"] else "observations_changed"
            self._socket_manager.broadcast_ui_event_sync(
                "plan:changed",
                {
                    "schedule_id": changed_schedule.id,
                    "revision": changed_schedule.revision,
                    "changed": [what],
                },
            )
