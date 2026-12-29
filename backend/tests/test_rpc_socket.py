"""Tests for the ``/ws/rpc`` WebSocket that carries app requests.

They check the handshake, that a call returns a result, that errors match
``POST /api/rpc``, that replies may arrive out of order, and that a closed
connection cancels its waiting calls.
"""

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.routers.rpc_router import rpc_registry
from backend.services.infrastructure import session_auth

ORIGIN = {"origin": "http://localhost:5173"}
URL = f"/ws/rpc?token={session_auth.SESSION_TOKEN}"


def _call(call_id: int, method: str, params: dict[str, Any] | None = None) -> str:
    """Build the text of one call message.

    Returns
    -------
    text : `str`
        The JSON text the app would send.
    """
    return json.dumps({"id": call_id, "method": method, "params": params or {}})


def test_handshake_without_token_is_closed(client: TestClient) -> None:
    """The socket needs the session token, like ``/ws/events``."""
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/rpc", headers=ORIGIN) as connection:
            connection.receive_text()


def test_call_returns_result(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A call gets ``{"id", "result"}`` with the handler's data."""

    async def handler(value: int) -> dict[str, int]:
        """Double a number.

        Returns
        -------
        result : `dict` [`str`, `int`]
            The doubled number.
        """
        await asyncio.sleep(0)
        return {"double": value * 2}

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(7, "system:health", {"value": 4}))
        assert json.loads(connection.receive_text()) == {"id": 7, "result": {"double": 8}}


def test_unknown_method_gives_same_error_info_as_http(client: TestClient) -> None:
    """An unknown method gives the ErrorInfo the HTTP route gives."""
    http = client.post("/api/rpc", json={"jsonrpc": "2.0", "method": "no:such", "params": {}, "id": 1}).json()
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(3, "no:such"))
        reply = json.loads(connection.receive_text())
    assert reply["id"] == 3
    assert "result" not in reply
    expected = dict(http["error"]["data"])
    actual = dict(reply["error"])
    # Each call has its own request id.
    expected.pop("request_id", None)
    actual.pop("request_id", None)
    assert actual == expected
    assert actual["code"] == "not_found"


def test_two_calls_answer_out_of_order(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow call does not hold up a quick one that comes after it."""

    async def handler(delay: float) -> float:
        """Wait, then say how long.

        Returns
        -------
        delay : `float`
            The wait in seconds.
        """
        await asyncio.sleep(delay)
        return delay

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(1, "system:health", {"delay": 0.4}))
        connection.send_text(_call(2, "system:health", {"delay": 0.0}))
        first = json.loads(connection.receive_text())
        second = json.loads(connection.receive_text())
    assert [first["id"], second["id"]] == [2, 1]


def test_disconnect_cancels_waiting_calls(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing the connection cancels the calls still waiting."""
    started = threading.Event()
    cancelled = threading.Event()

    async def handler() -> None:
        """Wait until cancelled.

        Raises
        ------
        asyncio.CancelledError
            When the connection closes.
        """
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(1, "system:health"))
        assert started.wait(5)
    assert cancelled.wait(5), "the waiting call was not cancelled"


def test_messages_that_are_not_calls_are_ignored(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The keep-alive ``ping`` and bad messages do not end the connection."""

    async def handler() -> str:
        """Answer.

        Returns
        -------
        answer : `str`
            Always ``"ok"``.
        """
        await asyncio.sleep(0)
        return "ok"

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text("ping")
        connection.send_text("[1]")
        connection.send_text(json.dumps({"id": "x", "method": "system:health"}))
        connection.send_text(_call(9, "system:health"))
        deadline = time.monotonic() + 5
        reply = json.loads(connection.receive_text())
        assert time.monotonic() < deadline
    assert reply == {"id": 9, "result": "ok"}


class _Unencodable:
    """A value whose conversion to JSON raises."""

    def serialize(self) -> None:
        """Fail the way a broken result would.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("cannot encode")


def test_encoding_failure_is_an_error_reply_on_the_socket(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A result that cannot be encoded gives an ``{"id", "error"}`` reply."""

    async def handler() -> _Unencodable:
        """Return a value that cannot be encoded.

        Returns
        -------
        value : `_Unencodable`
            The broken value.
        """
        await asyncio.sleep(0)
        return _Unencodable()

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(5, "system:health"))
        reply = json.loads(connection.receive_text())
    assert reply["id"] == 5
    assert reply["error"]["code"] == "internal"


def test_encoding_failure_is_an_error_envelope_over_http(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A result that cannot be encoded gives an error envelope, not a 500."""

    async def handler() -> _Unencodable:
        """Return a value that cannot be encoded.

        Returns
        -------
        value : `_Unencodable`
            The broken value.
        """
        await asyncio.sleep(0)
        return _Unencodable()

    monkeypatch.setitem(rpc_registry._handlers, "system:health", handler)
    response = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": "system:health", "params": {}, "id": 1}
    )
    assert response.status_code == 200
    assert response.json()["error"]["data"]["code"] == "internal"
