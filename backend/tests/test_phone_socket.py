"""Purpose: Tests for what another computer and a phone can reach.

Description: Another computer on the local network gets only
``/ws/events`` and ``/ws/rpc``, and only with the phone key. A phone gets the
desktop's messages and methods, except a few of each. Its motion calls keep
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
from backend.public_interface import PHONE_CLOSED_METHODS, RPC_METHODS
from backend.routers import phone_socket
from backend.routers.rpc_router import RpcOutcome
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
    telescope.get_recent_status.return_value = {"tracking_status": "Tracking", "unasked_stop": None}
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


@pytest.mark.parametrize(("path", "limit"), [("/ws/events", 4096), ("/ws/rpc", 65536)])
def test_a_long_message_closes_the_socket(path: str, limit: int, key: str) -> None:
    """A phone may send a longer request than a ping."""
    with _client() as client, client.websocket_connect(path, headers=_bearer(key)) as connection:
        if path == "/ws/events":
            connection.receive_text()
        connection.send_text("x" * (limit + 1))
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
        assert _ask(socket, 1, "library:call")["error"]["code"] == "permission_denied"


def test_a_phone_gets_all_events_but_the_desktops(desktop: SimpleNamespace, key: str) -> None:
    """The state comes first; log lines and window requests never come."""
    with _client() as client, client.websocket_connect("/ws/events", headers=_bearer(key)) as connection:
        first = json.loads(connection.receive_text())
        assert first["action"] == "system_state_update"
        assert "unasked_stop" in first["payload"]["telescope"]
        connection.send_text("ping")
        for action in ("log", "capture-window", "navigate-mode", "library:changed"):
            client.portal.call(desktop.socket_manager.dispatch_ui_event, action, {"domain": "jobs"})
        assert json.loads(connection.receive_text())["action"] == "library:changed"
        for action in ("handoff", "plan:changed"):
            client.portal.call(desktop.socket_manager.dispatch_ui_event, action, {})
            assert json.loads(connection.receive_text())["action"] == action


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


def test_events_about_different_things_are_all_kept(desktop: SimpleNamespace) -> None:
    """Only a state, or news of one library domain, replaces an older one."""
    outbox = phone_socket._Outbox()
    desktop.socket_manager.add_listener(outbox.offer)

    async def send() -> None:
        """Send events that nobody takes."""
        for action, payload in (
            ("quality:measured", {"target_id": "M 27"}),
            ("quality:measured", {"target_id": "M 57"}),
            ("handoff", {"number": 1}),
            ("handoff", {"number": 2}),
            ("library:changed", {"domain": "stars", "reason": "a"}),
            ("library:changed", {"domain": "targets", "reason": "b"}),
            ("library:changed", {"domain": "stars", "reason": "c"}),
        ):
            await desktop.socket_manager.dispatch_ui_event(action, payload)

    asyncio.run(send())
    assert [json.loads(text)["payload"] for text in outbox.pending.values()] == [
        {"target_id": "M 27"},
        {"target_id": "M 57"},
        {"number": 2},
        {"domain": "stars", "reason": "c"},
        {"domain": "targets", "reason": "b"},
    ]


def test_a_method_answers_as_the_desktop_does(rpc: object) -> None:
    """The reply has the desktop socket's shape; ``ping`` is ignored."""
    rpc.send_text("ping")
    reply = _ask(rpc, 1, "telescope:status")
    assert reply["result"] == {"tracking_status": "Tracking", "unasked_stop": None}


@pytest.mark.parametrize("method", sorted(PHONE_CLOSED_METHODS))
def test_a_closed_method_is_refused(desktop: SimpleNamespace, rpc: object, method: str) -> None:
    """It gets a normal error and does nothing."""
    error = _ask(rpc, 1, method)["error"]
    assert (error["code"], error["message"]) == ("permission_denied", "This is not available on a phone.")


def test_an_ordinary_read_is_answered(rpc: object) -> None:
    """A phone can read what the desktop reads, such as the settings."""
    assert "result" in _ask(rpc, 1, "system:get_config")


def test_an_unknown_method_answers_as_the_desktop_does(rpc: object) -> None:
    """It is not found, rather than refused."""
    assert _ask(rpc, 1, "no:such")["error"]["code"] == "not_found"


def test_every_other_method_reaches_dispatch(key: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the closed methods are stopped before they run."""
    reached: set[str] = set()

    async def dispatch(method: str, params: dict, encode: Callable | None = None) -> RpcOutcome:
        """Note the method and run nothing.

        Returns
        -------
        outcome : `RpcOutcome`
            A plain success.
        """
        await asyncio.sleep(0)
        reached.add(method)
        return RpcOutcome(result=True)

    monkeypatch.setattr(phone_socket, "dispatch_rpc", dispatch)

    async def call_all() -> None:
        """Ask for every method the desktop has."""
        run = phone_socket._phone_dispatch(key, phone_motion.PhoneMotion(dispatch))
        for method in RPC_METHODS:
            await run(method, {})

    asyncio.run(call_all())
    assert reached == set(RPC_METHODS) - PHONE_CLOSED_METHODS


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


def _stop_from_the_desktop() -> None:
    """Send Stop the way the desktop's UI does."""
    with TestClient(_app, client=("127.0.0.1", 50001), base_url="http://127.0.0.1:5000") as client:
        reply = client.post(
            "/api/rpc",
            json={"jsonrpc": "2.0", "id": 1, "method": "telescope:abort_motion", "params": {}},
            headers=_bearer(session_auth.SESSION_TOKEN),
        )
    assert reply.json()["result"]["data"] is True


def test_a_stop_from_the_desktop_ends_a_held_arrow(desktop: SimpleNamespace, rpc: object) -> None:
    """The arrow moves the mount again only after a release and a new press."""
    assert _ask(rpc, 1, "telescope:manual_move", LEFT)["result"] is True
    _stop_from_the_desktop()
    for call_id in (2, 3):
        refused = _ask(rpc, call_id, "telescope:manual_move", LEFT)["error"]
        assert refused["details"] == {"superseded": True}
    assert _moves(desktop) == [True, "abort"]
    _ask(rpc, 4, "telescope:manual_move", RELEASE)
    assert _ask(rpc, 5, "telescope:manual_move", LEFT)["result"] is True
    assert _moves(desktop) == [True, "abort", False, True]


def test_a_stopped_arrow_stays_stopped_when_its_lease_ends(
    desktop: SimpleNamespace, rpc: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeat that comes late is no new press."""
    monkeypatch.setattr(phone_motion, "LEASE_SECONDS", 0.2)
    _ask(rpc, 1, "telescope:manual_move", LEFT)
    _stop_from_the_desktop()
    _wait_for(lambda: _moves(desktop) == [True, "abort", False])
    assert "error" in _ask(rpc, 2, "telescope:manual_move", LEFT)


def test_a_stop_from_another_phone_ends_a_held_arrow(desktop: SimpleNamespace, rpc: object, key: str) -> None:
    """The phone that sent the stop can press an arrow at once."""
    _ask(rpc, 1, "telescope:manual_move", LEFT)
    with _client() as client, client.websocket_connect("/ws/rpc", headers=_bearer(key)) as other:
        _ask(other, 1, "telescope:abort_motion")
        assert "error" in _ask(rpc, 2, "telescope:manual_move", LEFT)
        assert _ask(other, 2, "telescope:manual_move", LEFT)["result"] is True
        _ask(other, 3, "telescope:manual_move", RELEASE)
    assert _moves(desktop) == [True, "abort", True, False]


def test_a_stop_from_a_script_ends_a_held_arrow(rpc: object) -> None:
    """Only its call that stops the mount does so."""
    call = {"library": "wayfinder", "args": [], "kwargs": {}}
    _ask(rpc, 1, "telescope:manual_move", LEFT)
    phone_motion.note_request("library:call", call | {"path": "observatory.get_status"})
    assert _ask(rpc, 2, "telescope:manual_move", LEFT)["result"] is True
    phone_motion.note_request("library:call", call | {"path": "observatory.mount.stop"})
    assert "error" in _ask(rpc, 3, "telescope:manual_move", LEFT)


def test_a_press_after_the_desktops_stop_is_carried_out(desktop: SimpleNamespace, rpc: object) -> None:
    """A phone that held nothing is not refused."""
    _stop_from_the_desktop()
    assert _ask(rpc, 1, "telescope:manual_move", LEFT)["result"] is True
    assert _moves(desktop) == ["abort", True]


def test_a_move_that_lands_after_the_desktops_stop_is_stopped_again(
    desktop: SimpleNamespace, rpc: object
) -> None:
    """The late start does not win, and a park that waits is dropped."""
    release = _slow_move(desktop)
    _send(rpc, 1, "telescope:manual_move", LEFT)
    _send(rpc, 2, "telescope:park")
    _wait_for(lambda: desktop.telescope.manual_move.called)
    _stop_from_the_desktop()
    release.set()
    assert set(_replies(rpc, 2)) == {1, 2}
    assert _moves(desktop) == ["abort", True, "abort"]
    desktop.telescope.park_telescope.assert_not_called()


def _slow_call(desktop: SimpleNamespace, method: str, name: str) -> threading.Event:
    """Make a telescope call wait until the test releases it.

    Returns
    -------
    release : `threading.Event`
        Set it to let the call finish.
    """
    release = threading.Event()
    record = desktop.record(name)

    def call(*args: object, **kwargs: object) -> bool:
        """Wait, then note the call.

        Returns
        -------
        accepted : `bool`
            Always `True`.
        """
        release.wait(5)
        return record()

    getattr(desktop.telescope, method).side_effect = call
    return release


def _night(desktop: SimpleNamespace, initialized: Container, monkeypatch: pytest.MonkeyPatch) -> tuple:
    """Put a stand-in behind the run of the night, with a slow start.

    Returns
    -------
    release, begun : `tuple` [`threading.Event`, `threading.Event`]
        Set ``release`` to let the start finish; ``begun`` is set once it runs.
    """
    release = threading.Event()
    begun = threading.Event()
    executor = MagicMock()

    def begin() -> None:
        """Wait, then note the start."""
        begun.set()
        release.wait(5)
        desktop.calls.append(("begin", {}))

    executor.begin_imaging.side_effect = begin
    executor.pause_imaging.side_effect = lambda: desktop.calls.append(("pause", {}))
    executor.stop_imaging.side_effect = lambda park=False: desktop.calls.append(("stop", {"park": park}))
    monkeypatch.setattr(initialized, "target_imaging_executor", executor)
    return release, begun


def _replies(connection: object, count: int) -> dict:
    """Read some replies.

    Returns
    -------
    replies : `dict`
        The replies by their id.
    """
    return {reply["id"]: reply for reply in (json.loads(connection.receive_text()) for _ in range(count))}


def test_a_slew_aborted_while_running_is_aborted_again(desktop: SimpleNamespace, rpc: object) -> None:
    """A slew that lands after the abort does not win."""
    release = _slow_call(desktop, "slew_target", "slew")
    _send(rpc, 1, "telescope:slew_target", {"target_id": "M 27"})
    _wait_for(lambda: desktop.telescope.slew_target.called)
    assert _ask(rpc, 2, "telescope:abort_motion")["result"] is True
    release.set()
    rpc.receive_text()
    assert [name for name, _ in desktop.calls] == ["abort", "slew", "abort"]


@pytest.mark.parametrize("stop", ["telescope:abort_motion", "sequencer:stop"])
def test_a_waiting_slew_is_dropped_by_a_stop(
    desktop: SimpleNamespace,
    rpc: object,
    initialized_container: Container,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
) -> None:
    """An abort and a stop of the night both drop what waits."""
    _night(desktop, initialized_container, monkeypatch)
    release = _slow_move(desktop)
    _send(rpc, 1, "telescope:manual_move", LEFT)
    _send(rpc, 2, "telescope:slew_target", {"target_id": "M 27"})
    assert "error" not in _ask(rpc, 3, stop)
    release.set()
    assert _replies(rpc, 2)[2]["error"]["details"] == {"superseded": True}
    desktop.telescope.slew_target.assert_not_called()
    # A stop of the night lets the arrow that is held go on.
    moves = _moves(desktop)
    assert moves == (["abort", True, "abort"] if stop == "telescope:abort_motion" else [True])


@pytest.mark.parametrize("abort", [False, True])
def test_a_night_stopped_while_starting_is_stopped_again(
    desktop: SimpleNamespace,
    rpc: object,
    initialized_container: Container,
    monkeypatch: pytest.MonkeyPatch,
    abort: bool,
) -> None:
    """The same stop is sent again, after the abort if there was one."""
    release, begun = _night(desktop, initialized_container, monkeypatch)
    _send(rpc, 1, "sequencer:begin")
    assert begun.wait(3)
    assert "error" not in _ask(rpc, 2, "sequencer:stop", {"park": True})
    if abort:
        _ask(rpc, 3, "telescope:abort_motion")
    release.set()
    rpc.receive_text()
    parked = ("stop", {"park": True})
    aborted = ("abort", {})
    before = [parked, aborted] if abort else [parked]
    after = [aborted, parked] if abort else [parked]
    assert desktop.calls == [*before, ("begin", {}), *after]


def test_a_pause_waits_for_the_start(
    desktop: SimpleNamespace,
    rpc: object,
    initialized_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pause sent right after a start is not lost."""
    release, begun = _night(desktop, initialized_container, monkeypatch)
    _send(rpc, 1, "sequencer:begin")
    _send(rpc, 2, "sequencer:pause")
    assert begun.wait(3)
    assert desktop.calls == []
    release.set()
    _replies(rpc, 2)
    assert [name for name, _ in desktop.calls] == ["begin", "pause"]
