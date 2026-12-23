"""Tests for WebSocket handshake authorization.

The threat these cover: CORS does not apply to WebSocket handshakes, so
before the origin/token gate existed, any page the user visited while
the backend was running could open a WebSocket and read telemetry or run
backend methods.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.container import Container
from backend.services.infrastructure import session_auth

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "app://.",
]


def test_disallowed_origin_is_rejected() -> None:
    """A hostile site's origin must not pass the allowlist check."""
    assert not session_auth.is_origin_allowed("https://evil.example.com", ALLOWED_ORIGINS)


def test_allowed_origin_is_accepted() -> None:
    """The UI's own dev-server origin must pass."""
    assert session_auth.is_origin_allowed("http://localhost:5173", ALLOWED_ORIGINS)


@pytest.mark.parametrize("origin", [None, "null"])
def test_opaque_and_absent_origins_defer_to_token(origin: str | None) -> None:
    """`file://` renderers and non-browser clients rely on the token.

    Neither can be resolved against the allowlist, so the origin check
    passes them through and the token check is what actually gates
    them.
    """
    assert session_auth.is_origin_allowed(origin, ALLOWED_ORIGINS)


def test_valid_token_is_accepted() -> None:
    """The process's own token must validate."""
    assert session_auth.is_token_valid(session_auth.SESSION_TOKEN)


@pytest.mark.parametrize("token", [None, "", "wrong-token"])
def test_missing_or_wrong_token_is_rejected(token: str | None) -> None:
    """Absent, empty, and incorrect tokens must all fail."""
    assert not session_auth.is_token_valid(token)


def test_token_is_not_guessable() -> None:
    """The generated token must have real entropy behind it."""
    assert len(session_auth.SESSION_TOKEN) >= 32


def test_environment_token_is_honored(monkeypatch: pytest.MonkeyPatch) -> None:
    """A launcher-supplied token must win over a generated one."""
    monkeypatch.setenv("ASTROMETRICS_SESSION_TOKEN", "launcher-supplied-token")
    assert session_auth._resolve_session_token() == "launcher-supplied-token"


def test_token_is_generated_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no launcher token, a random one is minted per process."""
    monkeypatch.delenv("ASTROMETRICS_SESSION_TOKEN", raising=False)
    first = session_auth._resolve_session_token()
    second = session_auth._resolve_session_token()
    assert first != second
    assert len(first) >= 32


# ---------------------------------------------------------------------------
# End-to-end handshake tests: the helpers above are only meaningful if the
# endpoints actually consult them before accepting a connection.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["/ws/events", "/ws/rpc"])
def test_handshake_from_hostile_origin_is_closed(client: TestClient, endpoint: str) -> None:
    """The original vulnerability: a foreign page must not connect.

    Sends a valid token so the *origin* check is what is under test.
    """
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"{endpoint}?token={session_auth.SESSION_TOKEN}",
            headers={"origin": "https://evil.example.com"},
        ) as connection:
            connection.receive_text()


@pytest.mark.parametrize("endpoint", ["/ws/events", "/ws/rpc"])
def test_handshake_without_token_is_closed(client: TestClient, endpoint: str) -> None:
    """An allowed origin still needs the session token."""
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            endpoint,
            headers={"origin": "http://localhost:5173"},
        ) as connection:
            connection.receive_text()


def test_session_token_endpoint_serves_the_token(client: TestClient) -> None:
    """The UI on this computer needs a way to fetch the token."""
    response = client.get("/api/session-token")
    assert response.status_code == 200
    assert response.json()["token"] == session_auth.SESSION_TOKEN


def test_pairing_info_endpoint_returns_metadata(client: TestClient) -> None:
    """The companion pairing route must supply complete connection metadata.

    Verifies that host, LAN IP and endpoint URLs are resolved, and that no
    secret is among them.
    """
    response = client.get("/api/pairing-info")
    assert response.status_code == 200
    data = response.json()
    assert data["app"] == "Astrometrics"
    assert data["version"] == "0.2.0"
    assert "lan_ip" in data
    assert session_auth.SESSION_TOKEN not in response.text
    assert "session_token" not in data
    assert "rpc" in data["endpoints"]
    # The phone's port is closed in this test, so it is not offered.
    assert "ws_monitor" not in data["endpoints"]
    assert "ws_terminal" not in data["endpoints"]


@pytest.mark.parametrize("peer", ["127.0.0.1", "127.8.0.1", "::1", "::ffff:127.0.0.1"])
def test_a_loopback_peer_gets_the_token(peer: str) -> None:
    """Every spelling of this computer's own address is served."""
    from backend.main_backend import app

    assert TestClient(app, client=(peer, 50000)).get("/api/session-token").status_code == 200


@pytest.mark.parametrize("peer", ["192.168.1.20", "10.0.0.5", "::ffff:192.168.1.20", "fe80::1", "testclient"])
@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Forwarded-For": "127.0.0.1"}, {"Host": "localhost"}, {"Origin": "http://localhost:5173"}],
)
def test_another_computer_is_refused_the_token(peer: str, headers: dict[str, str]) -> None:
    """Only the connection's address counts, whatever the headers claim."""
    from backend.main_backend import app

    response = TestClient(app, client=(peer, 50000)).get("/api/session-token", headers=headers)
    assert response.status_code == 403
    assert session_auth.SESSION_TOKEN not in response.text


def test_a_page_from_another_computer_is_refused_the_token(client: TestClient) -> None:
    """A LAN web page opened in this computer's browser gets no token."""
    response = client.get("/api/session-token", headers={"Origin": "http://192.168.77.66"})
    assert response.status_code == 403


@pytest.mark.parametrize("origin", ["app://.", "http://localhost:4321", "http://127.0.0.1:5173"])
def test_the_apps_own_pages_get_the_token(client: TestClient, origin: str) -> None:
    """Electron and pages served by this computer keep working."""
    assert client.get("/api/session-token", headers={"Origin": origin}).status_code == 200


def test_the_lan_window_on_this_computer_gets_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--lan`` loads the window from this computer's own network address."""
    monkeypatch.setattr(session_auth, "detect_lan_ip", lambda: "192.168.1.9")
    assert session_auth.may_read_token("127.0.0.1", "http://192.168.1.9:5173")
    assert not session_auth.may_read_token("192.168.1.9", "http://192.168.1.9:5173")


def test_the_server_ignores_forwarding_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uvicorn must not replace the peer's address with a header's value."""
    from backend import main_backend

    started: dict = {}
    monkeypatch.setattr(main_backend.uvicorn, "run", lambda app, **options: started.update(options))
    monkeypatch.setattr(main_backend, "register_thread_dump_signal", lambda: False)
    monkeypatch.setattr(main_backend.startup, "bind_helper_programs_to_backend_lifetime", lambda: False)
    main_backend.main()
    assert started["proxy_headers"] is False


def test_pairing_info_points_at_the_phone_port_while_it_is_open(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, initialized_container: Container
) -> None:
    """The phone entry names the phone's own port."""
    server = SimpleNamespace(is_open=True, port=5099)
    monkeypatch.setattr(initialized_container, "phone_server", server)
    endpoints = client.get("/api/pairing-info").json()["endpoints"]
    assert endpoints["ws_monitor"].endswith(":5099/ws/monitor")
