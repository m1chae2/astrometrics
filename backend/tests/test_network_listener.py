"""Tests of when the backend listens on the network on Windows."""

import asyncio
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from backend import main_backend
from backend.launch_contract import REAL_CONFIG_HOME_VARIABLE
from backend.services.infrastructure import network_listener, phone_access
from backend.services.infrastructure.host_check import detect_lan_ip
from backend.services.infrastructure.network_listener import LocalServer


async def _answer(scope: dict, receive: object, send: object) -> None:
    """Answer every request with 200."""
    await send({"type": "http.response.start", "status": 200, "headers": []})  # type: ignore[operator]
    await send({"type": "http.response.body", "body": b"ok"})  # type: ignore[operator]


@pytest.fixture(autouse=True)
def settings_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the phone key in the test's own folder."""
    monkeypatch.setenv(REAL_CONFIG_HOME_VARIABLE, str(tmp_path))


@pytest.fixture
def port() -> Iterator[int]:
    """Run a server on this computer only.

    Yields
    ------
    port : `int`
        Its port.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        number = probe.getsockname()[1]
    server = LocalServer(
        uvicorn.Config(_answer, host="127.0.0.1", port=number, lifespan="off", log_level="error")
    )
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()
    assert _reaches("127.0.0.1", number, wait_s=10)
    yield number
    server.should_exit = True
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert LocalServer.running is None


def _reaches(host: str, port: int, wait_s: float = 0) -> bool:
    """Ask the server for a page.

    Returns
    -------
    is_answered : `bool`
        Whether it answered within the time.
    """
    deadline = time.monotonic() + wait_s
    while True:
        try:
            with socket.create_connection((host, port), timeout=2) as link:
                link.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                if link.recv(100).startswith(b"HTTP/1.1 200"):
                    return True
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def test_a_new_key_opens_the_network_at_once(port: int) -> None:
    """The local port stays open, and a second key changes nothing."""
    address = detect_lan_ip()
    if address.startswith("127."):
        pytest.skip("This computer has no network.")
    if sys.platform != "win32":
        pytest.skip("Linux refuses a second listener on the port, and never needs one.")
    assert not _reaches(address, port)
    service = phone_access.PhoneAccessService()
    service.create_key()
    assert _reaches(address, port, wait_s=10)
    service.create_key()
    assert _reaches("127.0.0.1", port) and _reaches(address, port)


def test_a_port_that_cannot_be_opened_leaves_the_app_running(
    port: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The user is told in the log, and the app itself goes on."""
    monkeypatch.setattr(network_listener, "ANY_HOST", "203.0.113.1")
    network_listener.open_to_network()
    deadline = time.monotonic() + 10
    while "cannot connect" not in caplog.text and time.monotonic() < deadline:
        time.sleep(0.02)
    assert "cannot connect" in caplog.text
    assert _reaches("127.0.0.1", port)


@pytest.mark.parametrize(
    ("platform", "has_key", "expected"),
    [("win32", False, True), ("win32", True, False), ("linux", False, False)],
)
def test_only_windows_waits_for_a_key(
    platform: str, has_key: bool, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux does not ask about the firewall."""
    if has_key:
        phone_access.create_key()
    monkeypatch.setattr(network_listener.sys, "platform", platform)
    assert network_listener.starts_on_this_computer_only() is expected


def test_the_backend_starts_locally_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """A named host still wins, as with ``run_backend.sh --lan``."""
    served: list[uvicorn.Config] = []
    named: list[str] = []
    monkeypatch.setattr(main_backend, "register_thread_dump_signal", lambda: False)
    monkeypatch.setattr(main_backend.startup, "bind_helper_programs_to_backend_lifetime", lambda: False)
    monkeypatch.setattr(main_backend, "starts_on_this_computer_only", lambda: True)
    monkeypatch.setattr(main_backend, "run_local_server", served.append)
    monkeypatch.setattr(main_backend.uvicorn, "run", lambda app, **options: named.append(options["host"]))
    monkeypatch.delenv("ASTROMETRICS_TESTING", raising=False)
    monkeypatch.delenv("ASTROMETRICS_BIND_HOST", raising=False)
    main_backend.main()
    assert [config.host for config in served] == ["127.0.0.1"] and served[0].proxy_headers is False
    monkeypatch.setenv("ASTROMETRICS_BIND_HOST", "192.168.1.9")
    main_backend.main()
    assert named == ["192.168.1.9"]
