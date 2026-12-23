"""Purpose: The view-only status WebSocket for a phone, ``/ws/monitor``.

Description: This is all the phone's own server serves (`phone_app`, run by
`backend.services.infrastructure.phone_server`). The main backend has no such
route. A phone connects with the header ``Authorization: Bearer <phone
key>`` (see `backend.services.infrastructure.phone_access`). The key is never
read from the address, so it cannot end up in a log. A handshake with an
``Origin`` header is refused, because only a web page sends one. The session
token does not open this socket, and the phone key opens nothing else.

The socket sends one JSON object after connecting, then again only when the
content changed. It acts on nothing the phone sends. A wrong key is answered
after a short wait, at most `MAXIMUM_CONNECTIONS` phones are connected at
once, and a phone whose key was replaced or removed is closed with code 4401.
"""

import asyncio
import contextlib
import json
import logging
import time

from fastapi import WebSocket, WebSocketDisconnect
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import WebSocketRoute
from starlette.types import Receive, Scope, Send

from backend.container import container
from backend.services.infrastructure import phone_access, session_auth
from backend.services.infrastructure.phone_monitor import without_position

logger = logging.getLogger(__name__)

#: The most phones connected at once.
MAXIMUM_CONNECTIONS = 8

#: Seconds to wait before refusing a wrong key.
WRONG_KEY_DELAY_SECONDS = 1.0

#: Seconds between checks for a change and for a replaced key.
CHECK_SECONDS = 1.0

#: The shortest time between two messages that differ only in position or
#: guiding error.
POSITION_SECONDS = 5.0

#: Seconds to wait for a phone to take a message before giving it up.
SEND_TIMEOUT_SECONDS = 10.0

#: Close codes: the key is wrong or gone, a web page asked, too many phones.
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_TOO_MANY = 4429

_connections = 0
_delayed_refusals = 0


async def _refuse_wrong_key(websocket: WebSocket) -> None:
    """Refuse a wrong key, after a wait that slows down guessing.

    Only `MAXIMUM_CONNECTIONS` refusals wait at once; the caller refuses any
    further handshake without looking at its key.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The handshake to refuse.
    """
    global _delayed_refusals
    _delayed_refusals += 1
    try:
        await asyncio.sleep(WRONG_KEY_DELAY_SECONDS)
    finally:
        _delayed_refusals -= 1
    await websocket.close(code=CLOSE_UNAUTHORIZED)


async def _discard_input(websocket: WebSocket) -> None:
    """Read and drop what the phone sends, until it leaves."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


async def _stream(websocket: WebSocket, key: str) -> None:
    """Send the status, then each change, while the key stays the same.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The accepted connection.
    key : `str`
        The key the phone connected with, as saved.
    """
    sent: dict | None = None
    sent_at = 0.0
    while phone_access.read_key() == key:
        try:
            snapshot = await container.phone_monitor_feed.snapshot()
        except Exception:
            # The phone keeps what it has; the next round tries again.
            logger.warning("Could not read the status for a phone", exc_info=True)
            snapshot = sent
        if (
            snapshot is not None
            and snapshot != sent
            and (
                sent is None
                or without_position(snapshot) != without_position(sent)
                or time.monotonic() - sent_at >= POSITION_SECONDS
            )
        ):
            await asyncio.wait_for(websocket.send_text(json.dumps(snapshot)), SEND_TIMEOUT_SECONDS)
            sent, sent_at = snapshot, time.monotonic()
        await asyncio.sleep(CHECK_SECONDS)
    await websocket.close(code=CLOSE_UNAUTHORIZED)


def connected_phones() -> int:
    """Give the number of phones connected now.

    Returns
    -------
    count : `int`
        The open connections.
    """
    return _connections


async def monitor_websocket(websocket: WebSocket) -> None:
    """Send a phone the telescope status and running jobs. View only.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The phone's connection.
    """
    global _connections
    if websocket.headers.get("origin") is not None:
        await websocket.close(code=CLOSE_FORBIDDEN)
        return
    if _delayed_refusals >= MAXIMUM_CONNECTIONS:
        await websocket.close(code=CLOSE_TOO_MANY)
        return
    scheme, _, supplied = websocket.headers.get("authorization", "").partition(" ")
    supplied = supplied.strip()
    if scheme.lower() != "bearer" or not phone_access.is_key_valid(supplied):
        logger.info("Refused a phone connection without the right phone key")
        await _refuse_wrong_key(websocket)
        return
    if _connections >= MAXIMUM_CONNECTIONS:
        # Accepted first: a phone cannot tell a refused handshake from a wrong
        # key, and would stop trying.
        await websocket.accept()
        await websocket.close(code=CLOSE_TOO_MANY)
        return
    _connections += 1
    try:
        await websocket.accept()
        tasks = [
            asyncio.create_task(_stream(websocket, phone_access.normalize_key(supplied))),
            asyncio.create_task(_discard_input(websocket)),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            for result in await asyncio.gather(*tasks, return_exceptions=True):
                # A phone that went away is not an error.
                if isinstance(result, Exception) and not isinstance(
                    result, WebSocketDisconnect | OSError | RuntimeError
                ):
                    logger.warning("A phone connection failed", exc_info=result)
    finally:
        _connections -= 1
        with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
            await websocket.close()


_routes = Starlette(routes=[WebSocketRoute("/ws/monitor", monitor_websocket)])


async def phone_app(scope: Scope, receive: Receive, send: Send) -> None:
    """Serve ``/ws/monitor`` to the local network; refuse everything else.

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
    if not session_auth.is_local_peer(client[0] if client else None):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": CLOSE_FORBIDDEN})
        else:
            await PlainTextResponse("Local network only.", status_code=403)(scope, receive, send)
        return
    # Nothing reads the query, and the server logs the address of a
    # handshake. A key put there by mistake must not reach the log.
    scope["query_string"] = b""
    await _routes(scope, receive, send)
