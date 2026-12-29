"""Purpose: Tests for `LibraryCallService` and the ``library:call`` RPC method.

Description: The service runs a script's call on the backend's library
objects. The first tests use small stand-in library objects (their classes
claim to live in a library ``api`` package, which is what makes them sub-API
objects) to check argument conversion, background jobs, change announcements
and refusals. The last tests send ``library:call`` through ``/api/rpc`` to the
backend's real objects: a read works, private and blocked paths are refused
with the right error, and the backend's devices stay open.
"""

import asyncio
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError, PermissionDeniedError
from astrometricslib.jobs import background_job
from backend.container import Container
from backend.services.infrastructure.library_call_service import LibraryCallService

API_MODULE = "astrometricslib.api.stand_in"


class Settings(BaseModel):
    """A small input model a script sends as a dictionary."""

    name: str
    count: int = 1


class StandInSubApi:
    """A sub-API stand-in with one method of each kind a script may call."""

    def add(self, first: int, second: int = 1) -> int:
        """Add two numbers.

        Returns
        -------
        total : `int`
            The sum.
        """
        return first + second

    def get_value(self) -> str:
        """Read something; a read announces no change.

        Returns
        -------
        value : `str`
            A fixed text.
        """
        return "value"

    def describe(self, settings: Settings) -> str:
        """Give back what the model held.

        Returns
        -------
        text : `str`
            The model's fields as text, which shows it was built.
        """
        assert isinstance(settings, Settings)
        return f"{settings.name}:{settings.count}"

    def name_of(self, target: Target) -> str:
        """Give the id of a target.

        Returns
        -------
        target_id : `str`
            The target's id.
        """
        assert isinstance(target, Target)
        return target.id

    def lengths(self, value: list[int] | None = None) -> int:
        """Count a list.

        Returns
        -------
        count : `int`
            The list's length.
        """
        return len(value or [])

    @background_job("diagnostics", grace_period_seconds=0.05)
    def slow_marked(self, seconds: float) -> str:
        """Run slowly; marked as a background job.

        Returns
        -------
        text : `str`
            ``"slow done"``.
        """
        time.sleep(seconds)
        return "slow done"

    async def asynchronous(self) -> str:
        """Run as a coroutine.

        Returns
        -------
        text : `str`
            ``"async done"``.
        """
        await asyncio.sleep(0)
        return "async done"

    def close(self) -> None:
        """Pretend to close a device; scripts may not call it.

        Raises
        ------
        AssertionError
            Always: a blocked method must never run.
        """
        raise AssertionError("A blocked method must never run.")

    def _private(self) -> None:
        """Never reachable."""


class StandInProcessing:
    """A stand-in for the pipelines, whose calls always run as jobs."""

    def run(self, seconds: float = 0.0) -> str:
        """Run a pipeline.

        Returns
        -------
        text : `str`
            ``"pipeline done"``.
        """
        time.sleep(seconds)
        return "pipeline done"


class StandInLibrary:
    """A stand-in for `Astrometrics` or `Wayfinder` holding sub-API objects."""

    def __init__(self) -> None:
        """Build the sub-APIs."""
        self.tools = StandInSubApi()
        self.processing = StandInProcessing()
        self.plain_data = {"not": "a sub-API"}


StandInSubApi.__module__ = API_MODULE
StandInProcessing.__module__ = API_MODULE


class FakeTargets:
    """Looks up targets by id for the subject resolver."""

    def get(self, target_id: str) -> Target | None:
        """Find a target.

        Returns
        -------
        target : `Target` or `None`
            A target for ``"M 13"``, else `None`.
        """
        return Target(id="M 13", name="M 13") if target_id == "M 13" else None


class FakeAstrometrics(StandInLibrary):
    """The stand-in library with the one lookup the resolver uses."""

    def __init__(self) -> None:
        """Build the sub-APIs and the target lookup."""
        super().__init__()
        self.targets = FakeTargets()
        self.stars = FakeTargets()


@pytest.fixture
def announced() -> list[tuple[str, str]]:
    """Collect what the service tells the app.

    Returns
    -------
    announcements : `list` [`tuple` [`str`, `str`]]
        The ``(domain, reason)`` of each announcement.
    """
    return []


@pytest.fixture
def service(announced: list[tuple[str, str]]) -> LibraryCallService:
    """Build a service over the stand-in libraries.

    Parameters
    ----------
    announced : `list`
        Where the service's announcements go.

    Returns
    -------
    service : `LibraryCallService`
        The service under test.
    """
    return LibraryCallService(
        FakeAstrometrics(),
        StandInLibrary(),
        announce=lambda domain, reason: announced.append((domain, reason)),
    )


def test_a_call_runs_with_positional_and_keyword_arguments(service: LibraryCallService) -> None:
    """Arguments reach the method in both forms."""
    assert service.call("astrometrics", "tools.add", [2], {"second": 5}) == 7
    assert service.call("wayfinder", "tools.add", [2]) == 3


def test_a_model_sent_as_a_dictionary_becomes_the_model(service: LibraryCallService) -> None:
    """The argument is checked against the type hint."""
    assert service.call("astrometrics", "tools.describe", [{"name": "a", "count": 3}]) == "a:3"
    with pytest.raises(InvalidArgumentError, match="settings"):
        service.call("astrometrics", "tools.describe", [{"count": "many"}])


def test_a_target_sent_as_an_id_is_looked_up(service: LibraryCallService) -> None:
    """An id for a `Target` parameter becomes the stored target."""
    assert service.call("astrometrics", "tools.name_of", ["M 13"]) == "M 13"
    with pytest.raises(NotFoundError):
        service.call("astrometrics", "tools.name_of", ["M 99"])


def test_an_argument_that_does_not_fit_is_refused(service: LibraryCallService) -> None:
    """A wrong count of arguments or a wrong type is an invalid argument."""
    with pytest.raises(InvalidArgumentError):
        service.call("astrometrics", "tools.add", [])
    with pytest.raises(InvalidArgumentError):
        service.call("astrometrics", "tools.add", ["text"])
    with pytest.raises(InvalidArgumentError):
        service.call("astrometrics", "tools.add", [1], {"nothing": 1})
    assert service.call("astrometrics", "tools.lengths", [None]) == 0


def test_a_coroutine_method_runs(service: LibraryCallService) -> None:
    """A method that is a coroutine is run to its end."""
    assert service.call("astrometrics", "tools.asynchronous") == "async done"


def test_an_unknown_library_is_refused(service: LibraryCallService) -> None:
    """Only ``astrometrics`` and ``wayfinder`` are libraries."""
    with pytest.raises(InvalidArgumentError, match="library"):
        service.call("config", "tools.add", [1])


@pytest.mark.parametrize(
    "path",
    [
        "tools._private",
        "_roots",
        "plain_data",
        "plain_data.get",
        "tools.add.__call__",
        "tools",
        "tools.__init__",
    ],
)
def test_a_path_that_is_not_public_is_refused_before_it_runs(service: LibraryCallService, path: str) -> None:
    """Private, data and dunder paths raise an invalid-argument error."""
    with pytest.raises(InvalidArgumentError):
        service.call("astrometrics", path)


def test_a_blocked_method_is_refused_and_never_runs(service: LibraryCallService) -> None:
    """``close`` is a permission error, and its body never runs."""
    with pytest.raises(PermissionDeniedError, match="blocked"):
        service.call("wayfinder", "tools.close")


def test_a_slow_call_answers_with_its_job_and_the_right_grace_period(
    service: LibraryCallService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marked method and a pipeline call wait their own grace period."""
    waits: list[float] = []

    def fake_background(work: Any, *, grace_period_seconds: float, **_: Any) -> dict[str, Any]:
        """Record the wait and answer as a job that has not ended.

        Returns
        -------
        reply : `dict`
            A running job.
        """
        waits.append(grace_period_seconds)
        return {"status": "running", "job_id": "job-1"}

    monkeypatch.setattr(
        "backend.services.infrastructure.library_call_service.run_as_background_job", fake_background
    )
    assert service.call("astrometrics", "tools.slow_marked", [0.4]) == {
        "status": "running",
        "job_id": "job-1",
    }
    assert service.call("astrometrics", "processing.run") == {"status": "running", "job_id": "job-1"}
    assert waits == [0.05, 5.0]


def test_a_marked_quick_call_answers_with_its_result(service: LibraryCallService) -> None:
    """A marked method that ends within its grace period gives its result."""
    reply = service.call("astrometrics", "tools.slow_marked", [0.0])
    assert reply["status"] == "completed"
    assert reply["result"] == "slow done"


def test_a_pipeline_call_runs_as_a_background_job(service: LibraryCallService) -> None:
    """Every call under ``processing`` is a background job, marked or not."""
    reply = service.call("astrometrics", "processing.run", [], {"seconds": 0.0})
    assert reply["status"] == "completed"
    assert reply["result"] == "pipeline done"


def test_only_a_call_that_may_change_data_is_announced(
    service: LibraryCallService, announced: list[tuple[str, str]]
) -> None:
    """A read tells the app nothing; another call tells it to read again."""
    service.call("astrometrics", "tools.get_value")
    assert announced == []
    service.call("astrometrics", "tools.add", [1])
    assert announced == [("jobs", "library:call tools.add")]


def test_the_rpc_method_is_declared_and_runs_a_read(
    client: TestClient, initialized_container: Container
) -> None:
    """``library:call`` over ``/api/rpc`` reads the backend's library."""
    reply = client.post(
        "/api/rpc",
        json={
            "jsonrpc": "2.0",
            "method": "library:call",
            "params": {"library": "astrometrics", "path": "jobs.query", "kwargs": {"limit": 1}},
            "id": 1,
        },
    ).json()
    assert reply["result"]["status"] == "success"


def _rpc_error(client: TestClient, library: str, path: str) -> dict[str, Any]:
    """Send a ``library:call`` that must fail and give the error record.

    Parameters
    ----------
    client : `TestClient`
        The test client with the session token.
    library : `str`
        The library name to send.
    path : `str`
        The path to send.

    Returns
    -------
    error : `dict`
        The reply's ``error`` record.
    """
    reply = client.post(
        "/api/rpc",
        json={
            "jsonrpc": "2.0",
            "method": "library:call",
            "params": {"library": library, "path": path},
            "id": 1,
        },
    ).json()
    return reply["error"]


@pytest.mark.parametrize(
    "path",
    ["_catalog_access", "targets._resolve", "targets.__class__", "config.get_logs_path", "targets"],
)
def test_a_private_or_non_callable_path_is_refused_through_rpc(client: TestClient, path: str) -> None:
    """Over RPC, a non-public path gives ``invalid_argument``."""
    assert _rpc_error(client, "astrometrics", path)["data"]["code"] == "invalid_argument"


def test_a_wayfinder_private_path_is_refused_through_rpc(client: TestClient) -> None:
    """The Wayfinder's driver and its internal calls are not reachable."""
    for path in ("observatory._driver", "_internal.predict_sky_rate", "observatory._context.close"):
        assert _rpc_error(client, "wayfinder", path)["data"]["code"] == "invalid_argument"


def test_closing_the_backends_devices_is_refused_through_rpc(
    client: TestClient, initialized_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``close`` is ``permission_denied`` and does not run."""
    closed: list[bool] = []
    monkeypatch.setattr(type(initialized_container.wayfinder), "close", lambda self: closed.append(True))
    assert _rpc_error(client, "wayfinder", "close")["data"]["code"] == "permission_denied"
    assert closed == []


def test_a_scripts_write_of_the_plan_is_told_to_the_apps() -> None:
    """Planner writes and a start; a read, and other calls, are not."""
    told: list[str] = []
    service = LibraryCallService(object(), object(), on_plan_write=lambda: told.append("plan"))

    for library, path in (
        ("wayfinder", "planner.schedules.update"),
        ("wayfinder", "planner.observations.create"),
        ("wayfinder", "observatory.start"),
        ("wayfinder", "planner.schedules.get"),
        ("wayfinder", "observatory.stop"),
        ("astrometrics", "targets.create"),
    ):
        service._announce_if_changed(library, path)

    assert told == ["plan"] * 3
