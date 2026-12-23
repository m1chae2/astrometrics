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
* A refresh that fails is logged and the worker goes on. A failure never
  reaches the caller of `request`, so it cannot break an announcement.

The worker compares the suggestions before and after a run. When something
changed, it sends ``observations:changed``
with the counts (kind ``refreshed``) and the ids of the removed suggestions
(`deletedObservationIds`). If the run added checklist items, it also sends
``plan:changed`` for tonight's package.
"""

import logging
import threading
import time
from collections.abc import Iterable
from typing import Any

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from backend.services.error_logging import log_failure
from backend.services.infrastructure.background_logging import background_log_context
from backend.services.observatory.plan_service import PLANNED_STATUSES

logger = logging.getLogger(__name__)


class SuggestionRefreshWorker:
    """Run the suggestion refresh in the background, coalescing triggers."""

    def __init__(self, wayfinder: Any, socket_manager: Any = None) -> None:
        """Keep the Wayfinder that does the work and the event sender.

        Parameters
        ----------
        wayfinder : `wayfindinglib.Wayfinder`
            The shared Wayfinder.
        socket_manager : `SocketManager`, optional
            Sends events to the app windows. With none, nothing is announced.
        """
        self._wayfinder = wayfinder
        self._socket_manager = socket_manager
        self._lock = threading.Lock()
        self._pending_targets: set[str] = set()
        self._refresh_everything = False
        self._has_pending = False
        self._thread: threading.Thread | None = None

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
                if self._thread is not None and self._thread.is_alive():
                    return
                self._thread = threading.Thread(target=self._run, name="suggestion-refresh", daemon=True)
                self._thread.start()
        except Exception:  # a trigger must never fail the announcement that sent it
            logger.exception("Could not start the suggestion refresh")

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
        while True:
            found, target_ids = self._take_batch()
            if not found:
                return
            try:
                with background_log_context("suggestion-refresh"):
                    counts, checklist_package = self._suggest(self._targets(target_ids))
            except AstrometricsError as error:
                log_failure(logger, error, "The suggestion refresh failed")
                continue
            except Exception:  # the top of a background thread: log it, keep the worker alive
                logger.exception("The suggestion refresh failed")
                continue
            try:
                self._announce(counts, checklist_package)
            except Exception:  # an announcement must never stop the worker
                logger.exception("Could not announce the suggestion refresh")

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
        """Read the suggestions and tonight's package.

        Parameters
        ----------
        night : `str`
            Tonight.

        Returns
        -------
        revisions, package : `dict` [`str`, `int`], `ObservationPackage`
            The revision of each suggestion by id, dismissed ones too, and
            the package the user planned (`None` with none).
        """
        planner = self._wayfinder.planner
        suggestions = planner.observations.query(status=["suggested", "dismissed"])
        packages = planner.packages.query(night=night, status=PLANNED_STATUSES, limit=1)
        return {item.id: item.revision for item in suggestions}, next(iter(packages), None)

    def _suggest(self, targets: list[Target] | None) -> tuple[dict[str, Any], Any]:
        """Run the library's `suggest` for tonight and see what changed.

        Parameters
        ----------
        targets : `list` [`Target`] or `None`
            The targets, or `None` for all.

        Returns
        -------
        counts, checklist_package : `dict` [`str`, `Any`], `ObservationPackage`
            The counts of the event with the removed ids, and tonight's
            package if its checklist grew (else `None`).
        """
        night = observing_night_id(time.time())
        before, package_before = self._stored(night)
        result = self._wayfinder.planner.suggest(night, targets=targets)
        after, package = self._stored(night)
        # A suggestion the user accepted meanwhile left the list, but is there.
        deleted = [
            key
            for key in before.keys() - after.keys()
            if self._wayfinder.planner.observations.get(key) is None
        ]
        items_before = 0 if package_before is None else len(package_before.checklist)
        items_added = 0 if package is None else max(0, len(package.checklist) - items_before)
        counts = {
            "added": len(after.keys() - before.keys()),
            "updated": sum(before[key] != after[key] for key in before.keys() & after.keys()),
            "deleted": len(deleted),
            "recorded": sum(item.status not in ("suggested", "dismissed") for item in result.observations),
            "checklistItemsAdded": items_added,
            "deletedObservationIds": sorted(deleted),
        }
        return counts, package if items_added else None

    def _announce(self, counts: dict[str, Any], checklist_package: Any) -> None:
        """Send the events for one finished refresh.

        Parameters
        ----------
        counts : `dict` [`str`, `Any`]
            What changed.
        checklist_package : `ObservationPackage` or `None`
            Tonight's package, if its checklist grew.
        """
        if self._socket_manager is None or not any(counts.values()):
            return
        self._socket_manager.broadcast_ui_event_sync(
            "observations:changed",
            {"observationId": None, "targetId": None, "kind": "refreshed", **counts},
        )
        if checklist_package is not None:
            self._socket_manager.broadcast_ui_event_sync(
                "plan:changed",
                {
                    "packageId": checklist_package.id,
                    "revision": checklist_package.revision,
                    "changed": ["checklist_added"],
                },
            )
