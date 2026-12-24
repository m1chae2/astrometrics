"""Purpose: The two WebSockets of a phone, ``/ws/events`` and ``/ws/rpc``.

Description: This is all the phone's own server serves (`phone_app`, run over
TLS by `backend.services.infrastructure.phone_server`). The messages are those
of the desktop's sockets: events from the `SocketManager` and requests run by
``dispatch_rpc``. A phone gets less of both: only the events in `PHONE_EVENTS`
and only the methods in ``PHONE_RPC_METHODS``. Its motion calls also follow
the rules of `backend.services.infrastructure.phone_motion`.

A phone connects with the header ``Authorization: Bearer <phone key>`` (see
`backend.services.infrastructure.phone_access`). The key is never read from
the address, so it cannot end up in a log. A handshake with an ``Origin``
header is refused, because only a web page sends one. The session token does
not open these sockets, and the phone key opens nothing else. A wrong key is
answered after a short wait, at most `MAXIMUM_CONNECTIONS` phones are
connected at once, and a phone whose key was replaced or removed is closed
with code 4401.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import WebSocketRoute
from starlette.types import Receive, Scope, Send

from astrometricslib.exceptions import ConflictError, PermissionDeniedError, to_error_info
from backend.container import container
from backend.public_interface import PHONE_RPC_METHODS
from backend.routers.rpc_router import RpcOutcome, dispatch_rpc
from backend.routers.rpc_socket import serve_rpc_socket
from backend.services.infrastructure import phone_access, session_auth
from backend.services.infrastructure.phone_motion import MOTION_METHODS, RENEWED, SUPERSEDED, PhoneMotion

logger = logging.getLogger(__name__)

#: The events a phone is sent. Log lines and desktop requests are not.
PHONE_EVENTS = frozenset({"system_state_update", "handoff", "library:changed"})

#: The most phones connected at once, counted per socket.
MAXIMUM_CONNECTIONS = 8

#: Seconds to wait before refusing a wrong key.
WRONG_KEY_DELAY_SECONDS = 1.0

#: Seconds between checks for a replaced key.
CHECK_SECONDS = 1.0

#: Seconds to wait for a phone to take a message before giving it up.
SEND_TIMEOUT_SECONDS = 10.0

#: Close codes: the key is wrong or gone, a web page asked, too many phones.
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_TOO_MANY = 4429

_connections = {"events": 0, "rpc": 0}
_delayed_refusals = 0


def connected_phones() -> int:
    """Give the number of phone connections open now.

    Returns
    -------
    count : `int`
        The open sockets.
    """
    return sum(_connections.values())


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
    global _delayed_refusals
    if websocket.headers.get("origin") is not None:
        await websocket.close(code=CLOSE_FORBIDDEN)
        return None
    if _delayed_refusals >= MAXIMUM_CONNECTIONS:
        await websocket.close(code=CLOSE_TOO_MANY)
        return None
    scheme, _, supplied = websocket.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not phone_access.is_key_valid(supplied.strip()):
        logger.info("Refused a phone connection without the right phone key")
        # The wait slows down guessing.
        _delayed_refusals += 1
        try:
            await asyncio.sleep(WRONG_KEY_DELAY_SECONDS)
        finally:
            _delayed_refusals -= 1
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return None
    if _connections[kind] >= MAXIMUM_CONNECTIONS:
        # Accepted first: a phone cannot tell a refused handshake from a wrong
        # key, and would stop trying.
        await websocket.accept()
        await websocket.close(code=CLOSE_TOO_MANY)
        return None
    return phone_access.normalize_key(supplied)


async def _key_gone(key: str) -> None:
    """Return once the phone's key is replaced or removed."""
    while phone_access.read_key() == key:
        await asyncio.sleep(CHECK_SECONDS)


class _Outbox:
    """The events waiting for one phone.

    Only the newest of each kind is kept, so a slow phone holds a few
    messages at most and never holds up the app's windows.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.pending: dict[tuple[str, str], str] = {}
        self.ready = asyncio.Event()

    def offer(self, message: dict, text: str) -> None:
        """Take an event from the `SocketManager`; never waits."""
        action = message.get("action")
        if action not in PHONE_EVENTS:
            return
        domain = message["payload"].get("domain", "") if action == "library:changed" else ""
        self.pending[action, str(domain)] = text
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
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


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


async def events_socket(websocket: WebSocket) -> None:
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
        outbox.offer(state, json.dumps(state))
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
        if method not in PHONE_RPC_METHODS:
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
            refusal = ConflictError("A stop arrived before this could be done.")
        info = to_error_info(refusal)
        return RpcOutcome(error=info, rpc_code=info.rpc_code)

    return dispatch


async def rpc_socket(websocket: WebSocket) -> None:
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
            serve_rpc_socket(websocket, _phone_dispatch(key, motion), SEND_TIMEOUT_SECONDS), _key_gone(key)
        )
    finally:
        # First, so the stops do not wait for a socket that may be stalled.
        motion.close()
        _connections["rpc"] -= 1
        await _close(websocket, 1000 if phone_access.read_key() == key else CLOSE_UNAUTHORIZED)


_routes = Starlette(
    routes=[WebSocketRoute("/ws/events", events_socket), WebSocketRoute("/ws/rpc", rpc_socket)]
)


async def phone_app(scope: Scope, receive: Receive, send: Send) -> None:
    """Serve the phone's sockets to the local network; refuse all else.

    A connection from an address that is not local is refused before its
    key or anything else is looked at.

    Parameters
    ----------
    scope : `~starlette.types.Scope`
        The ASGI connection scope.
    receive : `~starlette.types.Receive`
        The ASGI receive channel.
    send : `~starlette.types.Send`
        The ASGI send channel.
    """
    client = scope.get("client")
    # A lifespan scope has no client. The server does not send one.
    if scope["type"] != "lifespan" and not session_auth.is_local_peer(client[0] if client else None):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": CLOSE_FORBIDDEN})
        else:
            await PlainTextResponse("Local network only.", status_code=403)(scope, receive, send)
        return
    # Nothing reads the query, and the server logs the address of a
    # handshake. A key put there by mistake must not reach the log.
    scope["query_string"] = b""
    await _routes(scope, receive, send)
