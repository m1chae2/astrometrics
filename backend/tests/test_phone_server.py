"""Purpose: Tests for the phone's own server, on real network ports.

Description: The server is open while a phone key exists, on a port of its
own. A port in use or a failing server never harms the backend, it installs
no signal handlers, and it stays closed in test runs and without the real
observatory unless the port is named.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import signal
import socket
import ssl
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- starts the backend
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import websockets

from backend import launch_contract
from backend.container import Container
from backend.launch_contract import (
    ACTIVE_SOURCE_VARIABLE,
    PHONE_PORT_VARIABLE,
    REAL_CONFIG_HOME_VARIABLE,
    SIMULATED,
)
from backend.routers import phone_socket
from backend.services.infrastructure import phone_access, phone_certificate, phone_server
from backend.services.infrastructure.phone_access import PhoneAccessService
from backend.services.infrastructure.phone_server import PhoneServer

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Run these tests on asyncio only.

    Returns
    -------
    name : `str`
        The event loop to use.
    """
    return "asyncio"


def _free_port() -> int:
    """Find a port nothing uses.

    Returns
    -------
    port : `int`
        A free port number.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(autouse=True)
def port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    """Name a free phone port and keep the key in the test's folder.

    Returns
    -------
    port : `int`
        The phone port of this test.
    """
    number = _free_port()
    monkeypatch.setenv(REAL_CONFIG_HOME_VARIABLE, str(tmp_path))
    monkeypatch.setenv(PHONE_PORT_VARIABLE, str(number))
    monkeypatch.setattr(phone_socket, "CHECK_SECONDS", 0.02)
    return number


@pytest.fixture
async def server(initialized_container: Container) -> AsyncIterator:
    """Give a phone server, and close it afterwards.

    Yields
    ------
    server : `PhoneServer`
        A server that is not started.
    """
    held = PhoneServer()
    yield held
    await held.close()


async def _start(server: PhoneServer) -> None:
    """Start the server as the backend's lifespan does."""
    await server.start(phone_socket.phone_app, phone_socket.connected_phones)


def _pinned_context() -> ssl.SSLContext:
    """Trust the computer's own certificate and nothing else, as a phone does.

    Returns
    -------
    context : `ssl.SSLContext`
        A client context that does not check names.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.load_verify_locations(phone_certificate.certificate_path())
    return context


def _connect(port: int, key: str) -> websockets.connect:
    """Connect to the events like a phone.

    Returns
    -------
    connection : `websockets.connect`
        The connection, to use with ``async with``.
    """
    return websockets.connect(
        f"wss://127.0.0.1:{port}/ws/events",
        additional_headers={"Authorization": f"Bearer {key}"},
        ssl=_pinned_context(),
        proxy=None,
    )


def _is_listening(port: int) -> bool:
    """Report whether something accepts connections on the port.

    Returns
    -------
    listening : `bool`
        `True` if a connection is taken.
    """
    with socket.socket() as probe:
        probe.settimeout(1.0)
        return probe.connect_ex(("127.0.0.1", port)) == 0


async def _close_code(connection: websockets.ClientConnection) -> int:
    """Read until the server closes.

    Returns
    -------
    code : `int`
        The close code.
    """
    with pytest.raises(websockets.ConnectionClosed) as closed:
        async with asyncio.timeout(5):
            while True:
                await connection.recv()
    return closed.value.rcvd.code


async def test_the_port_opens_at_start_when_there_is_a_key(server: PhoneServer, port: int) -> None:
    """A saved key opens the port; a phone gets the status."""
    key = phone_access.create_key()
    handlers = [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)]
    await _start(server)
    assert server.is_open
    assert [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)] == handlers
    async with _connect(port, key) as connection:
        first = json.loads(await connection.recv())
        assert first["action"] == "system_state_update"
        sent = connection.transport.get_extra_info("ssl_object").getpeercert(binary_form=True)
    digest = base64.urlsafe_b64encode(hashlib.sha256(sent).digest()).decode().rstrip("=")
    assert PhoneAccessService(server).get_access()["fingerprint"] == digest
    await server.close()
    assert not _is_listening(port)


async def test_without_a_key_the_port_stays_closed(server: PhoneServer, port: int) -> None:
    """Nothing listens until a key is made."""
    await _start(server)
    assert not server.is_open
    assert not _is_listening(port)


async def test_the_calls_open_replace_and_close(server: PhoneServer, port: int) -> None:
    """Create opens, a new key drops the old phone, remove closes."""
    await _start(server)
    service = PhoneAccessService(server)

    first = await asyncio.to_thread(service.create_key)
    assert (first["isOpen"], first["problem"], first["port"]) == (True, None, port)
    async with _connect(port, first["key"]) as connection:
        await connection.recv()
        running = server._task
        second = await asyncio.to_thread(service.create_key)
        assert server._task is running, "a new key must not restart the server"
        assert await _close_code(connection) == 4401

    async with _connect(port, second["key"]) as connection:
        await connection.recv()
        removing = asyncio.create_task(asyncio.to_thread(service.remove_key))
        assert await _close_code(connection) == 4401
        removed = await removing
    assert (removed["key"], removed["isOpen"], removed["problem"]) == (None, False, None)
    assert not _is_listening(port)

    again = await asyncio.to_thread(service.create_key)
    assert again["isOpen"] is True


async def test_a_key_removed_elsewhere_closes_the_port(server: PhoneServer, port: int) -> None:
    """Another backend may delete the shared key file."""
    phone_access.create_key()
    await _start(server)
    phone_access.remove_key()
    async with asyncio.timeout(5):
        while _is_listening(port):
            await asyncio.sleep(0.1)
    assert not server.is_open


async def test_a_port_in_use_is_reported_once_and_harms_nothing(
    server: PhoneServer, port: int, caplog: pytest.LogCaptureFixture
) -> None:
    """A second backend keeps running and says why no phone can connect."""
    phone_access.create_key()
    service = PhoneAccessService(server)
    with socket.socket() as other, caplog.at_level(logging.WARNING, phone_server.__name__):
        other.bind(("127.0.0.1", port))
        other.listen()
        await _start(server)
        await server.open()
        access = await asyncio.to_thread(service.get_access)
    assert access["isOpen"] is False
    assert access["problem"] == f"Port {port} is used by another program."
    assert len([record for record in caplog.records if record.name == phone_server.__name__]) == 1
    await server.open()
    assert server.is_open


async def test_a_server_that_fails_is_reported_and_contained(
    server: PhoneServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even a SystemExit from uvicorn stays inside the phone server."""
    phone_access.create_key()

    # ruff: ignore[unused-async] -- stands in for an async method
    async def fail(self: object, sockets: object = None) -> None:
        """End the way uvicorn ends a failed start.

        Raises
        ------
        SystemExit
            Always.
        """
        raise SystemExit(3)

    monkeypatch.setattr(phone_server._Server, "serve", fail)
    await _start(server)
    assert not server.is_open
    assert server.problem == "The phone port stopped working."


async def test_a_silent_connection_is_dropped(
    server: PhoneServer, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection that never finishes its TLS handshake ends."""
    monkeypatch.setattr(phone_server, "HANDSHAKE_SECONDS", 0.2)
    phone_access.create_key()
    await _start(server)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"\x16\x03\x01")
    async with asyncio.timeout(3):
        try:
            assert await reader.read() == b""
        except ConnectionResetError:
            pass
    writer.close()


async def test_a_stranger_is_dropped_on_connecting(
    server: PhoneServer, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An address that is not local is dropped before it asks for anything."""
    phone_access.create_key()
    await _start(server)
    monkeypatch.setattr(phone_server.session_auth, "is_local_peer", MagicMock(return_value=False))
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=_pinned_context())
    async with asyncio.timeout(3):
        try:
            assert await reader.read() == b""
        except ConnectionResetError:
            pass
    writer.close()


async def test_a_simulated_telescope_opens_the_port_too(
    server: PhoneServer, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phone also works with the simulated telescope."""
    monkeypatch.delenv("ASTROMETRICS_TESTING", raising=False)
    monkeypatch.delenv(PHONE_PORT_VARIABLE)
    monkeypatch.setattr(launch_contract, "DEFAULT_PHONE_PORT", port)
    monkeypatch.setenv(ACTIVE_SOURCE_VARIABLE, SIMULATED)
    phone_access.create_key()
    await _start(server)
    assert server.is_open


async def test_a_test_run_does_not_open_the_port_by_itself(
    server: PhoneServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the named port, a test run stays closed."""
    monkeypatch.setenv("ASTROMETRICS_TESTING", "1")
    monkeypatch.delenv(PHONE_PORT_VARIABLE)
    listen = MagicMock()
    monkeypatch.setattr(phone_server, "_listening_socket", listen)
    phone_access.create_key()
    await _start(server)
    assert not server.is_open
    listen.assert_not_called()
    assert server.problem.endswith(".")


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM does not stop a process cleanly")
async def test_the_backend_stops_with_a_phone_connected(port: int) -> None:
    """A real backend ends on SIGTERM and closes its phone."""
    key = phone_access.create_key()
    environment = {
        **os.environ,
        "ASTROMETRICS_PORT": str(_free_port()),
        "ASTROMETRICS_BIND_HOST": "127.0.0.1",
        "ASTROMETRICS_TESTING": "1",
        "ASTROMETRICS_OFFLINE": "1",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "backend.main_backend"],
        cwd=Path(__file__).parents[2],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(40):
            while not _is_listening(port):
                assert process.poll() is None, "the backend ended early"
                await asyncio.sleep(0.2)
        async with _connect(port, key) as connection:
            await connection.recv()
            started = time.monotonic()
            process.send_signal(signal.SIGTERM)
            assert await _close_code(connection) in (1012, 1001)
        await asyncio.to_thread(process.wait, 15)
        assert time.monotonic() - started < 10
        assert not _is_listening(port)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


async def test_the_certificate_is_kept_and_private(server: PhoneServer) -> None:
    """A new key keeps the certificate; only the owner reads its key."""
    await _start(server)
    service = PhoneAccessService(server)
    first = await asyncio.to_thread(service.create_key)
    await asyncio.to_thread(service.remove_key)
    second = await asyncio.to_thread(service.create_key)
    assert first["fingerprint"] == second["fingerprint"]
    assert len(first["fingerprint"]) == 43
    if sys.platform != "win32":
        assert phone_certificate.certificate_path().stat().st_mode & 0o777 == 0o600


async def test_plain_text_gets_nothing(server: PhoneServer, port: int) -> None:
    """Without TLS there is no connection."""
    key = phone_access.create_key()
    await _start(server)
    with pytest.raises((websockets.InvalidMessage, OSError)):
        await websockets.connect(
            f"ws://127.0.0.1:{port}/ws/events",
            additional_headers={"Authorization": f"Bearer {key}"},
            proxy=None,
        )
