"""Purpose: What a phone gets on ``/ws/events`` and ``/ws/rpc``.

Description: A phone uses the desktop's two sockets (see
`backend.routers.websockets`), with the header
``Authorization: Bearer <phone key>``. It gets every event except those in
`PHONE_CLOSED_EVENTS`, and may call every method except those in
``PHONE_CLOSED_METHODS``. Its motion calls also follow the rules of
`backend.services.infrastructure.phone_motion`. At most
`MAXIMUM_CONNECTIONS` phones are connected at once, and a phone whose key was
replaced or removed is closed with code 4401.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from astrometricslib.exceptions import ConflictError, PermissionDeniedError, to_error_info
from backend.container import container
from backend.public_interface import PHONE_CLOSED_METHODS
from backend.routers.rpc_router import RpcOutcome, dispatch_rpc
from backend.routers.rpc_socket import serve_rpc_socket
from backend.services.infrastructure import phone_access
from backend.services.infrastructure.phone_motion import MOTION_METHODS, RENEWED, SUPERSEDED, PhoneMotion
from backend.services.infrastructure.socket_manager import event_text

logger = logging.getLogger(__name__)

#: The events a phone is not sent: log lines, and requests meant for the
#: desktop window.
PHONE_CLOSED_EVENTS = frozenset({"log", "navigate-mode", "capture-window"})

#: The events where only the newest matters, because it holds the whole state.
_NEWEST_WINS_EVENTS = frozenset({"system_state_update", "handoff"})

#: The most phones connected at once, counted per socket.
MAXIMUM_CONNECTIONS = 8

#: Seconds between checks for a replaced key.
CHECK_SECONDS = 1.0

#: Seconds to wait for a phone to take a message before giving it up.
SEND_TIMEOUT_SECONDS = 10.0

#: The most bytes in one request from a phone. A plan or settings edit can be
#: several thousand bytes.
MAXIMUM_REQUEST_BYTES = 65536

#: The most bytes in one message on the events socket, where a phone only
#: sends pings.
MAXIMUM_PING_BYTES = 4096

#: Close codes: the key is wrong or gone, too long a message, too many phones.
CLOSE_UNAUTHORIZED = 4401
CLOSE_TOO_LONG = 1009
CLOSE_TOO_MANY = 4429

_connections = {"events": 0, "rpc": 0}


def is_phone(websocket: WebSocket) -> bool:
    """Report whether a handshake is a phone's, not the desktop's.

    Returns
    -------
    is_phone : `bool`
        `True` for a caller the gate marked as a phone, and for any caller
        with the phone key.
    """
    return bool(websocket.scope.get(phone_access.PHONE_CALL)) or phone_access.is_key_valid(
        phone_access.bearer_key(websocket.headers)
    )


async def _close(websocket: WebSocket, code: int = 1000) -> None:
    """Close a socket that may be gone or stalled."""
    with contextlib.suppress(RuntimeError, OSError, TimeoutError, WebSocketDisconnect):
        await asyncio.wait_for(websocket.close(code=code), SEND_TIMEOUT_SECONDS)


async def _admit(websocket: WebSocket, kind: str) -> str | None:
    """Check a handshake, and refuse it if it may not connect.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The handshake.
    kind : `str`
        ``"events"`` or ``"rpc"``.

    Returns
    -------
    key : `str` or `None`
        The phone's key, or `None` when the handshake was refused.
    """
    key = phone_access.bearer_key(websocket.headers)
    if not phone_access.is_key_valid(key):
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return None
    if _connections[kind] >= MAXIMUM_CONNECTIONS:
        # Accepted first: a phone cannot tell a refused handshake from a wrong
        # key, and would stop trying.
        await websocket.accept()
        await websocket.close(code=CLOSE_TOO_MANY)
        return None
    return key


async def _key_gone(key: str) -> None:
    """Return once the phone's key is replaced or removed."""
    while phone_access.read_key() == key:
        await asyncio.sleep(CHECK_SECONDS)


class _Outbox:
    """The events waiting for one phone.

    Adding one never waits, so a slow phone does not hold up the app's
    windows. A newer state replaces an older one that still waits. Other
    events can name different targets or nights, so each different one is
    kept. A phone that stops taking messages is dropped after
    `SEND_TIMEOUT_SECONDS`.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.pending: dict[tuple[str, str], str] = {}
        self.ready = asyncio.Event()

    def offer(self, message: dict, text: str) -> None:
        """Take an event from the `SocketManager`; never waits."""
        action = message.get("action")
        if action is None or action in PHONE_CLOSED_EVENTS:
            return
        if action in _NEWEST_WINS_EVENTS:
            kind = ""
        elif action == "library:changed":
            kind = str(message["payload"].get("domain", ""))
        else:
            kind = text
        self.pending[action, kind] = text
        self.ready.set()

    async def send_to(self, websocket: WebSocket) -> None:
        """Send what waits, for as long as the phone takes it."""
        while True:
            await self.ready.wait()
            self.ready.clear()
            while self.pending:
                text = self.pending.pop(next(iter(self.pending)))
                await asyncio.wait_for(websocket.send_text(text), SEND_TIMEOUT_SECONDS)


async def _discard_input(websocket: WebSocket) -> None:
    """Read and drop what the phone sends (its pings), until it leaves."""
    while (message := await websocket.receive())["type"] != "websocket.disconnect":
        if len((message.get("text") or "").encode()) > MAXIMUM_PING_BYTES:
            await websocket.close(code=CLOSE_TOO_LONG)
            return


async def _run_until_one_ends(*works: Any) -> None:
    """Run the tasks of a connection until any of them ends."""
    tasks = [asyncio.create_task(work) for work in works]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            # A phone that went away or stalled is not an error. A binary
            # message raises KeyError.
            if isinstance(result, Exception) and not isinstance(
                result, WebSocketDisconnect | OSError | RuntimeError | TimeoutError | KeyError
            ):
                logger.warning("A phone connection failed", exc_info=result)


async def serve_events(websocket: WebSocket) -> None:
    """Send a phone the current state, then the events it may see.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The phone's connection.
    """
    key = await _admit(websocket, "events")
    if key is None:
        return
    _connections["events"] += 1
    outbox = _Outbox()
    try:
        await websocket.accept()
        state = {
            "type": "UI_EVENT",
            "action": "system_state_update",
            "payload": container.astrometrics_service.get_state(),
        }
        outbox.offer(state, event_text(state))
        container.socket_manager.add_listener(outbox.offer)
        await _run_until_one_ends(outbox.send_to(websocket), _discard_input(websocket), _key_gone(key))
    finally:
        container.socket_manager.remove_listener(outbox.offer)
        _connections["events"] -= 1
        await _close(websocket, 1000 if phone_access.read_key() == key else CLOSE_UNAUTHORIZED)


def _phone_dispatch(key: str, motion: PhoneMotion) -> Callable:
    """Give the function that runs one phone's requests.

    Returns
    -------
    dispatch : callable
        Takes the method, parameters and encoder, as ``dispatch_rpc`` does.
    """

    async def dispatch(
        method: str, params: dict[str, Any], encode: Callable[[Any], Any] | None = None
    ) -> RpcOutcome:
        """Check the method and the key, then run the call.

        Returns
        -------
        outcome : `RpcOutcome`
            The result or the error.
        """
        refusal = None
        if method in PHONE_CLOSED_METHODS:
            refusal = PermissionDeniedError("This is not available on a phone.")
        elif phone_access.read_key() != key:
            refusal = PermissionDeniedError("The phone key was changed.")
        elif method not in MOTION_METHODS:
            return await dispatch_rpc(method, params, encode)
        else:
            logger.info("A phone asked for %s", method)
            outcome = await motion.call(method, params, encode)
            if outcome == RENEWED:
                return RpcOutcome(result=True, body=encode(True) if encode else None)
            if outcome != SUPERSEDED:
                return outcome
            # Marked, because a refusal for the user's attention, such as a
            # telescope too close to the horizon, is a conflict too.
            refusal = ConflictError("A stop arrived before this could be done.", details={"superseded": True})
        info = to_error_info(refusal)
        return RpcOutcome(error=info, rpc_code=info.rpc_code)

    return dispatch


async def serve_rpc(websocket: WebSocket) -> None:
    """Answer a phone's requests until it leaves or its key is gone.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The phone's connection.
    """
    key = await _admit(websocket, "rpc")
    if key is None:
        return
    _connections["rpc"] += 1
    motion = PhoneMotion(dispatch_rpc)
    try:
        await _run_until_one_ends(
            serve_rpc_socket(
                websocket, _phone_dispatch(key, motion), SEND_TIMEOUT_SECONDS, MAXIMUM_REQUEST_BYTES
            ),
            _key_gone(key),
        )
    finally:
        # First, so the stops do not wait for a socket that may be stalled.
        motion.close()
        _connections["rpc"] -= 1
        await _close(websocket, 1000 if phone_access.read_key() == key else CLOSE_UNAUTHORIZED)
