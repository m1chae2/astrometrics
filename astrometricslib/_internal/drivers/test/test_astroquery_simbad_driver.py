"""Tests for the driver that owns this process's one SIMBAD client.

Two invariants are pinned here. First, that every request builds its own
client in the gateway package and nothing else builds or borrows one
(`test_every_request_builds_its_own_client`,
`test_no_other_module_imports_the_simbad_client`). Second, that requests do
not wait on each other, and that a region question may wait longer than the
others.

The behavioural tests drive the driver against a stand-in client rather
than astroquery's own. Both `conftest.py` files replace `astroquery` in
`sys.modules` with a `MagicMock` -- the root one with `setdefault`, the
`astrometricslib` one by assignment -- after the real package has already
been imported. Which object a module ends up holding therefore depends on
whether it was imported before or after that, so a test asserting against
"the real client" passes or fails on collection order.
"""

import pathlib
import queue
import sys
import threading
import types
from typing import Any

import pytest
import requests
from pyvo.dal.exceptions import DALQueryError, DALServiceError

from astrometricslib._internal.drivers.astroquery_simbad_driver import AstroquerySimbadDriver
from astrometricslib._internal.drivers.interfaces.simbad_driver import SimbadDriver
from astrometricslib._internal.drivers.outside_services import SIMBAD, classify_failure, gateway, host_state
from astrometricslib._internal.drivers.outside_services import clients as simbad_module
from astrometricslib._internal.drivers.outside_services.services import (
    SIMBAD_REGION_TIMEOUT_SECONDS,
    SIMBAD_TIMEOUT_SECONDS,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.service_run import service_run


class _FakeSession:
    """Stands in for the `requests.Session` astroquery queries through."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> str:
        self.calls.append({"method": method, "url": url, **kwargs})
        return "response"


class _FakeSimbad:
    """Stands in for an astroquery `SimbadClass` instance."""

    def __init__(self, result: Any = "table") -> None:
        self._session = _FakeSession()
        self.ROW_LIMIT: int | None = None
        self.events: list[tuple] = []
        self._result = result

    def reset_votable_fields(self) -> None:
        self.events.append(("reset",))

    def add_votable_fields(self, *fields: str) -> None:
        self.events.append(("add", fields))

    def query_region(self, coordinates: Any, radius: str | None = None) -> Any:
        self.events.append(("query_region", coordinates, radius))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result

    def query_object(self, object_name: str) -> Any:
        self.events.append(("query_object", object_name))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result

    def query_tap(self, adql_query: str) -> Any:
        self.events.append(("query_tap", adql_query))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


CDS_SERVER = "simbad.cds.unistra.fr"
HARVARD_SERVER = "simbad.harvard.edu"


class _FakeConfiguration:
    """A stand-in settings object that names the preferred SIMBAD server."""

    def __init__(self, preferred_server: str) -> None:
        """Store the preferred server.

        Parameters
        ----------
        preferred_server : `str`
            The server `get_simbad_preferred_server` returns.
        """
        self.preferred_server = preferred_server

    def get_simbad_preferred_server(self) -> str:
        """Return the stored preference.

        Returns
        -------
        server : `str`
            The preferred SIMBAD server.
        """
        return self.preferred_server


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with the default server setting."""
    monkeypatch.setattr(gateway, "get_configuration", lambda: _FakeConfiguration(HARVARD_SERVER))


@pytest.fixture
def fake_client(monkeypatch: pytest.MonkeyPatch) -> _FakeSimbad:
    """Install a stand-in as the driver's one client.

    Returns
    -------
    client : `_FakeSimbad`
        The stand-in the driver will build for each request.
    """
    client = _FakeSimbad()
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)
    return client


# --- One client for each request -------------------------------------------


def _install_simbad_class(monkeypatch: pytest.MonkeyPatch, factory: Any) -> None:
    """Make `from astroquery.simbad import SimbadClass` give `factory`."""
    monkeypatch.setitem(sys.modules, "astroquery.simbad", types.SimpleNamespace(SimbadClass=factory))


def test_every_request_builds_its_own_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each request gets a new client, so none can see another's columns."""
    built: list[_FakeSimbad] = []

    def build() -> _FakeSimbad:
        client = _FakeSimbad()
        built.append(client)
        return client

    _install_simbad_class(monkeypatch, build)

    AstroquerySimbadDriver().query_object("M 13")
    AstroquerySimbadDriver().query_object("M 81")
    AstroquerySimbadDriver().query_region("coord", radius="0.5d")

    assert len(built) == 3
    assert len({id(client) for client in built}) == 3


def test_requests_do_not_wait_on_each_other(monkeypatch: pytest.MonkeyPatch) -> None:
    """A waiting region question does not hold up a name lookup."""
    region_started = threading.Event()
    release_region = threading.Event()
    answers: queue.Queue[str] = queue.Queue()

    class _SlowRegionSimbad(_FakeSimbad):
        def query_region(self, coordinates: Any, radius: str | None = None) -> Any:
            region_started.set()
            assert release_region.wait(timeout=10)
            return "region table"

    clients = {"region": _SlowRegionSimbad(), "object": _FakeSimbad(result="object table")}
    handed_out = iter([clients["region"], clients["object"]])
    _install_simbad_class(monkeypatch, lambda: next(handed_out))

    def ask_region() -> None:
        answers.put(f"region:{AstroquerySimbadDriver().query_region('coord', radius='0.5d')}")

    region_thread = threading.Thread(target=ask_region)
    region_thread.start()
    assert region_started.wait(timeout=5)

    object_answer = AstroquerySimbadDriver().query_object("M 13")
    assert object_answer == "object table"
    assert answers.empty()

    release_region.set()
    region_thread.join(timeout=5)
    assert answers.get_nowait() == "region:region table"


def test_no_other_module_imports_the_simbad_client() -> None:
    """Only the gateway package may import from `astroquery.simbad`.

    The one-client rule is only worth anything if nothing else reaches
    past the gateway to astroquery directly. The enforcement test of the
    gateway checks every network client in both libraries.
    """
    package_root = pathlib.Path(simbad_module.__file__).parent.parent
    gateway_folder = pathlib.Path(simbad_module.__file__).resolve().parent

    offenders = []
    for path in package_root.rglob("*.py"):
        if gateway_folder in path.resolve().parents or "__pycache__" in path.parts or "test" in path.parts:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "astroquery.simbad" in stripped and (
                stripped.startswith("import ") or stripped.startswith("from ")
            ):
                offenders.append(f"{path.relative_to(package_root)}:{number}: {stripped}")

    assert offenders == [], (
        "these modules bypass the outside-service gateway and would give the "
        "process a second SIMBAD client:\n  " + "\n  ".join(offenders)
    )


# --- Request timeout --------------------------------------------------------


def test_the_client_session_carries_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client is built with a request timeout already installed.

    `requests` applies no timeout of its own, so without this a stalled
    SIMBAD connection blocks the calling analysis run indefinitely.
    """
    _install_simbad_class(monkeypatch, _FakeSimbad)

    client = simbad_module._build_simbad_client(SIMBAD.timeout_seconds)
    client._session.request("GET", "https://simbad.invalid/tap")

    assert client._session.calls[0]["timeout"] == SIMBAD.timeout_seconds


def test_only_region_questions_wait_longer(monkeypatch: pytest.MonkeyPatch) -> None:
    """A region question waits longer than a name or an ADQL question."""
    timeouts: dict[str, float] = {}

    class _RecordingSimbad(_FakeSimbad):
        def _record(self, question: str) -> str:
            self._session.request("GET", "https://simbad.invalid/")
            timeouts[question] = self._session.calls[-1]["timeout"]
            return "table"

        def query_region(self, coordinates: Any, radius: str | None = None) -> Any:
            return self._record("region")

        def query_object(self, object_name: str) -> Any:
            return self._record("object")

        def query_tap(self, adql_query: str) -> Any:
            return self._record("tap")

    _install_simbad_class(monkeypatch, _RecordingSimbad)
    driver = AstroquerySimbadDriver()

    driver.query_region("coord", radius="0.5d")
    driver.query_object("M 13")
    driver.query_tap("SELECT main_id FROM basic")

    assert timeouts == {
        "region": SIMBAD_REGION_TIMEOUT_SECONDS,
        "object": SIMBAD_TIMEOUT_SECONDS,
        "tap": SIMBAD_TIMEOUT_SECONDS,
    }
    assert SIMBAD_REGION_TIMEOUT_SECONDS > SIMBAD_TIMEOUT_SECONDS


def test_an_explicit_timeout_is_not_overridden() -> None:
    """The default only fills in; a caller's own timeout still wins."""
    client = _FakeSimbad()
    simbad_module._install_request_timeout(client, SIMBAD.timeout_seconds)

    client._session.request("GET", "https://simbad.invalid/tap", timeout=5)

    assert client._session.calls[0]["timeout"] == 5


# --- Configuration and locking ----------------------------------------------


def test_query_region_resets_before_requesting_its_columns(fake_client: _FakeSimbad) -> None:
    """Each query clears the previous caller's columns before adding its own.

    astroquery accumulates requested columns, so skipping the reset would
    hand one pipeline the columns another asked for.
    """
    result = AstroquerySimbadDriver().query_region(
        "coord", radius="0.5d", votable_fields=("otype", "ids"), row_limit=100
    )

    assert result == "table"
    assert fake_client.events == [
        ("reset",),
        ("add", ("otype", "ids")),
        ("query_region", "coord", "0.5d"),
    ]
    assert fake_client.ROW_LIMIT == 100


def test_query_object_passes_its_columns_through(fake_client: _FakeSimbad) -> None:
    """Named lookups configure the same client the same way."""
    result = AstroquerySimbadDriver().query_object("M 13", votable_fields=("otype", "ra", "dec"))

    assert result == "table"
    assert fake_client.events == [
        ("reset",),
        ("add", ("otype", "ra", "dec")),
        ("query_object", "M 13"),
    ]


def test_no_columns_requested_still_resets(fake_client: _FakeSimbad) -> None:
    """An empty field list must not leave the previous caller's columns."""
    AstroquerySimbadDriver().query_object("M 13")

    assert fake_client.events == [("reset",), ("query_object", "M 13")]
    assert fake_client.ROW_LIMIT is None


def test_a_failed_query_does_not_block_the_next_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SIMBAD outage must not leave anything that stalls later lookups."""
    # The first question fails; the next question's client works.
    results = iter([ConnectionError("SIMBAD unreachable"), "table"])
    _install_simbad_class(monkeypatch, lambda: _FakeSimbad(result=next(results)))

    with pytest.raises(ExternalServiceError):
        AstroquerySimbadDriver().query_object("M 13")

    assert AstroquerySimbadDriver().query_object("M 13") == "table"


def test_a_service_error_is_reported_as_an_external_service_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SIMBAD server error reaches the caller as `ExternalServiceError`.

    The original error stays attached as the cause, so the log still shows
    what the server said.
    """
    service_error = DALServiceError("SIMBAD returned HTTP 503", code=503)
    monkeypatch.setattr(
        simbad_module, "_build_simbad_client", lambda timeout_seconds: _FakeSimbad(result=service_error)
    )

    with pytest.raises(ExternalServiceError) as raised:
        AstroquerySimbadDriver().query_region("coord", radius="0.5d")

    assert raised.value.__cause__ is service_error


def test_concurrent_queries_do_not_interleave_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two threads must not see each other's half-applied column set.

    This is the failure the lock exists to prevent: without it, one
    caller's `reset_votable_fields` lands between another's reset and its
    own `add_votable_fields`, and the second query returns the wrong
    columns.
    """
    handoff: queue.Queue = queue.Queue()

    class _SlowSimbad(_FakeSimbad):
        def add_votable_fields(self, *fields: str) -> None:
            # Give the other thread every chance to interleave here.
            handoff.put(fields)
            self.events.append(("add", fields))

    client = _SlowSimbad()
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)

    threads = [
        threading.Thread(
            target=AstroquerySimbadDriver().query_object, args=("M 13",), kwargs={"votable_fields": (name,)}
        )
        for name in ("otype", "ids")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    # Each query's three steps must appear as an uninterrupted run.
    assert len(client.events) == 6
    for start in (0, 3):
        window = client.events[start : start + 3]
        assert window[0] == ("reset",)
        assert window[1][0] == "add"
        assert window[2][0] == "query_object"


def test_the_driver_implements_the_simbad_interface() -> None:
    """`AstroquerySimbadDriver` is a `SimbadDriver`."""
    assert isinstance(AstroquerySimbadDriver(), SimbadDriver)


def test_query_tap_sends_the_query_without_touching_the_column_selection(fake_client: _FakeSimbad) -> None:
    """A TAP query names its own columns, so no votable fields are added."""
    result = AstroquerySimbadDriver().query_tap("SELECT main_id FROM basic")

    assert result == "table"
    assert fake_client.events == [("query_tap", "SELECT main_id FROM basic")]


def test_a_tap_failure_is_reported_as_an_external_service_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreachable TAP service raises our error."""
    monkeypatch.setattr(
        simbad_module,
        "_build_simbad_client",
        lambda timeout_seconds: _FakeSimbad(result=ConnectionError("SIMBAD unreachable")),
    )

    with pytest.raises(ExternalServiceError):
        AstroquerySimbadDriver().query_tap("SELECT main_id FROM basic")


# --- One try, and silence for the rest of a run ----------------------------


def _count_queries(client: _FakeSimbad) -> int:
    """Count the queries a stand-in client was sent.

    Returns
    -------
    count : `int`
        The number of query events.
    """
    return len([event for event in client.events if event[0].startswith("query")])


@pytest.mark.parametrize(
    "failure",
    [
        requests.exceptions.ConnectionError("refused"),
        ValueError("unreadable reply"),
        DALServiceError("SIMBAD returned HTTP 503", code=503),
    ],
)
def test_one_failure_silences_simbad_for_the_run(failure: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    """After one failed question, the run sends nothing more."""
    client = _FakeSimbad(result=failure)
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)
    driver = AstroquerySimbadDriver()

    with service_run():
        with pytest.raises(ExternalServiceError):
            driver.query_object("M 13")
        with pytest.raises(ExternalServiceError) as silenced:
            driver.query_region("coord", radius="0.5d")
        with pytest.raises(ExternalServiceError):
            driver.query_tap("SELECT 1")

    assert _count_queries(client) == 1
    assert silenced.value.details["paused"] is True


def test_outside_a_run_each_lookup_asks_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A person who asks again is answered by a new try."""
    client = _FakeSimbad(result=ConnectionError("SIMBAD unreachable"))
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)
    driver = AstroquerySimbadDriver()

    for _ in range(3):
        with pytest.raises(ExternalServiceError):
            driver.query_object("M 13")
    client._result = "table"

    assert driver.query_object("M 13") == "table"
    assert _count_queries(client) == 4
    assert host_state.pause_remaining(HARVARD_SERVER) == 0


def test_a_connection_error_wrapped_by_another_error_is_still_a_connection_failure() -> None:
    """The cause chain is followed, because pyvo wraps `requests` errors."""
    wrapped = DALServiceError("could not connect")
    wrapped.__cause__ = requests.exceptions.ConnectionError("refused")

    assert classify_failure(wrapped).kind.value == "connection"
    assert classify_failure(DALServiceError("HTTP 503", code=503)).kind.value == "busy"


class _TwoServerSimbad(_FakeSimbad):
    """A stand-in whose answer depends on which server it is pointed at."""

    def __init__(self, outcomes: dict[str, object]) -> None:
        """Store the outcome of each server.

        Parameters
        ----------
        outcomes : `dict` [`str`, `object`]
            Each server's reply, or the exception it raises.
        """
        super().__init__()
        self.outcomes = outcomes
        self.server = ""
        self.asked: list[str] = []

    def query_tap(self, _query: str) -> object:
        """Answer as the current server would.

        Returns
        -------
        reply : `object`
            The current server's reply. Its exception, when it has one, is
            raised instead.
        """
        self.asked.append(self.server)
        outcome = self.outcomes[self.server]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


MAIN_SERVER, MIRROR_SERVER = HARVARD_SERVER, CDS_SERVER


@pytest.mark.parametrize("preferred", [HARVARD_SERVER, CDS_SERVER])
def test_only_the_preferred_server_is_asked(preferred: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The two servers are one service, so the other is not a second try."""
    other = CDS_SERVER if preferred == HARVARD_SERVER else HARVARD_SERVER
    client = _TwoServerSimbad({preferred: ConnectionError("down"), other: "rows"})
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)
    monkeypatch.setattr(gateway, "get_configuration", lambda: _FakeConfiguration(preferred))

    with pytest.raises(ExternalServiceError):
        AstroquerySimbadDriver().query_tap("SELECT 1")

    assert client.asked == [preferred]


def test_a_pyvo_error_with_no_http_status_counts_as_unreachable() -> None:
    """A capabilities failure from pyvo has no status and no network error."""
    capabilities = DALServiceError("Unable to access the capabilities endpoint")
    assert classify_failure(capabilities).kind.value == "connection"
    assert classify_failure(DALServiceError("server error", code=500)).kind.value == "server error"


def test_the_two_servers_are_the_ones_astroquery_accepts() -> None:
    """The driver knows exactly the two SIMBAD servers."""
    assert set(SIMBAD.hosts) == {CDS_SERVER, HARVARD_SERVER}


def test_a_busy_reply_is_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A "too busy" reply counts as the one try."""
    busy = DALQueryError("TAP service too busy! No connection available.")
    client = _TwoServerSimbad({MAIN_SERVER: busy, MIRROR_SERVER: "rows"})
    monkeypatch.setattr(simbad_module, "_build_simbad_client", lambda timeout_seconds: client)

    with pytest.raises(ExternalServiceError):
        AstroquerySimbadDriver().query_tap("SELECT 1")

    assert client.asked == [MAIN_SERVER]
