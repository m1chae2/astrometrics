"""Purpose: Serve app requests over the ``/ws/rpc`` WebSocket.

Description: A browser sends at most 6 HTTP/1.1 requests at a time to one
host, so a slow call can make quick calls wait in the browser's queue. This
socket has no such limit. The app sends ``{"id", "method", "params"}``; the
backend answers ``{"id", "result"}`` or ``{"id", "error"}``, in whatever order
the calls finish. Each call runs through `dispatch_rpc`, the same function
``POST /api/rpc`` uses, so lanes, timing and errors match. The caller has
already passed `authorize_websocket`. A phone's requests are served here too
(`backend.routers.phone_socket`), with its own checks around each call.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from backend.routers.rpc_router import dispatch_rpc
from backend.services.rpc_protocol import encode_rpc_socket_reply

logger = logging.getLogger(__name__)

#: The most calls one connection may have in flight at once. At start-up the
#: app sends about 70 calls together, so 128 lets all of them run with room to
#: spare. When it is reached, the backend stops reading new messages until a
#: call finishes, so a runaway client cannot pile up unlimited tasks.
MAX_IN_FLIGHT_CALLS = 128


def _parse_call(text: str) -> tuple[int, str, dict[str, Any]] | None:
    """Read one message from the app.

    Parameters
    ----------
    text : `str`
        The message text.

    Returns
    -------
    call : `tuple` or `None`
        The ``(id, method, params)`` of the call, or `None` if the message is
        not a call (for example the app's ``ping`` keep-alive).
    """
    try:
        message = json.loads(text)
    except ValueError:
        return None
    if not isinstance(message, dict):
        return None
    call_id, method, params = message.get("id"), message.get("method"), message.get("params", {})
    if isinstance(call_id, bool) or not isinstance(call_id, int) or not isinstance(method, str):
        return None
    return call_id, method, params if isinstance(params, dict) else {}


async def _answer_call(
    websocket: WebSocket,
    slots: asyncio.Semaphore,
    dispatch: Callable,
    send_timeout: float | None,
    call_id: int,
    method: str,
    params: dict[str, Any],
) -> None:
    """Run one call and send its reply, then free its place.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The connection to reply on.
    slots : `asyncio.Semaphore`
        Holds one place per call in flight; released here.
    dispatch : callable
        Runs the call, as `dispatch_rpc` does.
    send_timeout : `float` or `None`
        Seconds to wait for the client to take the reply.
    call_id : `int`
        The ``id`` the app sent, echoed in the reply.
    method : `str`
        The RPC method name.
    params : `dict` [`str`, `~typing.Any`]
        The parameters of the call.
    """
    try:
        outcome = await dispatch(method, params, lambda result: encode_rpc_socket_reply(call_id, result))
        if outcome.error is not None:
            text = encode_rpc_socket_reply(call_id, error=outcome.error.model_dump(by_alias=True))
        else:
            text = outcome.body
        await asyncio.wait_for(websocket.send_text(text), send_timeout)
    except Exception:
        logger.debug("Could not send the reply to %s (call %s)", method, call_id, exc_info=True)
    finally:
        slots.release()


async def serve_rpc_socket(
    websocket: WebSocket,
    dispatch: Callable | None = None,
    send_timeout: float | None = None,
    max_bytes: int | None = None,
) -> None:
    """Accept the connection and answer calls until the app disconnects.

    Each message runs as its own task, so a slow call does not hold up later
    ones. When the connection ends, the tasks still waiting are cancelled; a
    call whose worker thread is already running finishes, and its reply is
    dropped.

    Parameters
    ----------
    websocket : `~fastapi.WebSocket`
        The client connection, already authorized.
    dispatch : callable, optional
        Runs each call in the order received. Default: `dispatch_rpc`.
    send_timeout : `float`, optional
        Seconds to wait for the client to take a reply. Default: no limit.
    max_bytes : `int`, optional
        The longest message taken; a longer one closes the connection with
        code 1009. Default: no limit beyond the server's own.
    """
    await websocket.accept()
    slots = asyncio.Semaphore(MAX_IN_FLIGHT_CALLS)
    tasks: set[asyncio.Task[None]] = set()
    try:
        while True:
            text = await websocket.receive_text()
            if max_bytes is not None and len(text.encode()) > max_bytes:
                await websocket.close(code=1009)
                break
            call = _parse_call(text)
            if call is None:
                continue
            await slots.acquire()
            task = asyncio.create_task(
                _answer_call(websocket, slots, dispatch or dispatch_rpc, send_timeout, *call)
            )
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    except WebSocketDisconnect:
        logger.debug("RPC socket disconnected")
    finally:
        for task in list(tasks):
            task.cancel()
