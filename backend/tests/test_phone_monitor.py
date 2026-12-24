"""Purpose: Tests for ``/ws/monitor``, the view-only status socket of a phone.

Description: Only the phone key opens the socket, and the key opens nothing
else. The message holds the telescope status and running jobs and no paths.
It is sent once, then on a change only, and the socket closes when the key is
replaced or removed. The telescope is never asked for anything.
"""

import asyncio
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.container import Container
from backend.launch_contract import REAL_CONFIG_HOME_VARIABLE
from backend.routers import monitor_socket
from backend.services.infrastructure import phone_access, phone_monitor, session_auth
from backend.services.infrastructure.phone_monitor import MonitorFeed

CONNECTED = {
    "connectionStatus": "Connected",
    "trackingStatus": "Tracking",
    "targetName": "M 31",
    "altitude": "45° 30′ 0.0″",
    "azimuth": "120° 0′ 36.0″",
    "filter": "L",
    "cameraStatus": "Exposing",
    "cameraTemperature": "-10.0°C",
    "ra": "16h 41m 14.20s",
    "dec": "+36° 28′ 45.6″",
    "temperature": "0.0°C",
    "humidity": "45.0%",
}

STOP = {"kind": "tracking_ended", "atUnixMs": 1_800_000_000_000}


def _job(**changes: object) -> SimpleNamespace:
    """Build a job record.

    Returns
    -------
    job : `types.SimpleNamespace`
        The fields the monitor reads.
    """
    fields = {
        "id": "job-1",
        "job_type": "stacking",
        "target_id": "M 31",
        "status": "running",
        "progress_current": 3,
        "progress_total": 10,
        "message": "Stacking frame 3/10",
    }
    return SimpleNamespace(**{**fields, **changes})


@pytest.fixture(autouse=True)
def key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Make a key in the test's own folder and shorten the waits.

    Returns
    -------
    key : `str`
        The phone key, without dashes.
    """
    monkeypatch.setenv(REAL_CONFIG_HOME_VARIABLE, str(tmp_path))
    monkeypatch.setattr(monitor_socket, "WRONG_KEY_DELAY_SECONDS", 0.05)
    monkeypatch.setattr(monitor_socket, "CHECK_SECONDS", 0.02)
    monkeypatch.setattr(phone_monitor, "JOBS_CACHE_SECONDS", 0.0)
    return phone_access.create_key()


class Backend:
    """What the pretend backend holds."""

    def __init__(self) -> None:
        """Start with a connected telescope and one job."""
        self.telescope: dict | None = dict(CONNECTED)
        self.jobs = [_job()]
        self.job_reads = 0

    def read_jobs(self) -> list:
        """Count the read and give the jobs.

        Returns
        -------
        jobs : `list`
            The jobs held now.
        """
        self.job_reads += 1
        return list(self.jobs)


@pytest.fixture
def backend(initialized_container: Container, monkeypatch: pytest.MonkeyPatch) -> Iterator[Backend]:
    """Give the socket a feed over pretend data.

    Yields
    ------
    backend : `Backend`
        The data the feed reads.
    """
    held = Backend()
    feed = MonitorFeed(read_jobs=held.read_jobs, read_telescope=lambda: held.telescope)
    monkeypatch.setattr(initialized_container, "phone_monitor_feed", feed)
    yield held


@pytest.fixture
def phone() -> TestClient:
    """Give a client like a phone on the network: no token, no Origin.

    Returns
    -------
    client : `~fastapi.testclient.TestClient`
        A client with a network address.
    """
    return TestClient(monitor_socket.phone_app, client=("192.168.1.20", 50000))


@pytest.fixture
def backend_from_outside() -> TestClient:
    """Give a client of the main backend with a network address.

    Returns
    -------
    client : `~fastapi.testclient.TestClient`
        A client with no token.
    """
    from backend.main_backend import app

    return TestClient(app, client=("192.168.1.20", 50000))


def _bearer(secret: str) -> dict[str, str]:
    """Build the header a phone sends.

    Returns
    -------
    headers : `dict`
        The ``Authorization`` header.
    """
    return {"Authorization": f"Bearer {secret}"}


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


def test_the_first_message_has_the_protocol_fields(backend: Backend, phone: TestClient, key: str) -> None:
    """One object, with exactly the declared fields."""
    with phone.websocket_connect(
        "/ws/monitor", headers=_bearer(phone_access.format_key(key).lower())
    ) as connection:
        message = connection.receive_json()
    assert message == {
        "version": 1,
        "telescope": {
            "isConnected": True,
            "tracking": "Tracking",
            "targetName": "M 31",
            "altitudeDegrees": 45.5,
            "azimuthDegrees": 120.01,
            "filterName": "L",
            "cameraStatus": "Exposing",
            "cameraTemperatureCelsius": -10.0,
            "rightAscension": "16h 41m 14s",
            "declination": "+36° 28′ 46″",
            "guidingRmsArcsec": None,
            "outsideTemperatureCelsius": 0.0,
            "humidityPercent": 45.0,
            "stop": None,
            "indiServer": None,
        },
        "jobs": [
            {
                "id": "job-1",
                "type": "Stacking",
                "targetName": "M 31",
                "status": "running",
                "progressCurrent": 3,
                "progressTotal": 10,
                "message": "Stacking frame 3/10",
            }
        ],
    }


@pytest.mark.parametrize(
    ("field", "text", "shown"),
    [
        ("ra", "0h 59m 59.60s", "1h 00m 00s"),
        ("ra", "23h 59m 59.70s", "0h 00m 00s"),
        ("ra", "Unknown", None),
        ("ra", "00 00 00", None),
        ("dec", "-0° 00′ 09.4″", "-0° 00′ 09″"),
        ("dec", "+89° 59′ 59.5″", "+90° 00′ 00″"),
        ("dec", "+00 00 00", None),
    ],
)
def test_coordinates_have_whole_seconds(field: str, text: str, shown: str | None) -> None:
    """Right ascension and declination are rounded, carrying over."""
    summary = phone_monitor.telescope_summary({**CONNECTED, field: text})
    assert summary["rightAscension" if field == "ra" else "declination"] == shown


@pytest.mark.parametrize(
    ("temperature", "humidity", "shown"),
    [
        ("-", "-", (None, None)),
        ("0.0", "0.0", (None, None)),
        ("0.0°C", "0.0%", (0.0, 0.0)),
        ("-3.5°C", "100.0%", (-3.5, 100.0)),
    ],
)
def test_missing_weather_is_null_and_zero_is_not(temperature: str, humidity: str, shown: tuple) -> None:
    """A reading has its unit; a placeholder does not."""
    summary = phone_monitor.telescope_summary({**CONNECTED, "temperature": temperature, "humidity": humidity})
    assert (summary["outsideTemperatureCelsius"], summary["humidityPercent"]) == shown


def test_guiding_error_follows_the_status_header() -> None:
    """The rule of ``ui/statusHeader/hooks/useGuidingRms.ts``."""
    old = {"rmsRa": 9.0, "rmsDec": 9.0, "time": 900.0}
    newest = {"rmsRa": 0.3, "rmsDec": 0.4, "time": 1000.0}
    history = [old, newest]
    age_limit = phone_monitor.GUIDING_SAMPLE_MAX_AGE_SECONDS

    assert phone_monitor.guiding_rms_arcsec(history, 1000.0 + age_limit) == pytest.approx(0.5)
    assert phone_monitor.guiding_rms_arcsec(history, 1001.0 + age_limit) is None
    for unusable in (None, [], [{**newest, "rmsRa": None}], [{**newest, "time": "?"}], [old, {}]):
        assert phone_monitor.guiding_rms_arcsec(unusable, 1000.0) is None
    status = {**CONNECTED, "guidingHistory": history}
    summary = phone_monitor.telescope_summary(status, now_seconds=1010.0)
    assert summary["guidingRmsArcsec"] == pytest.approx(0.5)


def test_a_stop_is_sent_also_for_a_lost_telescope() -> None:
    """The stop does not depend on the connection."""
    lost = {**CONNECTED, "connectionStatus": "Disconnected"}
    assert phone_monitor.telescope_summary(lost, STOP)["stop"] == STOP


def test_the_feed_gives_the_stop() -> None:
    """The feed asks for the stop with each snapshot."""
    feed = MonitorFeed(read_jobs=list, read_telescope=lambda: dict(CONNECTED), read_stop=lambda: STOP)
    assert asyncio.run(feed.snapshot())["telescope"]["stop"] == STOP


def test_fast_changing_readings_are_not_a_change_of_their_own() -> None:
    """Position and guiding wait; a stop goes out at once."""
    first = {"telescope": phone_monitor.telescope_summary(CONNECTED)}
    moved = {**CONNECTED, "ra": "17h 0m 0.00s", "dec": "+1° 00′ 00.0″", "altitude": "1° 0′ 0.0″"}
    history = [{"rmsRa": 1.0, "rmsDec": 1.0, "time": time.time()}]
    second = {"telescope": phone_monitor.telescope_summary({**moved, "guidingHistory": history})}
    stopped = {"telescope": phone_monitor.telescope_summary(CONNECTED, STOP)}

    assert phone_monitor.without_position(first) == phone_monitor.without_position(second)
    assert phone_monitor.without_position(first) != phone_monitor.without_position(stopped)


def test_placeholders_become_null() -> None:
    """A disconnected telescope keeps no old or placeholder value."""
    stale = {**CONNECTED, "connectionStatus": "Disconnected", "altitude": "0.0", "filter": "None"}
    for status in (stale, None):
        summary = phone_monitor.telescope_summary(status)
        assert summary.pop("isConnected") is False
        assert summary.pop("tracking") == "Unknown"
        assert set(summary.values()) == {None}
    unknown = phone_monitor.telescope_summary({**CONNECTED, "altitude": "Unknown", "filter": "None"})
    assert unknown["altitudeDegrees"] is None
    assert unknown["filterName"] is None


@pytest.mark.parametrize(
    "message",
    [
        "Reading /home/someone/frames/a.fits",
        "Could not open lights/M31",
        r"Wrote C:\data\stack",
        "Saved ~/stack",
        "Saved master_dark.fits",
    ],
)
def test_text_that_could_hold_a_path_is_left_out(message: str) -> None:
    """Messages and names with paths become null."""
    assert phone_monitor.safe_message(message) is None
    assert phone_monitor.job_summary(_job(message=message))["message"] is None


def test_job_names_and_targets_are_plain() -> None:
    """Placeholder and path targets are null; a comet keeps its slash."""
    assert phone_monitor.job_summary(_job(job_type="reindex", target_id="global"))["targetName"] is None
    assert phone_monitor.job_summary(_job(target_id="/data/stack.fits"))["targetName"] is None
    assert phone_monitor.job_summary(_job(target_id="C/2023 A3"))["targetName"] == "C/2023 A3"
    assert phone_monitor.job_summary(_job(job_type="something_new"))["type"] == "Job"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer 2222-2222-2222"},
        {"Authorization": "Basic x"},
    ],
)
def test_a_missing_or_wrong_key_is_refused_after_a_wait(
    backend: Backend, phone: TestClient, headers: dict[str, str]
) -> None:
    """The refusal comes before accept, after the delay."""
    started = time.monotonic()
    assert _refused(phone, "/ws/monitor", headers) == 4401
    assert time.monotonic() - started >= 0.05
    assert backend.job_reads == 0


def test_the_key_is_not_read_from_the_address(backend: Backend, phone: TestClient, key: str) -> None:
    """A query parameter is ignored."""
    for name in ("token", "key"):
        assert _refused(phone, f"/ws/monitor?{name}={key}", {}) == 4401


def test_without_a_key_every_phone_is_refused(backend: Backend, phone: TestClient, key: str) -> None:
    """Removing the key shuts the door, even for the old key."""
    phone_access.remove_key()
    assert _refused(phone, "/ws/monitor", _bearer(key)) == 4401


@pytest.mark.parametrize("origin", ["http://localhost:5173", "app://.", "null", "http://evil.example.com"])
def test_a_web_page_is_refused(backend: Backend, phone: TestClient, key: str, origin: str) -> None:
    """Any Origin header is refused, even with the right key."""
    assert _refused(phone, "/ws/monitor", {**_bearer(key), "Origin": origin}) == 4403


def test_the_session_token_does_not_open_it(backend: Backend, phone: TestClient) -> None:
    """The full-access token is not a phone key."""
    assert _refused(phone, "/ws/monitor", _bearer(session_auth.SESSION_TOKEN)) == 4401


@pytest.mark.parametrize("endpoint", ["/ws/events", "/ws/rpc"])
def test_the_phone_key_opens_no_other_socket(
    backend_from_outside: TestClient, key: str, endpoint: str
) -> None:
    """Neither as a query token nor as a header."""
    assert _refused(backend_from_outside, f"{endpoint}?token={key}", {}) == 4401
    assert _refused(backend_from_outside, endpoint, _bearer(key)) == 4401


def test_the_phone_key_cannot_call_the_backend(backend_from_outside: TestClient, key: str) -> None:
    """``/api/rpc`` refuses it."""
    body = {"jsonrpc": "2.0", "method": "system:get_config", "params": {}, "id": 1}
    for secret in (key, phone_access.format_key(key)):
        response = backend_from_outside.post("/api/rpc", json=body, headers=_bearer(secret))
        assert response.status_code == 401


@pytest.mark.parametrize(
    "path", ["/", "/api/rpc", "/api/session-token", "/api/ready", "/static/x", "/docs", "/ws/monitor"]
)
def test_the_phone_app_serves_no_web_page(phone: TestClient, key: str, path: str) -> None:
    """Every plain request to the phone's server finds nothing."""
    for send in (phone.get, phone.post):
        response = send(path, headers=_bearer(key))
        assert response.status_code == 404
        assert session_auth.SESSION_TOKEN not in response.text


@pytest.mark.parametrize("path", ["/", "/ws/events", "/ws/rpc", "/ws/monitor/", "/static"])
def test_the_phone_app_has_one_socket(phone: TestClient, key: str, path: str) -> None:
    """No other address accepts, not even with the key or the token."""
    for secret in (key, session_auth.SESSION_TOKEN):
        _refused(phone, f"{path}?token={secret}", _bearer(secret))


def test_the_main_backend_has_no_monitor_socket(backend_from_outside: TestClient, key: str) -> None:
    """There is one way in."""
    _refused(backend_from_outside, "/ws/monitor", _bearer(key))
    from backend.main_backend import app

    assert not [route for route in app.routes if getattr(route, "path", "") == "/ws/monitor"]


LOCAL_PEERS = [
    "127.0.0.1",
    "::1",
    "10.1.2.3",
    "172.16.0.1",
    "172.31.255.254",
    "192.168.1.20",
    "169.254.3.4",
    "fd12:3456::1",
    "fe80::1%eth0",
    "::ffff:192.168.1.20",
]
OTHER_PEERS = [
    "8.8.8.8",
    "172.32.0.1",
    "100.64.0.1",
    "100.127.255.254",
    "192.0.2.1",
    "198.18.0.1",
    # ruff: ignore[hardcoded-bind-all-interfaces] -- an address to refuse
    "0.0.0.0",
    "2001:4860:4860::8888",
    "2001:db8::1",
    "::ffff:8.8.8.8",
    "testclient",
]


@pytest.mark.parametrize("peer", LOCAL_PEERS)
def test_a_local_peer_is_served(backend: Backend, key: str, peer: str) -> None:
    """Loopback, private and link-local addresses reach the key check."""
    client = TestClient(monitor_socket.phone_app, client=(peer, 50000))
    with client.websocket_connect("/ws/monitor", headers=_bearer(key)) as connection:
        assert connection.receive_json()["version"] == 1


@pytest.mark.parametrize("peer", OTHER_PEERS)
def test_a_peer_from_elsewhere_is_refused_before_the_key(
    backend: Backend, key: str, peer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever its headers claim, and even with the right key."""
    check = MagicMock()
    monkeypatch.setattr(phone_access, "is_key_valid", check)
    client = TestClient(monitor_socket.phone_app, client=(peer, 50000))
    headers = {**_bearer(key), "X-Forwarded-For": "192.168.1.5", "Host": "localhost"}
    assert _refused(client, "/ws/monitor", headers) == 4403
    assert client.get("/ws/monitor", headers=headers).status_code == 403
    check.assert_not_called()


def test_only_so_many_phones_connect_at_once(
    backend: Backend, phone: TestClient, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One more than the limit is refused, and a freed place is reused."""
    monkeypatch.setattr(monitor_socket, "MAXIMUM_CONNECTIONS", 1)
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as first:
        first.receive_json()
        # Opened, then closed, so it does not look like a wrong key.
        with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as second:
            assert second.receive()["code"] == 4429
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as again:
        again.receive_json()


def test_guesses_beyond_the_limit_are_not_even_looked_at(
    backend: Backend, phone: TestClient, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the refusals are full, no key is compared."""
    monkeypatch.setattr(monitor_socket, "_delayed_refusals", monitor_socket.MAXIMUM_CONNECTIONS)
    check = MagicMock()
    monkeypatch.setattr(phone_access, "is_key_valid", check)
    assert _refused(phone, "/ws/monitor", _bearer(key)) == 4429
    check.assert_not_called()


@pytest.mark.parametrize("change", [phone_access.remove_key, phone_access.create_key])
def test_a_removed_or_replaced_key_closes_the_socket(
    backend: Backend, phone: TestClient, key: str, change: object
) -> None:
    """The open connection ends with code 4401."""
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as connection:
        connection.receive_json()
        change()
        started = time.monotonic()
        with pytest.raises(WebSocketDisconnect) as closed:
            connection.receive_text()
    assert closed.value.code == 4401
    assert time.monotonic() - started < 1.0


def test_a_message_is_sent_on_a_change_only(backend: Backend, phone: TestClient, key: str) -> None:
    """Nothing repeats; a change of job progress arrives next."""
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as connection:
        assert connection.receive_json()["jobs"][0]["progressCurrent"] == 3
        time.sleep(0.2)
        backend.jobs = [_job(progress_current=4)]
        assert connection.receive_json()["jobs"][0]["progressCurrent"] == 4


def test_a_move_alone_waits(
    backend: Backend, phone: TestClient, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new position is held back, another change goes out at once."""
    monkeypatch.setattr(monitor_socket, "POSITION_SECONDS", 0.6)
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as connection:
        connection.receive_json()
        started = time.monotonic()
        backend.telescope = {**CONNECTED, "altitude": "46° 0′ 0.0″"}
        assert connection.receive_json()["telescope"]["altitudeDegrees"] == pytest.approx(46.0)
        assert time.monotonic() - started >= 0.4
        started = time.monotonic()
        backend.telescope = {**CONNECTED, "altitude": "47° 0′ 0.0″", "filter": "R"}
        assert connection.receive_json()["telescope"]["filterName"] == "R"
        assert time.monotonic() - started < 0.4


def test_what_the_phone_sends_is_ignored(backend: Backend, phone: TestClient, key: str) -> None:
    """A request from the phone does nothing and gets no answer."""
    with phone.websocket_connect("/ws/monitor", headers=_bearer(key)) as connection:
        connection.receive_json()
        connection.send_json({"method": "telescope:park", "params": {}})
        connection.send_bytes(b"x")
        time.sleep(0.1)
        backend.jobs = []
        assert connection.receive_json()["jobs"] == []


def test_phones_share_one_job_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Within the shared second the job list is read once."""
    monkeypatch.setattr(phone_monitor, "JOBS_CACHE_SECONDS", 1.0)
    held = Backend()
    feed = MonitorFeed(read_jobs=held.read_jobs, read_telescope=lambda: None)

    async def ask() -> None:
        """Ask for three snapshots at once."""
        await asyncio.gather(feed.snapshot(), feed.snapshot(), feed.snapshot())

    asyncio.run(ask())
    assert held.job_reads == 1


def test_the_real_feed_never_asks_the_telescope(
    initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The container's feed reads the last poll, not the hardware."""
    service = initialized_container.telescope_service
    ask = MagicMock(side_effect=AssertionError("the telescope was asked"))
    monkeypatch.setattr(service, "get_status", ask)
    monkeypatch.setattr(service, "get_recent_status", ask)
    monkeypatch.setattr(service, "_last_status", dict(CONNECTED))
    snapshot = asyncio.run(initialized_container.phone_monitor_feed.snapshot())
    assert snapshot["telescope"]["targetName"] == "M 31"
    ask.assert_not_called()


@pytest.mark.parametrize(
    ("hostname", "host"),
    [
        ("localhost", None),
        ("127.0.0.1", None),
        ("", None),
        (socket.gethostname(), None),
        (f"{socket.gethostname().upper()}.local", None),
        ("stellarmate.local", "stellarmate.local"),
        ("192.168.1.30", "192.168.1.30"),
    ],
)
def test_the_indi_server_is_named_for_the_phone(hostname: str, host: str | None) -> None:
    """A server on the desktop itself has no host; any other keeps its name."""
    assert phone_monitor.indi_server(hostname, 7630) == {"host": host, "port": 7630}


def test_the_indi_server_is_given_only_while_connected() -> None:
    """A disconnected telescope gives the phone no server to connect to."""
    held = dict(CONNECTED)
    feed = MonitorFeed(
        read_jobs=list, read_telescope=lambda: held, read_indi_server=lambda: ("stellarmate.local", 7624)
    )
    server = {"host": "stellarmate.local", "port": 7624}
    assert asyncio.run(feed.snapshot())["telescope"]["indiServer"] == server
    held["connectionStatus"] = "Disconnected"
    assert asyncio.run(feed.snapshot())["telescope"]["indiServer"] is None
