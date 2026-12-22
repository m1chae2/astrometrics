"""Purpose: Tests for skipping ssh when the host name has no address.

Description: With the telescope computer off, ssh spends about 5 s failing its
own name lookup. The driver looks the name up first and answers offline at once
when nothing resolves. These tests cover that shortcut and the cases where ssh
must still run.
"""

import concurrent.futures
import threading
import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

from astrometricslib.exceptions import ExternalServiceError
from wayfindinglib.drivers import host_resolver
from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface


@pytest.fixture(autouse=True)
def _own_lookup_thread(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give each test its own lookup thread.

    The program shares one thread for all name lookups. A real lookup that an
    earlier test left behind can keep it busy for seconds on Windows, and the
    name in the next test then looks as if it did not exist.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as thread:
        monkeypatch.setattr(host_resolver, "_LOOKUP_THREAD", thread)
        monkeypatch.setattr(
            host_resolver, "_PENDING_LOOKUPS", threading.BoundedSemaphore(host_resolver._MAX_PENDING_LOOKUPS)
        )
        yield


def _config_output(host_name: str, extra: str = "") -> MagicMock:
    """Build a fake ``ssh -G`` result that names a host.

    Returns
    -------
    result : `MagicMock`
        Stands in for the finished ssh process.
    """
    return MagicMock(stdout=f"user me\nhostname {host_name}\n{extra}")


def test_an_unresolvable_name_is_offline_without_starting_ssh() -> None:
    """A name with no address and none saved is offline in under 1 s."""
    driver = StellarMateInterface(host_alias="gone.local")
    with (
        patch("subprocess.run", return_value=_config_output("gone.local")) as mock_run,
        patch("wayfindinglib.drivers.host_resolver.socket.getaddrinfo", side_effect=OSError("no name")),
    ):
        started = time.monotonic()
        with pytest.raises(ExternalServiceError, match="cannot be found") as raised:
            driver._execute_command(["ssh", "--", "gone.local", "echo", "connected"])
        elapsed = time.monotonic() - started
    assert elapsed < 1.0
    assert raised.value.report == "status"
    assert driver._last_connection_status is False
    assert [call.args[0][:2] for call in mock_run.call_args_list] == [["ssh", "-G"]]


def test_a_resolvable_name_still_runs_ssh() -> None:
    """The online path runs ssh as before when the name resolves."""
    driver = StellarMateInterface(host_alias="here.local")
    answers = [_config_output("here.local"), MagicMock(stdout="connected\n")]
    with (
        patch("subprocess.run", side_effect=answers) as mock_run,
        patch(
            "wayfindinglib.drivers.host_resolver.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("192.0.2.7", 22))],
        ),
    ):
        assert driver._execute_command(["ssh", "--", "here.local", "echo", "connected"]) == "connected"
    assert mock_run.call_count == 2


def test_a_proxy_or_address_in_the_ssh_config_skips_the_shortcut() -> None:
    """Ssh decides when it is not given a name to look up here."""
    for output in (_config_output("gone.local", "proxyjump bastion\n"), _config_output("192.0.2.9")):
        driver = StellarMateInterface(host_alias="alias")
        with patch("subprocess.run", return_value=output):
            assert driver._name_cannot_be_found() is False
