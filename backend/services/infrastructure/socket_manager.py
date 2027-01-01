"""WebSocket connection registry and broadcast helper for the UI."""

import asyncio
import json
import logging
from collections.abc import Callable

from fastapi import WebSocket, WebSocketDisconnect

from backend.services.rpc_protocol import serialize_rpc_result

logger = logging.getLogger(__name__)


def event_text(event: dict) -> str:
    """Write an event as JSON that every app can read.

    Python writes a value that is not a number as ``NaN``, which is not JSON:
    a window then drops the whole event. Such a value is sent as ``null``.

    Returns
    -------
    text : `str`
        The JSON text.
    """
    try:
        return json.dumps(event, allow_nan=False)
    except ValueError:
        return json.dumps(serialize_rpc_result(event), allow_nan=False)


class SocketManager:
    """Manage active websocket connections and broadcast events."""

    def __init__(self) -> None:
        """Start with no clients and keep the event loop, if there is one."""
        self.active_connections: list[WebSocket] = []
        # Told of each event without being waited for (the phones).
        self._listeners: list[Callable[[dict, str], None]] = []
        self._loop = None
        try:
            self._loop = asyncio.get_event_loop()
        except RuntimeError as exc:
            logger.debug("No event loop available at construction time: %s", exc)

    async def connect(self, websocket: WebSocket) -> None:
        """Accept `websocket` and register it as an active connection."""
        await websocket.accept()
        # Capture the running loop if not already set
        if not self._loop:
            self._loop = asyncio.get_running_loop()
        self.active_connections.append(websocket)
        logger.info("Client connected. Active connections: %s", len(self.active_connections))

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove `websocket` from the active connection list."""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info("Client disconnected. Active connections: %s", len(self.active_connections))

    def add_listener(self, listener: Callable[[dict, str], None]) -> None:
        """Also hand every event to `listener`, with its JSON text.

        It is called on the event loop and must return at once.
        """
        self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[dict, str], None]) -> None:
        """Stop handing events to `listener`."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    async def broadcast(self, message: dict) -> None:
        """Broadcast a JSON message to all connected clients."""
        payload = event_text(message)
        dead_connections = []

        for listener in self._listeners:
            listener(message, payload)

        for connection in self.active_connections:
            try:
                await connection.send_text(payload)
            except (WebSocketDisconnect, RuntimeError, OSError) as e:
                # The client went away or the socket is already closed.
                logger.warning("Failed to send to client: %s", e)
                dead_connections.append(connection)

        # Cleanup dead connections
        for dead in dead_connections:
            self.disconnect(dead)

    async def dispatch_ui_event(self, action: str, payload: dict | None = None) -> None:
        """Send a standardized UI event to all connected clients."""
        if payload is None:
            payload = {}
        event = {"type": "UI_EVENT", "action": action, "payload": payload}
        await self.broadcast(event)

    def broadcast_log(self, message: str, level: str = "INFO") -> None:
        """Broadcast a log message to all connected clients.

        Safe to call from any thread.
        """
        event = {
            "type": "UI_EVENT",
            "action": "log",
            "payload": {
                "message": message,
                "level": level,
                "timestamp": logging.Formatter().formatTime(
                    logging.LogRecord("", 0, "", 0, "", None, None), "%H:%M:%S"
                ),
            },
        }

        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event), self._loop)

    def broadcast_ui_event_sync(self, action: str, payload: dict | None = None) -> None:
        """Broadcast a UI event synchronously from any background thread.

        Parameters
        ----------
        action : `str`
            The action identifier for the UI event (e.g. 'handoff').
        payload : `dict`, optional
            Data payload to serialize into the event.
        """
        if payload is None:
            payload = {}
        event = {"type": "UI_EVENT", "action": action, "payload": payload}
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event), self._loop)


class SocketLoggingHandler(logging.Handler):
    """Custom logging handler that broadcasts logs via SocketManager."""

    def __init__(self, socket_manager: SocketManager) -> None:
        super().__init__()
        self.socket_manager = socket_manager

    def emit(self, record: logging.LogRecord) -> None:
        """Format `record` and broadcast it to connected clients."""
        try:
            msg = self.format(record)
            self.socket_manager.broadcast_log(msg, record.levelname)
        except Exception:
            self.handleError(record)
