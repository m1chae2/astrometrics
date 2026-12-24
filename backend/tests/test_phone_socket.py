"""Purpose: Tests for what another computer and a phone can reach.

Description: Another computer on the local network gets only
``/ws/events`` and ``/ws/rpc``, and only with the phone key. A phone gets the
desktop's messages, but only some events and methods. Its motion calls keep
their order, a stop never waits, and an arrow it no longer holds is stopped
for it.
"""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from astrometricslib.exceptions import PermissionDeniedError
from backend import main_backend
from backend.container import Container
from backend.launch_contract import REAL_CONFIG_HOME_VARIABLE
from backend.routers import phone_socket
from backend.services.infrastructure import phone_access, phone_motion, session_auth
from backend.services.infrastructure.socket_manager import SocketManager

pytestmark = pytest.mark.usefixtures("desktop")

LEFT = {"direction": "W", "start": True}
RELEASE = {"direction": "W", "start": False}


@pytest.fixture(autouse=True)
def key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Make a key in the test's own folder and shorten the waits.

    Returns
    -------
    key : `str`
        The phone key, without dashes.
    """
    monkeypatch.setenv(REAL_CONFIG_HOME_VARIABLE, str(tmp_path))
    monkeypatch.setattr(phone_access, "WRONG_KEY_DELAY_SECONDS", 0.05)
    monkeypatch.delenv("ASTROMETRICS_BIND_HOST", raising=False)
    monkeypatch.setattr(phone_socket, "CHECK_SECONDS", 0.02)
    return phone_access.create_key()


@pytest.fixture
def desktop(initialized_container: Container, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Put stand-ins behind the real RPC dispatch.

    Returns
    -------
    desktop : `types.SimpleNamespace`
        The telescope and alignment services, and the calls made, in order.
    """
    calls: list = []
    telescope = MagicMock()
    alignment = MagicMock()

    def record(name: str) -> object:
        """Note a call and accept it.

        Returns
        -------
        function : callable
            The stand-in method.
        """

        def function(*args: object, **kwargs: object) -> bool:
            """Note the call.

            Returns
            -------
            accepted : `bool`
                Always `True`.
            """
            calls.append((name, kwargs))
            return True

        return function

    telescope.manual_move.side_effect = record("move")
    telescope.abort_motion.side_effect = record("abort")
    telescope.park_telescope.side_effect = record("park")
    telescope.get_recent_status.return_value = {"trackingStatus": "Tracking", "unaskedStop": None}
    alignment.start_alignment.side_effect = record("align")
    alignment.cancel_alignment.side_effect = record("align_stop")
    socket_manager = SocketManager()
    monkeypatch.setattr(initialized_container, "socket_manager", socket_manager)
    monkeypatch.setattr(initialized_container, "telescope_service", telescope)
    monkeypatch.setattr(initialized_container, "alignment_service", alignment)
    return SimpleNamespace(
        telescope=telescope, alignment=alignment, calls=calls, socket_manager=socket_manager, record=record
    )


async def _app(scope: dict, receive: Callable, send: Callable) -> None:
    """Serve the backend's app without its start-up work."""
    if scope["type"] != "lifespan":
        await main_backend.app(scope, receive, send)
        return
    while (kind := (await receive())["type"]) != "lifespan.shutdown":
        await send({"type": f"{kind}.complete"})
    await send({"type": "lifespan.shutdown.complete"})


def _client(peer: str = "192.168.1.20") -> TestClient:
    """Give a client like a phone on the network: no token, no Origin.

    Returns
    -------
    client : `~fastapi.testclient.TestClient`
        A client with that address.
    """
    return TestClient(_app, client=(peer, 50000), base_url="http://192.168.1.9:5000")


def _bearer(secret: str) -> dict[str, str]:
    """Build the header a phone sends.

    Returns
    -------
    headers : `dict`
        The ``Authorization`` header.
    """
    return {"Authorization": f"Bearer {secret}"}


@pytest.fixture
def rpc(key: str) -> Iterator:
    """Connect to the phone's request socket.

    Yields
    ------
    connection : `~starlette.testclient.WebSocketTestSession`
        The open socket.
    """
    with _client() as client, client.websocket_connect("/ws/rpc", headers=_bearer(key)) as connection:
        yield connection


def _send(connection: object, call_id: int, method: str, params: dict | None = None) -> None:
    """Send a request the way the desktop's UI does."""
    connection.send_text(json.dumps({"id": call_id, "method": method, "params": params or {}}))


def _ask(connection: object, call_id: int, method: str, params: dict | None = None) -> dict:
    """Send a request and give its reply.

    Returns
    -------
    reply : `dict`
        The reply with that id.
    """
    _send(connection, call_id, method, params)
    reply = json.loads(connection.receive_text())
    assert reply["id"] == call_id
    return reply


def _wait_for(condition: object, seconds: float = 3.0) -> None:
    """Wait until a condition holds, or fail."""
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "the condition never held"
        time.sleep(0.01)


def _moves(desktop: SimpleNamespace) -> list:
    """List the move calls' ``start`` values, and aborts.

    Returns
    -------
    moves : `list`
        `True`, `False` or ``"abort"``, in order.
    """
    return [kw.get("start", "abort") for name, kw in desktop.calls if name in ("move", "abort")]


def _refused(client: TestClient, url: str, headers: dict[str, str]) -> int:
    """Try to connect and give the close code of the refusal.

    Returns
    -------
    code : `int`
        The WebSocket close code.
    """
    with pytest.raises(WebSocketDisconnect) as refusal:
        with client.websocket_connect(url, headers=headers) as connection:
            connection.receive_text()
    return refusal.value.code


@pytest.mark.parametrize("path", ["/ws/events", "/ws/rpc"])
def test_only_the_key_from_the_local_network_opens_a_socket(path: str, key: str) -> None:
    """A wrong key, no key, the session token and a stranger fail."""
    client = _client()
    token = session_auth.SESSION_TOKEN
    assert _refused(client, path, _bearer("2222-2222-2222")) == 4403
    assert _refused(client, path, {}) == 4403
    assert _refused(client, path, _bearer(token)) == 4403
    assert _refused(client, f"{path}?token={token}", {}) == 4403
    assert _refused(client, f"{path}?token={key}", {}) == 4403
    forwarded = {"X-Forwarded-For": "127.0.0.1", "Host": "localhost", "Origin": "http://localhost:5173"}
    assert _refused(client, f"{path}?token={token}", forwarded) == 4403
    assert _refused(_client("8.8.8.8"), path, _bearer(key)) == 4403
    phone_access.remove_key()
    assert _refused(client, path, _bearer(key)) == 4403


def test_another_computer_reaches_nothing_else(key: str) -> None:
    """Routes, static files and other sockets are refused, key or not."""
    client = _client()
    spoofed = {"X-Forwarded-For": "127.0.0.1", "Host": "localhost", **_bearer(session_auth.SESSION_TOKEN)}
    paths = ("/", "/api/ready", "/api/rpc", "/api/session-token", "/api/pairing-info", "/static/x", "/ws/rpc")
    for path in paths:
        for headers in (_bearer(key), spoofed):
            assert client.get(path, headers=headers).status_code == 403
            assert client.post(path, headers=headers, json={}).status_code == 403
    assert _refused(client, "/ws/monitor", _bearer(key)) == 4403


def test_the_desktop_is_unchanged_and_lan_mode_stays_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Local callers pass; ``--lan`` lets another computer use the token."""
    url = f"/ws/rpc?token={session_auth.SESSION_TOKEN}"
    local = TestClient(main_backend.app, client=("127.0.0.1", 50000))
    with local.websocket_connect(url) as connection:
        assert "error" not in _ask(connection, 1, "handoff:get_state")
    assert local.get("/").status_code == 200
    monkeypatch.setenv("ASTROMETRICS_BIND_HOST", "0.0.0.0")  # ruff: ignore[hardcoded-bind-all-interfaces]
    with _client().websocket_connect(url, headers={"Host": "192.168.1.9:5000"}) as connection:
        assert "error" not in _ask(connection, 1, "handoff:get_state")


@pytest.mark.parametrize("path", ["/ws/events", "/ws/rpc"])
def test_a_long_message_closes_the_socket(path: str, key: str) -> None:
    """A phone may send 4096 bytes at most."""
    with _client() as client, client.websocket_connect(path, headers=_bearer(key)) as connection:
        if path == "/ws/events":
            connection.receive_text()
        connection.send_text("x" * 4097)
        with pytest.raises(WebSocketDisconnect) as closed:
            connection.receive_text()
    assert closed.value.code == 1009


def test_so_many_phones_connect_at_once(key: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """One more than the limit is closed with 4429."""
    monkeypatch.setattr(phone_socket, "MAXIMUM_CONNECTIONS", 1)
    with _client() as client, client.websocket_connect("/ws/rpc", headers=_bearer(key)):
        with client.websocket_connect("/ws/rpc", headers=_bearer(key)) as second:
            assert second.receive()["code"] == 4429


@pytest.mark.parametrize("path", ["/ws/events", "/ws/rpc"])
@pytest.mark.parametrize("change", [phone_access.remove_key, phone_access.create_key])
def test_a_removed_or_replaced_key_closes_the_socket(path: str, change: object, key: str) -> None:
    """The open connection ends with code 4401."""
    with _client() as client, client.websocket_connect(path, headers=_bearer(key)) as connection:
        if path == "/ws/events":
            connection.receive_text()
        change()
        with pytest.raises(WebSocketDisconnect) as closed:
            connection.receive_text()
    assert closed.value.code == 4401


def test_a_phone_on_this_computer_gets_the_phone_limits(key: str) -> None:
    """The key, not the address, makes a caller a phone."""
    with _client("127.0.0.1") as client, client.websocket_connect("/ws/rpc", headers=_bearer(key)) as socket:
        assert _ask(socket, 1, "system:get_config")["error"]["code"] == "permission_denied"


def test_a_phone_gets_some_events_only(desktop: SimpleNamespace, key: str) -> None:
    """The state comes first; log lines and window requests never come."""
    with _client() as client, client.websocket_connect("/ws/events", headers=_bearer(key)) as connection:
        first = json.loads(connection.receive_text())
        assert first["action"] == "system_state_update"
        assert "unaskedStop" in first["payload"]["telescope"]
        connection.send_text("ping")
        for action in ("log", "capture-window", "navigate-mode", "library:changed"):
            client.portal.call(desktop.socket_manager.dispatch_ui_event, action, {"domain": "jobs"})
        assert json.loads(connection.receive_text())["action"] == "library:changed"
        client.portal.call(desktop.socket_manager.dispatch_ui_event, "handoff", {})
        assert json.loads(connection.receive_text())["action"] == "handoff"


def test_a_stalled_phone_does_not_hold_up_the_app(desktop: SimpleNamespace) -> None:
    """A broadcast returns at once and keeps only the newest state."""
    outbox = phone_socket._Outbox()
    desktop.socket_manager.add_listener(outbox.offer)

    async def send() -> None:
        """Send many states that nobody takes."""
        for number in range(100):
            await desktop.socket_manager.dispatch_ui_event("system_state_update", {"number": number})

    asyncio.run(send())
    assert [json.loads(text)["payload"] for text in outbox.pending.values()] == [{"number": 99}]


def test_listed_methods_answer_as_the_desktop_does(rpc: object) -> None:
    """The reply has the desktop socket's shape; ``ping`` is ignored."""
    rpc.send_text("ping")
    reply = _ask(rpc, 1, "telescope:status")
    assert reply["result"] == {"trackingStatus": "Tracking", "unaskedStop": None}


@pytest.mark.parametrize("method", ["system:get_config", "library:call", "phone:create_key", "no:such"])
def test_a_method_outside_the_list_is_refused(desktop: SimpleNamespace, rpc: object, method: str) -> None:
    """It gets a normal error and does nothing."""
    error = _ask(rpc, 1, method)["error"]
    assert (error["code"], error["message"]) == ("permission_denied", "This is not available on a phone.")


def test_a_move_and_its_release(desktop: SimpleNamespace, rpc: object) -> None:
    """The desktop's call with the desktop's parameters, noted."""
    assert _ask(rpc, 1, "telescope:manual_move", LEFT)["result"] is True
    assert _ask(rpc, 2, "telescope:manual_move", RELEASE)["result"] is True
    assert desktop.calls == [("move", LEFT), ("move", RELEASE)]
    assert desktop.telescope.note_request.call_count == 2


def test_an_arrow_no_longer_held_is_stopped(
    desktop: SimpleNamespace, rpc: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the lease runs out the backend sends the stop."""
    monkeypatch.setattr(phone_motion, "LEASE_SECONDS", 0.2)
    _ask(rpc, 1, "telescope:manual_move", LEFT)
    _wait_for(lambda: _moves(desktop) == [True, False])
    time.sleep(0.3)
    assert _moves(desktop) == [True, False]


def test_a_stop_that_fails_is_followed_by_an_abort(
    desktop: SimpleNamespace, rpc: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The abort is the last resort."""
    monkeypatch.setattr(phone_motion, "LEASE_SECONDS", 0.2)
    _ask(rpc, 1, "telescope:manual_move", LEFT)
    desktop.telescope.manual_move.side_effect = PermissionDeniedError("No.")
    _wait_for(lambda: _moves(desktop) == [True, "abort"])


def test_closing_the_socket_stops_the_move(desktop: SimpleNamespace, key: str) -> None:
    """A phone that leaves holds nothing."""
    with _client() as client:
        with client.websocket_connect("/ws/rpc", headers=_bearer(key)) as connection:
            _ask(connection, 1, "telescope:manual_move", LEFT)
        _wait_for(lambda: _moves(desktop) == [True, False])


def test_removing_the_key_stops_the_move(desktop: SimpleNamespace, key: str) -> None:
    """So does taking the phone's key away."""
    with _client() as client, client.websocket_connect("/ws/rpc", headers=_bearer(key)) as connection:
        _ask(connection, 1, "telescope:manual_move", LEFT)
        phone_access.remove_key()
        _wait_for(lambda: _moves(desktop) == [True, False])


def _slow_move(desktop: SimpleNamespace) -> threading.Event:
    """Make a move's start wait until the test releases it.

    Returns
    -------
    release : `threading.Event`
        Set it to let the start finish.
    """
    release = threading.Event()
    record = desktop.record("move")

    def move(**kwargs: object) -> bool:
        """Wait on a start, then note the call.

        Returns
        -------
        accepted : `bool`
            Always `True`.
        """
        if kwargs["start"]:
            release.wait(5)
        return record(**kwargs)

    desktop.telescope.manual_move.side_effect = move
    return release


def test_a_start_that_lands_after_its_stop_is_stopped_again(desktop: SimpleNamespace, rpc: object) -> None:
    """The stop does not wait, and the late start does not win."""
    release = _slow_move(desktop)
    _send(rpc, 1, "telescope:manual_move", LEFT)
    # A repeat while it runs only renews the lease.
    assert _ask(rpc, 2, "telescope:manual_move", LEFT)["result"] is True
    assert _ask(rpc, 3, "telescope:manual_move", RELEASE)["result"] is True
    assert _moves(desktop) == [False]
    release.set()
    assert json.loads(rpc.receive_text())["id"] == 1
    assert _moves(desktop) == [False, True, False]


def test_an_abort_does_not_wait_and_drops_what_is_queued(desktop: SimpleNamespace, rpc: object) -> None:
    """A queued park never runs after the abort."""
    release = _slow_move(desktop)
    _send(rpc, 1, "telescope:manual_move", LEFT)
    _send(rpc, 2, "telescope:park")
    assert _ask(rpc, 3, "telescope:abort_motion")["result"] is True
    assert desktop.calls == [("abort", {})]
    release.set()
    replies = {reply["id"]: reply for reply in (json.loads(rpc.receive_text()) for _ in range(2))}
    assert replies[2]["error"]["code"] == "conflict"
    assert replies[2]["error"]["details"] == {"superseded": True}
    assert _moves(desktop) == ["abort", True, "abort"]
    desktop.telescope.park_telescope.assert_not_called()


def test_an_alignment_stopped_while_starting_is_stopped_again(desktop: SimpleNamespace, rpc: object) -> None:
    """The stop is answered at once."""
    release = threading.Event()
    record = desktop.record("align")

    def start(**kwargs: object) -> bool:
        """Wait, then note the call.

        Returns
        -------
        accepted : `bool`
            Always `True`.
        """
        release.wait(5)
        return record(**kwargs)

    desktop.alignment.start_alignment.side_effect = start
    _send(rpc, 1, "telescope:alignment_start", {"target_ra": "1h 0m 0s", "target_dec": "+1d 0m 0s"})
    assert _ask(rpc, 2, "telescope:alignment_stop")["result"] is True
    release.set()
    rpc.receive_text()
    assert [name for name, _ in desktop.calls] == ["align_stop", "align", "align_stop"]


def test_a_press_after_an_abort_keeps_its_lease(
    desktop: SimpleNamespace, rpc: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow abort does not let go of an arrow pressed after it."""
    monkeypatch.setattr(phone_motion, "LEASE_SECONDS", 0.3)
    release = threading.Event()
    record = desktop.record("abort")

    def abort() -> bool:
        """Wait, then note the call.

        Returns
        -------
        accepted : `bool`
            Always `True`.
        """
        release.wait(5)
        return record()

    desktop.telescope.abort_motion.side_effect = abort
    _send(rpc, 1, "telescope:abort_motion")
    assert _ask(rpc, 2, "telescope:manual_move", LEFT)["result"] is True
    release.set()
    rpc.receive_text()
    _wait_for(lambda: _moves(desktop) == [True, "abort", False])
