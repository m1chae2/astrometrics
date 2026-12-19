"""Purpose: Tests for the gateway every outside request passes through.

Description: The gateway (``outside_services``) applies one rate limit per
host across processes, pauses a host after 429, 503, a timeout or
repeated refusals, honors ``Retry-After``, chooses between a service's
servers, serves stored answers while a service is paused, counts what
happened for a run, and keeps a run's total time on a service within its
budget. No test here uses the network: a fake function stands in
for each request.
"""

import itertools
import multiprocessing
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, ClassVar

import pytest
import requests
from astropy.table import Table

from astrometricslib._internal.drivers import catalog_cache
from astrometricslib._internal.drivers.catalog_answer_store import write_stored_answer
from astrometricslib._internal.drivers.outside_services import (
    SIMBAD,
    VIZIER,
    FailureKind,
    ServiceBudgetSpentError,
    ServicePausedError,
    call_service,
    classify_failure,
    gateway,
    host_state,
    merge_identical_requests,
)
from astrometricslib._internal.drivers.outside_services.failures import parse_retry_after
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.paths import catalog_cache_directory

HARVARD = "simbad.harvard.edu"
CDS = "simbad.cds.unistra.fr"


class _Config:
    """A settings stand-in that names the preferred servers."""

    @staticmethod
    def get_simbad_preferred_server() -> str:
        """Give the preferred SIMBAD server.

        Returns
        -------
        server : `str`
            Harvard.
        """
        return HARVARD

    @staticmethod
    def get_vizier_preferred_server() -> str:
        """Give the preferred VizieR server.

        Returns
        -------
        server : `str`
            The first VizieR host.
        """
        return VIZIER.hosts[0]


@pytest.fixture(autouse=True)
def fresh_gateway(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Forget remembered servers, use fixed settings and record the waits.

    Returns
    -------
    sleeps : `list` [`float`]
        Each wait the gateway asked for, in seconds.
    """
    sleeps: list[float] = []
    monkeypatch.setattr(gateway, "_last_answered", {})
    monkeypatch.setattr(gateway, "_preference_when_remembered", {})
    monkeypatch.setattr(gateway, "get_configuration", lambda: _Config())
    monkeypatch.setattr(gateway, "_sleep", sleeps.append)
    return sleeps


def _http_error(status: int, retry_after: str | None = None) -> requests.exceptions.HTTPError:
    """Build the error `requests` raises for an HTTP status.

    Returns
    -------
    error : `requests.exceptions.HTTPError`
        An error with a response that carries the status and header.
    """
    response = requests.Response()
    response.status_code = status
    if retry_after is not None:
        response.headers["Retry-After"] = retry_after
    return requests.exceptions.HTTPError(f"HTTP {status}", response=response)


# --- Rate limit -------------------------------------------------------------


def test_the_rate_limit_spaces_requests_to_one_host(
    fresh_gateway: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five requests in a burst wait one interval each, after the first.

    The clock is frozen. The test replaces the wait function, so no real time
    passes between calls, but on a slow disk (Windows) the file work between
    calls takes real time and would shorten each recorded wait.
    """
    monkeypatch.setattr(host_state, "_clock", lambda: 1000.0)
    for _ in range(5):
        call_service(SIMBAD, lambda host: "ok")

    interval = 1.0 / SIMBAD.requests_per_second
    assert len(fresh_gateway) == 4
    assert fresh_gateway[-1] == pytest.approx(4 * interval)


def test_each_host_has_its_own_rate_limit(fresh_gateway: list[float]) -> None:
    """A request to another host does not wait for the first host's slot."""
    host_state.reserve_slot("a.example", 1.0)

    assert host_state.reserve_slot("b.example", 1.0) == pytest.approx(0.0)


def _reserve_in_process(path: str, count: int, rate: float, queue: Any) -> None:
    """Take `count` slots in a separate process and report each one's time.

    Parameters
    ----------
    path : `str`
        The state file.
    count : `int`
        How many slots to take.
    rate : `float`
        Requests per second.
    queue : `multiprocessing.Queue`
        Receives the time each slot starts.
    """
    host_state.outside_state_path = lambda: Path(path)
    real_clock = host_state._clock
    reads: list[float] = []

    def recording_clock() -> float:
        """Read the clock and keep the reading the slot is measured from.

        Returns
        -------
        now : `float`
            The clock reading.
        """
        reads.append(real_clock())
        return reads[-1]

    host_state._clock = recording_clock
    for _ in range(count):
        wait = host_state.reserve_slot("shared.example", rate)
        # The slot is the moment the lock saw plus the wait. Reading the
        # clock again here would add the time the commit took, which differs
        # per process and is long on Windows.
        queue.put(reads[-1] + wait)


def test_the_rate_limit_holds_across_two_processes(tmp_path: Path) -> None:
    """Two processes taking slots together never start two in one interval."""
    # The state file must be inside the cache folder. A database anywhere else
    # makes its first writer claim the whole library, and the claim is refused
    # to the second child unless this (parent) process already holds it, which
    # depends on which tests ran before on this worker. Cache-folder files take
    # no claim. The name is unique, and the file is removed at the end.
    path = str(Path(catalog_cache_directory()) / f"shared_{tmp_path.name}.db")
    # "spawn" is the one start method every platform offers (Windows has no
    # "fork"). A spawned child starts fresh, so it gets the state file path
    # as an argument and sets it itself in `_reserve_in_process`.
    context = multiprocessing.get_context("spawn")
    queue: Any = context.Queue()
    rate = 20.0
    processes = [context.Process(target=_reserve_in_process, args=(path, 6, rate, queue)) for _ in range(2)]
    for process in processes:
        process.start()
    # A spawned child must import this module and the library first, which
    # is slow on a busy runner, so allow a generous wait.
    starts = sorted(queue.get(timeout=120) for _ in range(12))
    for process in processes:
        process.join(timeout=30)

    for suffix in ("", "-wal", "-shm"):
        Path(path + suffix).unlink(missing_ok=True)
    gaps = [later - earlier for earlier, later in itertools.pairwise(starts)]
    assert min(gaps) >= 1.0 / rate - 0.005


# --- Pauses -----------------------------------------------------------------


def test_a_503_pauses_the_host_and_a_later_call_skips_the_network() -> None:
    """After a 503 that repeats, nothing more is sent to that service."""
    calls: list[str] = []

    def ask(host: str) -> str:
        calls.append(host)
        raise _http_error(503)

    with pytest.raises(requests.exceptions.HTTPError):
        call_service(SIMBAD, ask)
    sent = len(calls)
    with pytest.raises(ServicePausedError):
        call_service(SIMBAD, ask)

    assert sent == len(SIMBAD.hosts) * (SIMBAD.busy_retries + 1)
    assert len(calls) == sent


def test_a_429_with_retry_after_is_honored_and_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pause lasts as long as the host asked, then the host is asked."""
    calls: list[str] = []

    def ask(host: str) -> str:
        calls.append(host)
        raise _http_error(429, "120")

    # Hold the clock still: the gateway waits between the two hosts, so on a
    # slow runner more than a second could pass before the pause is read.
    start = host_state._clock()
    monkeypatch.setattr(host_state, "_clock", lambda: start)
    with pytest.raises(requests.exceptions.HTTPError):
        call_service(SIMBAD, ask)

    assert len(calls) == len(SIMBAD.hosts)  # no repeat on the same host
    assert host_state.pause_remaining(HARVARD) == pytest.approx(120.0, abs=1.0)
    monkeypatch.setattr(host_state, "_clock", lambda: start + 119.0)
    with pytest.raises(ServicePausedError):
        call_service(SIMBAD, lambda host: "ok")
    monkeypatch.setattr(host_state, "_clock", lambda: start + 122.0)
    assert call_service(SIMBAD, lambda host: "ok") == "ok"


def test_without_retry_after_the_pause_doubles_up_to_the_cap() -> None:
    """Each further 503 in a row doubles the pause, up to the cap."""
    pauses = [
        host_state.record_failure(
            "grow.example",
            error_text="503",
            immediate=True,
            retry_after_seconds=None,
            failures_before_backoff=2,
            backoff_base_seconds=SIMBAD.backoff_base_seconds,
            backoff_cap_seconds=SIMBAD.backoff_cap_seconds,
        )
        for _ in range(7)
    ]

    assert pauses[:4] == pytest.approx([60.0, 120.0, 240.0, 480.0])
    assert pauses[4:] == pytest.approx([SIMBAD.backoff_cap_seconds] * 3)


def test_one_timeout_pauses_the_host_and_the_pause_doubles() -> None:
    """A timeout pauses at once; each further one doubles the pause."""
    pauses = [
        host_state.record_failure(
            "slow.example",
            error_text="timeout",
            immediate=True,
            retry_after_seconds=None,
            failures_before_backoff=VIZIER.failures_before_backoff,
            backoff_base_seconds=VIZIER.backoff_base_seconds,
            backoff_cap_seconds=VIZIER.backoff_cap_seconds,
        )
        for _ in range(5)
    ]

    assert pauses == pytest.approx([60.0, 120.0, 240.0, 480.0, 900.0])


def test_a_refused_connection_still_needs_two_failures_to_pause() -> None:
    """A fast failure may be a hiccup; only repeated ones pause the host."""

    def ask(host: str) -> str:
        raise ConnectionError("refused")

    for _ in range(VIZIER.failures_before_backoff - 1):
        with pytest.raises(ConnectionError):
            call_service(VIZIER, ask)
    assert all(host_state.pause_remaining(host) == 0 for host in VIZIER.hosts)
    with pytest.raises(ConnectionError):
        call_service(VIZIER, ask)
    assert all(host_state.pause_remaining(host) > 0 for host in VIZIER.hosts)


def _time_out_in_process(path: str, queue: Any) -> None:
    """Time out on a SIMBAD host in a separate process.

    Parameters
    ----------
    path : `str`
        The state file.
    queue : `multiprocessing.Queue`
        Receives ``"timed out"`` when the call has raised.
    """
    host_state.outside_state_path = lambda: Path(path)
    gateway.get_configuration = lambda: _Config()
    try:
        call_service(SIMBAD, lambda host: (_ for _ in ()).throw(TimeoutError("slow")))
    except TimeoutError:
        queue.put("timed out")


def test_a_timeout_in_one_process_makes_another_skip_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second caller fails fast and sends nothing to the paused hosts."""
    path = str(tmp_path / "shared.db")
    monkeypatch.setattr(host_state, "outside_state_path", lambda: Path(path))
    context = multiprocessing.get_context("spawn")
    queue: Any = context.Queue()
    process = context.Process(target=_time_out_in_process, args=(path, queue))
    process.start()
    # A spawned child imports the library first, slow on a busy runner.
    assert queue.get(timeout=120) == "timed out"
    process.join(timeout=30)
    sent: list[str] = []

    with pytest.raises(ServicePausedError):
        call_service(SIMBAD, lambda host: sent.append(host) or "ok")

    assert sent == []


def test_a_bad_reply_never_pauses() -> None:
    """A reply that arrived and was unusable says nothing against the host."""
    for _ in range(5):
        with pytest.raises(ValueError, match="bad"):
            call_service(SIMBAD, lambda host: (_ for _ in ()).throw(ValueError("bad reply")))

    assert host_state.pause_remaining(HARVARD) == 0


def test_a_good_answer_clears_the_failures() -> None:
    """One answer resets the count of failures in a row."""
    with pytest.raises(ConnectionError):
        call_service(VIZIER, lambda host: (_ for _ in ()).throw(ConnectionError("refused")))
    call_service(VIZIER, lambda host: "ok")

    assert host_state.read_host_state(VIZIER.hosts[0]).failures == 0


# --- Server choice ----------------------------------------------------------


def test_the_other_server_is_asked_when_the_first_is_down() -> None:
    """A refused connection hands that one question to the other host."""
    asked: list[str] = []

    def ask(host: str) -> str:
        asked.append(host)
        if host == HARVARD:
            raise ConnectionError("refused")
        return "rows"

    assert call_service(SIMBAD, ask) == "rows"
    assert call_service(SIMBAD, ask) == "rows"
    assert asked == [HARVARD, CDS, HARVARD, CDS]


def test_a_paused_host_is_skipped_and_the_other_is_used() -> None:
    """With Harvard paused, the question goes straight to Strasbourg."""
    host_state.record_failure(
        HARVARD,
        error_text="x",
        immediate=True,
        retry_after_seconds=300.0,
        failures_before_backoff=2,
        backoff_base_seconds=60.0,
        backoff_cap_seconds=900.0,
    )
    asked: list[str] = []

    call_service(SIMBAD, lambda host: asked.append(host) or "ok")

    assert asked == [CDS]


# --- Missing endpoint -------------------------------------------------------


@pytest.mark.parametrize("status", [404, 410])
def test_a_missing_endpoint_fails_over_pauses_the_host_and_is_remembered(status: int) -> None:
    """A 404 or 410 on the first host fails over and pauses that host."""
    asked: list[str] = []

    def ask(host: str) -> str:
        asked.append(host)
        if host == HARVARD:
            raise _http_error(status)
        return "rows"

    assert call_service(SIMBAD, ask) == "rows"
    assert host_state.pause_remaining(HARVARD) > 0  # paused after the first failure
    assert call_service(SIMBAD, ask) == "rows"

    assert asked == [HARVARD, CDS, CDS]  # the host that answered is asked first next time


def test_a_missing_endpoint_on_every_host_raises_the_error_of_an_unreachable_service(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Both hosts answering 404 give the error of an unreachable service."""
    with caplog.at_level("WARNING"), pytest.raises(requests.exceptions.HTTPError):
        call_service(SIMBAD, lambda host: (_ for _ in ()).throw(_http_error(404)))

    assert all(host_state.pause_remaining(host) > 0 for host in SIMBAD.hosts)
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    with pytest.raises(ServicePausedError):
        call_service(SIMBAD, lambda host: "ok")


def test_a_not_found_answer_for_one_object_is_not_an_outage() -> None:
    """A 404 for one object is read as "none": no failover, no pause."""
    asked: list[str] = []

    def ask(host: str) -> str:
        asked.append(host)
        raise _http_error(404)

    for _ in range(3):
        with pytest.raises(requests.exceptions.HTTPError):
            call_service(SIMBAD, ask, not_found_is_answer=True)

    assert asked == [HARVARD] * 3
    assert all(host_state.pause_remaining(host) == 0 for host in SIMBAD.hosts)


def test_404_and_410_are_classified_as_a_missing_endpoint() -> None:
    """The classifier tells a missing endpoint from a bad reply."""
    assert classify_failure(_http_error(404)).kind is FailureKind.ENDPOINT_MISSING
    assert classify_failure(_http_error(410)).kind is FailureKind.ENDPOINT_MISSING
    assert classify_failure(_http_error(404)).host_trouble
    assert classify_failure(_http_error(400)).kind is FailureKind.OTHER


# --- Classification ---------------------------------------------------------


def test_failures_are_classified_from_the_error_and_its_causes() -> None:
    """Status codes, timeouts and refusals are told apart through causes."""
    assert classify_failure(_http_error(429, "30")).kind is FailureKind.RATE_LIMITED
    assert classify_failure(_http_error(429, "30")).retry_after_seconds == pytest.approx(30.0)
    assert classify_failure(_http_error(503)).kind is FailureKind.BUSY
    assert classify_failure(_http_error(502)).kind is FailureKind.SERVER_ERROR
    assert classify_failure(requests.exceptions.ReadTimeout("slow")).kind is FailureKind.TIMEOUT
    assert classify_failure(requests.exceptions.ConnectionError("refused")).kind is FailureKind.CONNECTION
    assert classify_failure(ValueError("bad")).kind is FailureKind.OTHER
    wrapped = OSError("wrapped")
    wrapped.__cause__ = requests.exceptions.ConnectTimeout("no connect")
    assert classify_failure(wrapped).kind is FailureKind.TIMEOUT
    assert classify_failure(requests.exceptions.HTTPError("Error 503: busy")).kind is FailureKind.BUSY


def test_retry_after_reads_seconds_and_dates() -> None:
    """The header may be a number of seconds or an HTTP date."""
    assert parse_retry_after("90") == pytest.approx(90.0)
    assert parse_retry_after(None) is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", now=1445412480.0 - 30) == pytest.approx(30.0)
    assert parse_retry_after("soon") is None


# --- Stored answers and counters --------------------------------------------


def test_a_paused_service_gives_the_stored_answer_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    """During a pause, an old stored answer stands in and the log says so."""
    write_stored_answer("SIMBAD", "q", Table({"a": [1]}), "SIMBAD")
    host_state.record_failure(
        HARVARD,
        error_text="503",
        immediate=True,
        retry_after_seconds=600.0,
        failures_before_backoff=2,
        backoff_base_seconds=60.0,
        backoff_cap_seconds=900.0,
    )
    host_state.record_failure(
        CDS,
        error_text="503",
        immediate=True,
        retry_after_seconds=600.0,
        failures_before_backoff=2,
        backoff_base_seconds=60.0,
        backoff_cap_seconds=900.0,
    )

    with catalog_cache.catalog_use_scope(refresh=True) as log:
        table = catalog_cache.answer_through_cache(
            "SIMBAD", "q", 180, lambda: call_service(SIMBAD, lambda host: Table({"a": [2]}))
        )

    assert table is not None
    assert list(table["a"]) == [1]
    assert log.count("stale") == 1
    assert log.requests_sent() == 0
    assert log.requests_skipped("SIMBAD") == 2
    assert log.pause_seconds("SIMBAD") == pytest.approx(600.0, abs=2.0)
    assert any("SIMBAD was paused" in sentence for sentence in log.warnings())
    assert "SIMBAD paused 10 min" in log.summary()


def test_counters_count_live_stored_and_waits() -> None:
    """A scope lists the requests sent, the stored answers and the waits."""
    with catalog_cache.catalog_use_scope() as log:
        for index in range(3):
            catalog_cache.answer_through_cache(
                "SIMBAD", f"k{index}", 180, lambda: call_service(SIMBAD, lambda host: Table({"a": [1]}))
            )
        catalog_cache.answer_through_cache("SIMBAD", "k0", 180, lambda: Table({"a": [9]}))

    assert log.count("live") == 3
    assert log.count("stored") == 1
    assert log.requests_sent("SIMBAD") == 3
    assert "3 live, 1 stored" in log.summary()


def test_identical_requests_at_once_share_one_call() -> None:
    """Two threads asking the same question make one request."""
    calls: list[int] = []
    release = threading.Event()
    started = threading.Event()

    def slow() -> str:
        calls.append(1)
        started.set()
        release.wait(timeout=5)
        return "answer"

    results: list[str] = []
    first = threading.Thread(target=lambda: results.append(merge_identical_requests("k", slow)))
    first.start()
    started.wait(timeout=5)
    second = threading.Thread(target=lambda: results.append(merge_identical_requests("k", slow)))
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert results == ["answer", "answer"]
    assert len(calls) == 1


def test_an_error_reaches_every_waiting_thread() -> None:
    """The threads that waited get the leader's error."""
    release = threading.Event()
    started = threading.Event()

    def failing() -> str:
        started.set()
        release.wait(timeout=5)
        raise ExternalServiceError("down")

    errors: list[BaseException] = []

    def run() -> None:
        try:
            merge_identical_requests("e", failing)
        except ExternalServiceError as error:
            errors.append(error)

    first = threading.Thread(target=run)
    first.start()
    started.wait(timeout=5)
    second = threading.Thread(target=run)
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert len(errors) == 2


# --- Gaia archive replies that are not tables -------------------------------


class _JobRaising:
    """A stand-in for astroquery's Gaia job whose reply cannot be read."""

    def __init__(self, error: Exception) -> None:
        """Keep the error reading the reply raises.

        Parameters
        ----------
        error : `Exception`
            The error to raise from `get_results`.
        """
        self._error = error

    def get_results(self) -> Table:
        """Raise the stored error, as astroquery does on a bad reply."""
        raise self._error


def _use_gaia_stand_in(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Put a stand-in ``astroquery.gaia`` module in place for one test.

    The test changes a module of its own rather than the shared ``Gaia``
    object, which other tests may have replaced with a mock: undoing a
    patch on that mock would remove ``launch_job`` from it for later tests.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The test's patcher, which puts the real module back afterwards.
    error : `Exception`
        The error reading the reply raises.
    """
    gaia = types.SimpleNamespace(
        launch_job=lambda *_args, **_kwargs: _JobRaising(error),
        launch_job_async=lambda *_args, **_kwargs: _JobRaising(error),
    )
    monkeypatch.setitem(sys.modules, "astroquery.gaia", types.SimpleNamespace(Gaia=gaia))


@pytest.mark.parametrize(
    "parse_error",
    ["1:0: syntax error", "1:0: no element found", "None:2:0: E19: File does not appear to be a VOTABLE"],
)
def test_a_gaia_web_page_reply_is_reported_as_the_archive_being_down(
    monkeypatch: pytest.MonkeyPatch, parse_error: str
) -> None:
    """A web page in place of a VOTable gives a clear service error."""
    from astrometricslib._internal.drivers.outside_services import clients

    _use_gaia_stand_in(monkeypatch, ValueError(parse_error))
    with pytest.raises(ExternalServiceError, match="answered with a web page instead of data"):
        clients.gaia_archive_query("SELECT TOP 1 * FROM gaiadr3.gaia_source")


def test_any_other_gaia_value_error_is_raised_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """A value error that is not an unreadable reply keeps its own type."""
    from astrometricslib._internal.drivers.outside_services import clients

    _use_gaia_stand_in(monkeypatch, ValueError("bad column name"))
    with pytest.raises(ValueError, match="bad column name"):
        clients.gaia_archive_query("SELECT TOP 1 * FROM gaiadr3.gaia_source")


def test_a_hung_gaia_query_with_a_deadline_pauses_the_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """A query that hits its deadline pauses the archive.

    The deadline is kept inside the gateway call, so the gateway sees the
    timeout. A deadline kept outside it would let every later query wait the
    full time again.
    """
    import threading

    from astrometricslib._internal.drivers.outside_services import (
        ServicePausedError,
        ServiceTimeoutError,
        clients,
    )

    release = threading.Event()
    sent: list[str] = []

    def hung_launch_job(query: str, **_keywords: object) -> object:
        """Wait until the test lets go, as a stalled connection would.

        Returns
        -------
        job : `object`
            Never reached before the test ends.
        """
        sent.append(query)
        release.wait(5.0)
        return _JobRaising(ValueError("released"))

    gaia = types.SimpleNamespace(launch_job=hung_launch_job, launch_job_async=hung_launch_job)
    monkeypatch.setitem(sys.modules, "astroquery.gaia", types.SimpleNamespace(Gaia=gaia))
    try:
        with pytest.raises(ServiceTimeoutError):
            clients.gaia_archive_query("SELECT 1", deadline_seconds=0.2)
        with pytest.raises(ServicePausedError):
            clients.gaia_archive_query("SELECT 2", deadline_seconds=0.2)
    finally:
        release.set()
    assert sent == ["SELECT 1"]


def test_a_hung_xp_download_does_not_pause_the_archive_query_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Gaia XP timeout pauses only the XP endpoint, not TAP queries.

    The XP download and the TAP query live on one machine, but they are
    separate endpoints. The reddening query, which sets spectral types, must
    still be sent after an optional XP check hangs, and XP itself must stay
    paused after that one failure.
    """
    import dataclasses
    import threading

    from astrometricslib._internal.drivers.outside_services import (
        ESA_GAIA,
        GAIA_XP,
        ServicePausedError,
        ServiceTimeoutError,
        clients,
    )

    release = threading.Event()
    xp_requests: list[object] = []
    queries: list[str] = []

    def hung_load_data(**keywords: object) -> object:
        """Wait until the test lets go, as a stalled download would.

        Returns
        -------
        files : `dict`
            An empty reply, reached only after the test ends.
        """
        xp_requests.append(keywords["ids"])
        release.wait(5.0)
        return {}

    def launch_job(query: str, **_keywords: object) -> object:
        """Answer a TAP query at once.

        Returns
        -------
        job : `object`
            A job whose results are an empty table.
        """
        queries.append(query)
        return types.SimpleNamespace(get_results=Table)

    gaia = types.SimpleNamespace(load_data=hung_load_data, launch_job=launch_job, launch_job_async=launch_job)
    monkeypatch.setitem(sys.modules, "astroquery.gaia", types.SimpleNamespace(Gaia=gaia))
    monkeypatch.setattr(clients, "GAIA_XP", dataclasses.replace(GAIA_XP, timeout_seconds=0.2))
    try:
        with pytest.raises(ServiceTimeoutError):
            clients.gaia_archive_load_data(ids=[1])
        with pytest.raises(ServicePausedError):
            clients.gaia_archive_load_data(ids=[2])
        clients.gaia_archive_query("SELECT 1")
    finally:
        release.set()
    assert xp_requests == [[1]]
    assert queries == ["SELECT 1"]
    assert host_state.pause_remaining(ESA_GAIA.hosts[0]) == 0


# --- Time budget -------------------------------------------------------------


def test_a_spent_budget_sends_nothing_and_pauses_no_host(caplog: pytest.LogCaptureFixture) -> None:
    """With the run's SIMBAD time spent, a question is refused before any host.

    The refusal is the run's own limit, not trouble with a server, so no host
    is paused for it, and one warning says so.
    """
    asked: list[str] = []

    def ask(host: str) -> str:
        """Record the host and answer.

        Returns
        -------
        answer : `str`
            Always ``"ok"``.
        """
        asked.append(host)
        return "ok"

    with gateway.service_time_budget(SIMBAD, 0.0), pytest.raises(ServiceBudgetSpentError):
        call_service(SIMBAD, ask)

    assert asked == []
    assert host_state.pause_remaining(HARVARD) == 0
    assert host_state.pause_remaining(CDS) == 0
    assert any("used up the 0 s" in record.getMessage() for record in caplog.records)


def test_each_try_is_taken_off_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """A try that takes 40 s of a 60 s budget leaves 20 s; a second spends it.

    The third question is then refused without being sent.
    """
    now = [0.0]
    monkeypatch.setattr(gateway, "_clock", lambda: now[0])
    asked: list[str] = []

    def slow_ask(host: str) -> str:
        """Take 40 s of the fake clock and answer.

        Returns
        -------
        answer : `str`
            Always ``"ok"``.
        """
        asked.append(host)
        now[0] += 40.0
        return "ok"

    with gateway.service_time_budget(SIMBAD, 60.0):
        assert call_service(SIMBAD, slow_ask) == "ok"
        assert gateway.budget_seconds_left(SIMBAD) == pytest.approx(20.0)
        assert call_service(SIMBAD, slow_ask) == "ok"
        with pytest.raises(ServiceBudgetSpentError):
            call_service(SIMBAD, slow_ask)

    assert len(asked) == 2
    assert gateway.budget_seconds_left(SIMBAD) is None


def test_a_budget_inside_another_shares_its_time() -> None:
    """A step that opens its own budget inside a run uses the run's time."""
    with gateway.service_time_budget(SIMBAD, 5.0):
        with gateway.service_time_budget(SIMBAD, 500.0):
            assert gateway.budget_seconds_left(SIMBAD) == pytest.approx(5.0)
        assert gateway.budget_seconds_left(SIMBAD) == pytest.approx(5.0)


def test_a_request_may_wait_no_longer_than_the_budget_left() -> None:
    """A request's time limit is cut to the budget left, and only then."""
    limits: list[float] = []
    with gateway.service_time_budget(SIMBAD, 12.0):
        gateway.run_within_budget(SIMBAD, 90.0, limits.append)
    gateway.run_within_budget(SIMBAD, 90.0, limits.append)

    assert limits[0] == pytest.approx(12.0, abs=0.5)
    assert limits[1] == pytest.approx(90.0)


def test_a_hung_request_is_stopped_when_the_budget_runs_out() -> None:
    """A request that hangs past the budget left is given up, with no pause.

    The budget, not the server, ended it, so neither host is paused and the
    other host is not asked.
    """
    release = threading.Event()
    asked: list[str] = []

    def hang(host: str) -> str:
        """Wait for the test to finish, within the budget.

        Returns
        -------
        answer : `str`
            Never returned in time.
        """
        asked.append(host)
        return gateway.run_within_budget(SIMBAD, 30.0, lambda _limit: release.wait(5.0) and "late")

    try:
        with gateway.service_time_budget(SIMBAD, 0.2), pytest.raises(ServiceBudgetSpentError):
            call_service(SIMBAD, hang)
    finally:
        release.set()

    assert asked == [HARVARD]
    assert host_state.pause_remaining(HARVARD) == 0


class _RecordingVizier:
    """A stand-in for astroquery's ``Vizier`` that records each request.

    Attributes
    ----------
    timeouts : `list` [`float`]
        The time limit each client was built with, one per request.
    """

    timeouts: ClassVar[list[float]] = []

    def __init__(self, **options: Any) -> None:
        """Record the time limit the client was given.

        Parameters
        ----------
        **options : `Any`
            The client options; only ``timeout`` is kept.
        """
        _RecordingVizier.timeouts.append(float(options["timeout"]))

    def query_region(self, *_args: Any, **_kwargs: Any) -> list:
        """Answer with no tables, as for an empty part of the sky.

        Returns
        -------
        tables : `list`
            Empty.
        """
        return []


def _ask_vizier_once() -> Any:
    """Ask the VizieR client for one VSX circle with a 120 s limit.

    Returns
    -------
    results : `list`
        The stand-in's empty answer.
    """
    from astropy.coordinates import SkyCoord

    from astrometricslib._internal.drivers.outside_services import clients

    return clients.vizier_query_region(
        SkyCoord(10.0, 20.0, unit="deg"),
        0.5,
        catalog="B/vsx/vsx",
        columns=["Name"],
        column_filters=None,
        row_limit=100,
        timeout_seconds=120.0,
    )


def test_a_vizier_request_is_cut_to_the_vizier_budget_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """In a run's VizieR budget, a request's limit is cut to what is left.

    Outside any budget the request keeps its usual limit.
    """
    _RecordingVizier.timeouts = []
    monkeypatch.setitem(sys.modules, "astroquery.vizier", types.SimpleNamespace(Vizier=_RecordingVizier))

    with gateway.service_time_budget(VIZIER, 60.0):
        _ask_vizier_once()
    _ask_vizier_once()

    assert _RecordingVizier.timeouts[0] == pytest.approx(60.0, abs=0.5)
    assert _RecordingVizier.timeouts[1] == pytest.approx(120.0)


def test_a_spent_vizier_budget_sends_no_vizier_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the run's VizieR time spent, no VizieR client is built or asked.

    The refusal is the run's own limit: no VizieR host is paused for it.
    """
    _RecordingVizier.timeouts = []
    monkeypatch.setitem(sys.modules, "astroquery.vizier", types.SimpleNamespace(Vizier=_RecordingVizier))

    with gateway.service_time_budget(VIZIER, 0.0), pytest.raises(ServiceBudgetSpentError):
        _ask_vizier_once()

    assert _RecordingVizier.timeouts == []
    assert all(host_state.pause_remaining(host) == 0 for host in VIZIER.hosts)
