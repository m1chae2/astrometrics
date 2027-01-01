"""Purpose: The one gate every request to an outside service passes through.

Description: `call_service` runs one question to a named service
(`services.SERVICES`) under the rules that protect other people's servers and
this program's own run time:

1. A launch that sends nothing off the computer refuses at once.
2. A service that failed earlier in this run is not asked
   (`ServiceSilencedError`, no network use); the run goes on with what is
   stored (see ``catalog_cache`` and `foundation.service_run`).
3. One host is asked: for SIMBAD and VizieR the ``[Catalogs]`` preferred one
   (Harvard by default). The other server is the same service, so it is not
   a second try. A host that asked to be left alone is skipped
   (`ServicePausedError`).
4. The host's rate limit is applied, across all processes (``host_state``).
5. The question is asked once. Any failure (a timeout, a refused connection,
   an error, a redirect loop, "too busy", an unreadable reply) makes the
   service silent for the rest of the run. A 429, or a ``Retry-After``
   header, also pauses the host for every process for the time it names. A
   call that asks for one object or file may say a 404 is an ordinary "not
   found" (``not_found_is_answer``); then nothing is silenced. A download
   the user started is not silenced either (see `OutsideService`).
6. A run may give a service a total time budget (`service_time_budget`).
   Every request to that service inside the ``with`` block draws on it: the
   time of each try and its rate-limit wait are taken off what is left, and
   a request may wait no longer than what is left (`run_within_budget`).
   Once it is spent, `ServiceBudgetSpentError` is raised with no network
   use, and the service is not silenced for it.

Everything is also counted as a `ServiceEvent`. A job that opens
`catalog_use_scope` can then say "12 live, 340 stored".
`merge_identical_requests` makes two threads that ask the same question at the
same time share one request.
"""

import contextlib
import contextvars
import logging
import queue
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from typing import Any, TypeVar

from astrometricslib._internal.drivers.outside_services import host_state
from astrometricslib._internal.drivers.outside_services.failures import (
    Failure,
    FailureKind,
    ServiceBudgetSpentError,
    ServicePausedError,
    ServiceSilencedError,
    ServiceTimeoutError,
    classify_failure,
    treat_missing_as_answer,
)
from astrometricslib._internal.drivers.outside_services.services import (
    RATE_LIMIT_PAUSE_SECONDS,
    RETRY_AFTER_CAP_SECONDS,
    SERVICES,
    OutsideService,
)
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.foundation.offline import OfflineModeError, require_online
from astrometricslib.foundation.service_run import silent_services
from astrometricslib.utilities.exceptions import ONLINE_QUERY_ERRORS

logger = logging.getLogger(__name__)

T = TypeVar("T")

# The errors a request may raise that the gateway records and sorts.
_REQUEST_ERRORS = (ExternalServiceError, RuntimeError, ValueError, KeyError, *ONLINE_QUERY_ERRORS)

# The wait function. Tests replace it so no test sleeps.
_sleep: Callable[[float], None] = time.sleep

# The clock the time budgets are measured with. Tests replace it.
_clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class ServiceEvent:
    """One thing the gateway did for a run's counters.

    Attributes
    ----------
    service, host : `str`
        Where it happened.
    kind : `str`
        ``"live"`` (a request was sent), ``"failed"`` (it failed),
        ``"skipped"`` (a host or service was not asked because it was paused or
        the launch is offline), ``"paused"`` (a pause started) or ``"waited"``
        (the rate limit made the caller wait).
    seconds : `float`
        The pause started, the pause still left (for ``"skipped"``) or the
        wait; 0 otherwise.
    """

    service: str
    host: str
    kind: str
    seconds: float = 0.0


_event_sink: contextvars.ContextVar[list[ServiceEvent] | None] = contextvars.ContextVar(
    "outside_service_events", default=None
)


@contextlib.contextmanager
def record_service_events(events: list[ServiceEvent]) -> Generator[None]:
    """Collect the gateway's events inside a ``with`` block.

    Parameters
    ----------
    events : `list` [`ServiceEvent`]
        The list the events are appended to. Threads started from inside the
        block with a copied context append to it too.

    Yields
    ------
    None
    """
    token = _event_sink.set(events)
    try:
        yield
    finally:
        _event_sink.reset(token)


def _note(service: OutsideService, host: str, kind: str, seconds: float = 0.0) -> None:
    """Add one event to the open list, if there is one.

    Parameters
    ----------
    service : `OutsideService`
        The service.
    host, kind : `str`
        As in `ServiceEvent`.
    seconds : `float`, optional
        As in `ServiceEvent`.
    """
    sink = _event_sink.get()
    if sink is not None:
        sink.append(ServiceEvent(service.name, host, kind, seconds))


class _TimeBudget:
    """The time a run has left to spend on one service.

    Attributes
    ----------
    service : `str`
        The service's name.
    total_seconds : `float`
        The whole budget.
    seconds_left : `float`
        The time left. Zero or less means the budget is spent.
    """

    def __init__(self, service: str, seconds: float) -> None:
        """Start a budget with all its time left.

        Parameters
        ----------
        service : `str`
            The service's name.
        seconds : `float`
            The total time.
        """
        self.service = service
        self.total_seconds = float(seconds)
        self.seconds_left = float(seconds)
        self._warned = False
        self._lock = threading.Lock()

    def charge(self, seconds: float) -> None:
        """Take time off what is left.

        Parameters
        ----------
        seconds : `float`
            The time spent.
        """
        with self._lock:
            self.seconds_left -= max(0.0, seconds)

    def spend_all(self) -> None:
        """Mark the budget as spent."""
        with self._lock:
            self.seconds_left = 0.0

    def warn_once_spent(self) -> None:
        """Log one warning, the first time the budget is found spent."""
        with self._lock:
            if self._warned or self.seconds_left > 0:
                return
            self._warned = True
        logger.warning(
            "%s used up the %.0f s this run allows for it; nothing more is sent to it in this run.",
            self.service,
            self.total_seconds,
        )


_budgets: contextvars.ContextVar[tuple[_TimeBudget, ...]] = contextvars.ContextVar(
    "outside_service_budgets", default=()
)


def _budget_for(service: OutsideService) -> _TimeBudget | None:
    """Find the open time budget of a service.

    Returns
    -------
    budget : `_TimeBudget` or `None`
        The budget, or `None` when no ``with`` block opened one.
    """
    return next((budget for budget in _budgets.get() if budget.service == service.name), None)


@contextlib.contextmanager
def service_time_budget(service: OutsideService | str, seconds: float) -> Generator[None]:
    """Give a service a total time budget inside a ``with`` block.

    Every request to the service inside the block, from this thread or from
    threads started with a copy of its context, draws on one shared budget.
    A block opened inside another one for the same service shares the outer
    budget, so a step that opens its own block inside a run does not get
    fresh time.

    Parameters
    ----------
    service : `OutsideService` or `str`
        The service or its name.
    seconds : `float`
        The total time the requests may take.

    Yields
    ------
    None
    """
    service = SERVICES[service] if isinstance(service, str) else service
    if _budget_for(service) is not None:
        yield
        return
    token = _budgets.set((*_budgets.get(), _TimeBudget(service.name, seconds)))
    try:
        yield
    finally:
        _budgets.reset(token)


def budget_seconds_left(service: OutsideService | str) -> float | None:
    """Say how much of a service's open time budget is left.

    Parameters
    ----------
    service : `OutsideService` or `str`
        The service or its name.

    Returns
    -------
    seconds : `float` or `None`
        The time left (zero or less when spent), or `None` when no budget is
        open.
    """
    budget = _budget_for(SERVICES[service] if isinstance(service, str) else service)
    return None if budget is None else budget.seconds_left


def _check_budget(service: OutsideService) -> None:
    """Refuse a request when the service's time budget is spent.

    Raises
    ------
    ServiceBudgetSpentError
        If a budget is open and spent. Nothing was sent.
    """
    budget = _budget_for(service)
    if budget is not None and budget.seconds_left <= 0:
        budget.warn_once_spent()
        _note(service, service.hosts[0], "skipped")
        raise ServiceBudgetSpentError(
            f"{service.name} used up the time this run allows for it; nothing more was sent."
        )


def run_within_budget[T](
    service: OutsideService | str, usual_seconds: float, work: Callable[[float], T]
) -> T:
    """Run one request with a time limit cut to the service's budget.

    With no budget open, `work` is given `usual_seconds` and runs as it is.
    With one open, the limit is the smaller of `usual_seconds` and what is
    left, and the request is stopped at that limit even when the client's
    own timeouts would let it run longer.

    Parameters
    ----------
    service : `OutsideService` or `str`
        The service or its name.
    usual_seconds : `float`
        The request's usual time limit.
    work : `Callable` [[`float`], `object`]
        Sends the request with the time limit it is given.

    Returns
    -------
    answer : `object`
        What `work` returned.

    Raises
    ------
    ServiceBudgetSpentError
        If the budget is spent, or ran out while the request was waiting.
    ServiceTimeoutError
        If the request took its usual time limit.
    """
    service = SERVICES[service] if isinstance(service, str) else service
    budget = _budget_for(service)
    if budget is None:
        return work(usual_seconds)
    _check_budget(service)
    limit = min(usual_seconds, budget.seconds_left)
    try:
        return run_with_deadline(lambda: work(limit), limit)
    except ServiceTimeoutError:
        if limit >= usual_seconds:
            raise
        budget.spend_all()
        budget.warn_once_spent()
        raise ServiceBudgetSpentError(
            f"{service.name} did not answer within the {limit:.0f} s left of the time this run allows for it."
        ) from None


def _preferred_host(service: OutsideService) -> str:
    """Name the host the settings ask first.

    Returns
    -------
    host : `str`
        The ``[Catalogs]`` choice for SIMBAD and VizieR; the first host
        otherwise.
    """
    configuration = get_configuration()
    if service.name == "SIMBAD":
        return configuration.get_simbad_preferred_server()
    if service.name == "VizieR":
        return configuration.get_vizier_preferred_server()
    return service.hosts[0]


def service_is_silent(service: OutsideService | str) -> bool:
    """Say whether a service is not asked again in the current run.

    Parameters
    ----------
    service : `OutsideService` or `str`
        The service or its name.

    Returns
    -------
    silent : `bool`
        `True` when it failed earlier in this run; `False` outside a run.
    """
    name = service if isinstance(service, str) else service.name
    silent = silent_services()
    return silent is not None and name in silent


def _refuse_when_silent(service: OutsideService, host: str) -> None:
    """Refuse a request to a service that failed earlier in this run.

    Raises
    ------
    ServiceSilencedError
        If it did. Nothing was sent.
    """
    if service_is_silent(service):
        _note(service, host, "skipped")
        raise ServiceSilencedError(f"{service.name} failed earlier in this run; nothing more is sent to it.")


def _ask_host[T](service: OutsideService, host: str, ask: Callable[[str], T]) -> T:
    """Send one question to one host once, at the host's rate.

    Parameters
    ----------
    service : `OutsideService`
        The service.
    host : `str`
        The host to ask.
    ask : `Callable`
        Sends the question to the named host and returns the answer.

    Returns
    -------
    answer : `object`
        What `ask` returned.
    """
    budget = _budget_for(service)
    started = _clock()
    try:
        wait = host_state.reserve_slot(host, service.requests_per_second)
        if wait > 0:
            _note(service, host, "waited", wait)
            _sleep(wait)
            # Another thread of the run may have found the service failing.
            _refuse_when_silent(service, host)
        _note(service, host, "live")
        return ask(host)
    finally:
        # The try and its wait count against the run's time budget for the
        # service, when one is open.
        if budget is not None:
            budget.charge(_clock() - started)


def _record_failure(service: OutsideService, host: str, error: BaseException, failure: Failure) -> None:
    """Silence a service that failed, and pause a host that asked for it.

    One line is logged, when the service is silenced or its host paused.

    Parameters
    ----------
    service : `OutsideService`
        The service.
    host : `str`
        The host that failed.
    error : `BaseException`
        What it raised.
    failure : `Failure`
        The error's classification.
    """
    _note(service, host, "failed")
    silent = silent_services() if service.silent_after_failure else None
    consequence = ""
    if silent is not None:
        silent.add(service.name)
        consequence = " It is not asked again in this run."
    pause = failure.retry_after_seconds
    if pause is None and failure.kind is FailureKind.RATE_LIMITED:
        pause = RATE_LIMIT_PAUSE_SECONDS
    if pause:
        pause = min(pause, RETRY_AFTER_CAP_SECONDS)
        host_state.record_failure(host, error_text=str(error), pause_seconds=pause)
        _note(service, host, "paused", pause)
        consequence += f" The server asked to be left alone for {pause:.0f} s."
    logger.log(
        # With no run and no pause, the caller says what it could not get.
        logging.WARNING if consequence else logging.DEBUG,
        "%s host %s could not be used (%s): %s.%s",
        service.name,
        host,
        failure.kind.value,
        str(error).rstrip("."),
        consequence,
    )


def call_service[T](
    service: OutsideService | str, ask: Callable[[str], T], *, not_found_is_answer: bool = False
) -> T:
    """Ask an outside service one question under the gateway's rules.

    Parameters
    ----------
    service : `OutsideService` or `str`
        The service or its name.
    ask : `Callable` [[`str`], `object`]
        Sends the question to the host whose name it is given and returns the
        answer. It is called once.
    not_found_is_answer : `bool`, optional
        `True` when the call asks for one object or file, so an HTTP 404 or 410
        means "there is none" and not "this endpoint is gone". The error is
        raised and the service is not silenced.

    Returns
    -------
    answer : `object`
        What `ask` returned for the host that answered.

    Raises
    ------
    OfflineModeError
        If this launch sends nothing off the computer.
    ServiceSilencedError
        If the service failed earlier in this run. Nothing was sent.
    ServicePausedError
        If the host asked to be left alone. Nothing was sent.
    ServiceBudgetSpentError
        If the run's time budget for the service is spent (see
        `service_time_budget`).

    Notes
    -----
    What `ask` raises for a failed request is raised as it is.
    """
    service = SERVICES[service] if isinstance(service, str) else service
    try:
        require_online(service.name)
    except OfflineModeError:
        _note(service, service.hosts[0], "skipped")
        raise
    host = _preferred_host(service)
    _refuse_when_silent(service, host)
    remaining = host_state.pause_remaining(host)
    if remaining > 0:
        _note(service, host, "skipped", remaining)
        raise ServicePausedError(
            f"{service.name} asked to be left alone for {remaining:.0f} s more; nothing was sent."
        )
    _check_budget(service)
    try:
        answer = _ask_host(service, host, ask)
    except ServiceBudgetSpentError, ServiceSilencedError:
        # The run's own limits, not trouble with the host.
        raise
    except _REQUEST_ERRORS as error:
        failure = classify_failure(error)
        if not_found_is_answer:
            failure = treat_missing_as_answer(failure)
            if failure.kind is FailureKind.OTHER and failure.status in (404, 410):
                raise
        _record_failure(service, host, error, failure)
        raise
    host_state.record_success(host)
    return answer


_in_flight: dict[str, tuple[threading.Event, list[Any]]] = {}
_in_flight_lock = threading.Lock()


def merge_identical_requests[T](key: str, run: Callable[[], T]) -> T:
    """Let threads that ask the same question at once share one request.

    The first caller runs `run`; the others wait for it and get its answer, or
    its error. A question asked after the first has finished runs again.

    Parameters
    ----------
    key : `str`
        Names the question. Two callers with the same key must want the same
        answer.
    run : `Callable`
        Asks the question.

    Returns
    -------
    answer : `object`
        The shared answer.
    """
    with _in_flight_lock:
        entry = _in_flight.get(key)
        leader = entry is None
        if leader:
            entry = (threading.Event(), [])
            _in_flight[key] = entry
    done, outcome = entry  # type: ignore[misc]
    if not leader:
        done.wait()
        kind, value = outcome[0]
        if kind == "error":
            raise value
        return value
    try:
        outcome.append(("ok", run()))
    except BaseException as error:
        outcome.append(("error", error))
        raise
    finally:
        with _in_flight_lock:
            _in_flight.pop(key, None)
        done.set()
    return outcome[0][1]


def run_with_deadline[T](function: Callable[[], T], timeout_seconds: float) -> T:
    """Run a function on a helper thread and stop waiting after a deadline.

    A stalled connection cannot block the caller for ever. The thread is
    abandoned, not stopped, when the deadline passes. It runs in a copy of the
    caller's context, so it sees the caller's run state and event list.

    Parameters
    ----------
    function : `Callable`
        The work.
    timeout_seconds : `float`
        How long to wait.

    Returns
    -------
    result : `object`
        What the function returned.

    Raises
    ------
    ServiceTimeoutError
        If the function has not finished in time.
    """
    results: queue.Queue = queue.Queue(maxsize=1)

    def work() -> None:
        """Run the function and hand its result or error to the caller."""
        try:
            results.put((True, function()))
        except BaseException as error:
            logger.debug("The background request raised an error.", exc_info=True)
            results.put((False, error))

    threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()
    try:
        succeeded, payload = results.get(timeout=timeout_seconds)
    except queue.Empty:
        raise ServiceTimeoutError(f"Timed out after {timeout_seconds}s") from None
    if succeeded:
        return payload
    raise payload
