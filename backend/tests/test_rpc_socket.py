"""Tests for the ``/ws/rpc`` WebSocket that carries app requests.

They check the handshake, that a call returns a result, that errors match
``POST /api/rpc``, that replies may arrive out of order, and that a closed
connection cancels its waiting calls. They also check the lanes: a read the
app gives up on while it waits is skipped, a write never is, and waiting sky
map reads leave a place for a star list.
"""

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from astrometricslib.exceptions import ConflictError
from backend.routers import rpc_router
from backend.routers.rpc_router import rpc_registry
from backend.services.infrastructure import session_auth
from backend.services.infrastructure.heavy_lane import call_given_up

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


def test_a_read_given_up_while_it_waits_never_runs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancel drops a waiting read, not a running or unknown one."""
    release, started, ran = threading.Event(), threading.Event(), []

    def sky(tag: int) -> int:
        """Hold the place until released.

        Returns
        -------
        tag : `int`
            The call's own number.
        """
        ran.append(tag)
        started.set()
        release.wait(5)
        return tag

    def health() -> str:
        """Answer.

        Returns
        -------
        answer : `str`
            Always ``"ok"``.
        """
        return "ok"

    monkeypatch.setitem(rpc_registry._handlers, "planetarium:get_sources", sky)
    monkeypatch.setitem(rpc_registry._handlers, "system:health", health)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        connection.send_text(_call(1, "planetarium:get_sources", {"tag": 1}))
        assert started.wait(5)
        connection.send_text(_call(2, "planetarium:get_sources", {"tag": 2}))
        connection.send_text(_call(3, "planetarium:get_sources", {"tag": 3}))
        # The running call, a waiting one and one that does not exist.
        for call_id in (1, 2, 999):
            connection.send_text(json.dumps({"cancel": call_id}))
        # Messages are read in order, so this answer means they were read.
        connection.send_text(_call(4, "system:health"))
        assert json.loads(connection.receive_text()) == {"id": 4, "result": "ok"}
        release.set()
        replies = {reply["id"]: reply for reply in (json.loads(connection.receive_text()) for _ in range(3))}
        connection.send_text(json.dumps({"cancel": 1}))
        connection.send_text(_call(5, "system:health"))
        assert json.loads(connection.receive_text())["id"] == 5

    assert ran == [1, 3]
    assert (replies[1]["result"], replies[3]["result"]) == (1, 3)
    assert replies[2]["error"]["code"] == "conflict"


def test_waiting_sky_reads_leave_a_place_for_a_star_list(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four sky map reads run one at a time, so a star list is not held up."""
    release, started, ran = threading.Event(), threading.Event(), []

    def sky(tag: int) -> int:
        """Hold the place until released.

        Returns
        -------
        tag : `int`
            The call's own number.
        """
        ran.append(tag)
        started.set()
        release.wait(5)
        return tag

    def stars() -> str:
        """Answer at once.

        Returns
        -------
        answer : `str`
            Always ``"stars"``.
        """
        return "stars"

    monkeypatch.setitem(rpc_registry._handlers, "planetarium:get_sources", sky)
    monkeypatch.setitem(rpc_registry._handlers, "stars:query_filtered", stars)
    with client.websocket_connect(URL, headers=ORIGIN) as connection:
        for tag in (1, 2, 3, 4):
            connection.send_text(_call(tag, "planetarium:get_sources", {"tag": tag}))
        assert started.wait(5)
        connection.send_text(_call(9, "stars:query_filtered"))
        assert json.loads(connection.receive_text()) == {"id": 9, "result": "stars"}
        assert ran == [1]
        release.set()
        answered = sorted(json.loads(connection.receive_text())["id"] for _ in range(4))

    assert answered == [1, 2, 3, 4]


@pytest.mark.parametrize(
    ("method", "runs"),
    [("stars:query_filtered", False), ("target:update", True), ("system:save_config", True)],
)
def test_a_write_given_up_still_runs(method: str, runs: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Even a write that waits in the heavy lane is never skipped."""
    monkeypatch.setattr(rpc_router, "HEAVY_METHODS", rpc_router.HEAVY_METHODS | {method})
    ran: list[int] = []

    async def scenario() -> None:
        """Run the work for a call the app has given up on."""
        given_up = threading.Event()
        given_up.set()
        call_given_up.set(given_up)
        try:
            await rpc_router.run_in_lane(method, ran.append, 1)
        except ConflictError:
            pass

    asyncio.run(scenario())

    assert bool(ran) is runs


def test_the_heavy_lane_holds_reads_only() -> None:
    """A call in the heavy lane can be skipped, so none may act or write."""
    writes = set(rpc_router.LIBRARY_WRITE_METHODS) | rpc_router.SETTING_WRITE_METHODS
    commands = {"telescope", "guiding", "sequencer", "processing", "ingestion", "analysis"}
    # It works the chart out from stored numbers, and starts nothing.
    reads = {"processing:stacking_gain"}

    assert rpc_router.HEAVY_METHODS.isdisjoint(writes)
    heavy = rpc_router.HEAVY_METHODS - reads
    assert not [method for method in heavy if method.split(":")[0] in commands]
    assert rpc_router.SKY_METHODS <= rpc_router.HEAVY_METHODS
