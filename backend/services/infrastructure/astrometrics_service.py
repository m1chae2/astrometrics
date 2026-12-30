"""Centralized state coordinator and telemetry service.

Aggregates active status updates from all services into a single,
unified source of truth and broadcasts state changes automatically to
connected UI clients.
"""

import asyncio
import logging
from threading import Lock
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.services.infrastructure.socket_manager import SocketManager

logger = logging.getLogger(__name__)


class AstrometricsService:
    """Aggregate live status from other services into one system state.

    Combines telescope, camera, and processing updates from all
    services into a single thread-safe system state, and broadcasts
    state changes to the UI via SocketManager.
    """

    def __init__(self, socket_manager: SocketManager) -> None:
        """Initialize the service with an injected socket manager.

        Parameters
        ----------
        socket_manager : `SocketManager`
            The active backend socket manager instance used to
            broadcast state updates to connected UI clients.
        """
        self.socket_manager = socket_manager
        self._lock = Lock()
        self._loop = None
        try:
            self._loop = asyncio.get_event_loop()
        except RuntimeError as exc:
            logger.debug("No event loop available at construction time: %s", exc)

        # Unified System State
        self._state: dict[str, Any] = {
            "telescope": {
                "ra": "00 00 00",
                "dec": "+00 00 00",
                "altitude": "0.0",
                "azimuth": "0.0",
                "tracking_status": "Idle",
                "connection_status": "Disconnected",
                "temperature": "0.0",
                "humidity": "0.0",
                "filter": None,
                "focuser_position": 0,
                "unasked_stop": None,
            },
            "processing": [],
            "health": {
                "resources": {"system_ram_usage_percent": 0.0, "vram_status": "Unknown"},
                "indi": {"status": "Disconnected"},
            },
            # Whether another program holds the library claim, so this
            # backend can only read (see `library_claim`).
            "library": {"read_only": False, "holder_process_id": None, "holder_command": ""},
            # What the user must act on now (see `SystemAlert`). None until
            # the telescope was read: the apps then change nothing.
            "alerts": None,
            # The observing session (see `SessionState`). None until read.
            "session": None,
        }

    def get_state(self) -> dict[str, Any]:
        """Retrieve a copy of the active system state.

        Returns
        -------
        state : `dict`
            A shallow copy of the current system state dictionary.
        """
        with self._lock:
            # Shallow copy is sufficient here; nested dicts are always
            # replaced wholesale, never mutated in place.
            return dict(self._state)

    def update_telescope_state(self, updates: dict[str, Any]) -> None:
        """Update the telescope state and broadcast the change.

        Nothing is sent when the merged state is the same as before, so the
        telescope can be read every two seconds without sending the app the
        same state again.

        Parameters
        ----------
        updates : `dict`
            One or more telescope parameters to merge into the
            existing telescope state.
        """
        with self._lock:
            merged = {**self._state["telescope"], **updates}
            if merged == self._state["telescope"]:
                return
            self._state["telescope"].update(updates)
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def update_processing_jobs(self, jobs: list[dict[str, Any]]) -> None:
        """Update the active background processing jobs and broadcast.

        Nothing is sent when the list is the same as before, so the job list
        can be read again every few seconds without flooding the app.

        Parameters
        ----------
        jobs : `list` of `dict`
            Active processing job metadata dicts, replacing the
            previously tracked list.
        """
        with self._lock:
            if self._state["processing"] == jobs:
                return
            self._state["processing"] = jobs
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def update_health_metrics(self, category: str, updates: dict[str, Any]) -> None:
        """Update system health status metrics and broadcast the state update.

        Nothing is sent when the merged metrics are the same as before.

        ### Parameters
        - category: Either 'resources' or 'indi'.
        - updates: Dict of health status metrics.
        """
        with self._lock:
            current = self._state["health"].get(category)
            if current is None or {**current, **updates} == current:
                return
            current.update(updates)
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def update_library_status(self, status: dict[str, Any]) -> None:
        """Update who holds the library claim and broadcast the change.

        Nothing is sent when the status is the same as before.

        Parameters
        ----------
        status : `dict`
            ``read_only``, ``holder_process_id`` and ``holder_command``, as
            `LibraryClaim.status` gives them.
        """
        with self._lock:
            if self._state["library"] == status:
                return
            self._state["library"] = dict(status)
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def update_alerts(self, alerts: list[dict[str, str]]) -> None:
        """Replace the raised alerts and broadcast the change.

        Nothing is sent when the list is the same as before.

        Parameters
        ----------
        alerts : `list` of `dict`
            Every alert raised now, with the fields of `SystemAlert`.
        """
        with self._lock:
            if self._state["alerts"] == alerts:
                return
            self._state["alerts"] = list(alerts)
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def update_session(self, session: dict[str, Any]) -> None:
        """Keep the state of the observing session and broadcast a change.

        Nothing is sent when the state is the same as before.

        Parameters
        ----------
        session : `dict`
            The fields of `SessionState`.
        """
        with self._lock:
            if self._state["session"] == session:
                return
            self._state["session"] = dict(session)
            state_to_send = dict(self._state)

        self._broadcast_event("system_state_update", state_to_send)

    def announce_job_ended(self, job: dict[str, Any]) -> None:
        """Tell every app that a job ended. It is sent once for each job.

        Parameters
        ----------
        job : `dict` [`str`, `Any`]
            The job's full record, with how it ended.
        """
        self._broadcast_event("job:ended", job)

    def announce_skyline_map_changed(self) -> None:
        """Tell every app that the map of the open sky changed."""
        self._broadcast_event("skyline:map_changed", {})

    def broadcast_library_changed(self, domain: str, reason: str) -> None:
        """Tell every app window that library data changed.

        Parameters
        ----------
        domain : `str`
            The kind of data: ``targets``, ``stars``, ``settings`` or
            ``jobs`` (any of the data may be new).
        reason : `str`
            What changed it: the RPC method of the write, or a short name
            such as ``library:claimed``.
        """
        self._broadcast_event("library:changed", {"domain": domain, "reason": reason})

    def _broadcast_event(self, action: str, payload: dict) -> None:
        """Broadcast the action and payload to all WebSocket clients."""
        if not self.socket_manager:
            return

        if not self._loop:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError as exc:
                logger.debug("No running event loop available: %s", exc)

        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.socket_manager.dispatch_ui_event(action, payload), self._loop
            )
