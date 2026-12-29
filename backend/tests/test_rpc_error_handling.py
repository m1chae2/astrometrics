"""Purpose: Tests for how the RPC layer reports errors and converts results.

Description: These tests cover these behaviors of the RPC layer:

* An unknown method name is reported as "Method not found", but a
  ``KeyError`` raised inside a service is not.
* ``serialize_rpc_result`` turns NumPy values into plain Python values
  instead of strings.
* An expected error is sent with its error record, and the request id tags
  the call's log lines.

The MCP server's RPC proxy is tested in ``mcp_servers/backend/test``.
"""

import json
import math

import numpy as np
import pytest

from astrometricslib.exceptions import (
    ConfigurationError,
    ConflictError,
    ExternalServiceError,
    HardwareError,
    InvalidArgumentError,
    NotFoundError,
)
from astrometricslib.foundation.logging import ContextFilter
from backend.routers import rpc_router
from backend.services.rpc_protocol import RPCMethodNotFoundError, RPCRequest, serialize_rpc_result
from wayfindinglib.drivers.unsafe_motion import UnsafeMotionError


def _body(response: object) -> dict:
    """Decode the JSON body of a FastAPI response.

    Parameters
    ----------
    response : `~fastapi.responses.JSONResponse`
        The response to decode.

    Returns
    -------
    body : `dict`
        The parsed JSON body.
    """
    return json.loads(response.body)


@pytest.fixture
def registered_methods(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Give the router an empty handler table that a test can fill.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Pytest's monkeypatch fixture.

    Returns
    -------
    handlers : `dict`
        The handler table the router now uses.
    """
    handlers: dict = {}
    monkeypatch.setattr(rpc_router.rpc_registry, "_handlers", handlers)
    return handlers


@pytest.mark.anyio
async def test_an_unknown_method_is_reported_as_not_found(registered_methods: dict) -> None:
    """Give a method with no handler error code -32601, with HTTP 200."""
    response = await rpc_router.handle_rpc(RPCRequest(method="nothing:here", id=1))
    assert response.status_code == 200
    error = _body(response)["error"]
    assert error["code"] == -32601
    assert error["data"]["code"] == "not_found"


@pytest.mark.anyio
async def test_execute_raises_the_dedicated_error_for_an_unknown_method(registered_methods: dict) -> None:
    """The registry raises `RPCMethodNotFoundError`, not a bare `KeyError`."""
    with pytest.raises(RPCMethodNotFoundError):
        await rpc_router.rpc_registry.execute("nothing:here", {})


@pytest.mark.anyio
async def test_a_stray_value_error_is_an_internal_error(registered_methods: dict) -> None:
    """A bare `ValueError` is a bug, so it is reported as internal."""

    def handler() -> None:
        """Raise the way third-party code does on a bad value.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("could not convert string to float: 'secret'")

    registered_methods["test:stray"] = handler
    response = await rpc_router.handle_rpc(RPCRequest(method="test:stray", id=5))
    error = _body(response)["error"]
    assert error["code"] == -32603
    assert error["data"]["code"] == "internal"
    assert "secret" not in error["message"]


@pytest.mark.anyio
async def test_a_key_error_inside_a_service_is_an_internal_error(registered_methods: dict) -> None:
    """Report a `KeyError` from a handler as an internal error."""

    def handler() -> None:
        """Raise the way a service does when it looks up a missing key.

        Raises
        ------
        KeyError
            Always.
        """
        raise KeyError("target")

    registered_methods["test:boom"] = handler
    response = await rpc_router.handle_rpc(RPCRequest(method="test:boom", id=2))
    assert response.status_code == 200
    error = _body(response)["error"]
    assert error["code"] == -32603
    assert error["data"]["code"] == "internal"
    assert "target" not in error["message"]
    assert error["data"]["request_id"] in error["message"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (np.int64(7), 7),
        (np.int32(-3), -3),
        (np.float32(1.5), 1.5),
        (np.bool_(True), True),
        (np.array([1, 2, 3]), [1, 2, 3]),
        (np.array([[1.0, 2.0], [3.0, 4.0]]), [[1.0, 2.0], [3.0, 4.0]]),
    ],
)
def test_numpy_values_become_plain_python_values(value: object, expected: object) -> None:
    """NumPy scalars and arrays keep their value and their type family."""
    result = serialize_rpc_result(value)
    assert result == expected
    assert not isinstance(result, str)
    json.dumps(result)


def test_numpy_values_inside_containers_are_converted() -> None:
    """NumPy values nested in dicts, lists, and tuples are converted too."""
    value = {"count": np.int64(4), "values": (np.float64(0.5), np.int8(2)), "ok": np.bool_(False)}
    result = serialize_rpc_result(value)
    assert result == {"count": 4, "values": [0.5, 2], "ok": False}
    assert type(result["count"]) is int
    assert type(result["ok"]) is bool


def test_numpy_nan_becomes_none() -> None:
    """A NumPy NaN is sent as `None`, like a Python NaN."""
    assert serialize_rpc_result(np.float32("nan")) is None
    assert serialize_rpc_result(np.array([1.0, math.nan])) == [1.0, None]


def test_an_unknown_type_is_logged_before_the_str_fallback(caplog: pytest.LogCaptureFixture) -> None:
    """Warn, naming the type, when a value falls back to text."""

    class Opaque:
        """A type with no JSON form."""

        def __str__(self) -> str:
            """Return a fixed text.

            Returns
            -------
            text : `str`
                The text form.
            """
            return "opaque"

    with caplog.at_level("WARNING", logger="backend.services.rpc_protocol"):
        assert serialize_rpc_result(Opaque()) == "opaque"
    assert "Opaque" in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "rpc_code", "code", "retryable"),
    [
        (NotFoundError("No target 'M 99'."), -32001, "not_found", False),
        (ConflictError("Device in use."), -32002, "conflict", False),
        (HardwareError("Mount offline."), -32010, "hardware", True),
        (InvalidArgumentError("bad value"), -32602, "invalid_argument", False),
    ],
)
async def test_a_category_error_is_reported_with_its_error_info(
    registered_methods: dict, error: Exception, rpc_code: int, code: str, retryable: bool
) -> None:
    """Send an expected error's code, message, and retry flag to the caller."""

    def handler() -> None:
        """Raise the error under test."""
        raise error

    registered_methods["test:fail"] = handler
    response = await rpc_router.handle_rpc(RPCRequest(method="test:fail", id=3))
    assert response.status_code == 200
    reply = _body(response)["error"]
    assert reply["code"] == rpc_code
    assert reply["message"] == str(error)
    assert reply["data"]["code"] == code
    assert reply["data"]["retryable"] is retryable
    assert reply["data"]["request_id"]


@pytest.mark.anyio
async def test_the_request_id_tags_the_log_lines_of_the_call(
    registered_methods: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """Tag a failed call's log record and its reply with the request id."""

    def handler() -> None:
        """Raise an expected error.

        Raises
        ------
        NotFoundError
            Always.
        """
        raise NotFoundError("No target 'M 99'.")

    registered_methods["test:tagged"] = handler
    # `configure_logging` puts this filter on the handlers it installs.
    caplog.handler.addFilter(ContextFilter())
    with caplog.at_level("INFO", logger="backend.routers.rpc_router"):
        response = await rpc_router.handle_rpc(
            RPCRequest(method="test:tagged", id=4, params={"target": "M 99"})
        )
    request_id = _body(response)["error"]["data"]["request_id"]
    assert caplog.records
    assert all(getattr(record, "request_id", None) == request_id for record in caplog.records)
    assert caplog.records[0].target_id == "M 99"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error",
    [ConfigurationError("Real host refused."), InvalidArgumentError("bad")],
)
async def test_a_client_error_is_logged_as_one_warning_line(
    registered_methods: dict, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    """Log a client error at WARNING, without a traceback."""

    def handler() -> None:
        """Raise the error under test."""
        raise error

    registered_methods["test:client"] = handler
    with caplog.at_level("DEBUG", logger="backend.routers.rpc_router"):
        await rpc_router.handle_rpc(RPCRequest(method="test:client", id=5))
    assert [record.levelname for record in caplog.records] == ["WARNING"]
    assert caplog.records[0].exc_info is None


@pytest.mark.anyio
async def test_a_not_found_answer_is_logged_as_one_info_line(
    registered_methods: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """Log a lookup of something that is not there at INFO, not as a warning.

    The screen asks for a job or stack that may be gone; the caller gets the
    `not_found` code and decides what to show, so it is not a problem.
    """

    def handler() -> None:
        """Raise a not-found error.

        Raises
        ------
        NotFoundError
            Always.
        """
        raise NotFoundError("No job with id 'gone'.")

    registered_methods["test:missing"] = handler
    with caplog.at_level("DEBUG", logger="backend.routers.rpc_router"):
        await rpc_router.handle_rpc(RPCRequest(method="test:missing", id=7))
    assert [record.levelname for record in caplog.records] == ["INFO"]
    assert caplog.records[0].exc_info is None


@pytest.mark.anyio
async def test_an_unexpected_error_is_logged_as_error_with_traceback(
    registered_methods: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """Keep ERROR level and the traceback for an unexpected exception."""

    def handler() -> None:
        """Raise an unexpected error.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("boom")

    registered_methods["test:boom"] = handler
    with caplog.at_level("DEBUG", logger="backend.routers.rpc_router"):
        await rpc_router.handle_rpc(RPCRequest(method="test:boom", id=6))
    assert caplog.records[0].levelname == "ERROR"
    assert caplog.records[0].exc_info is not None


@pytest.mark.anyio
async def test_a_status_error_is_logged_at_info_and_says_status_in_the_reply(
    registered_methods: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """An offline computer is a status: an INFO line and ``report: status``.

    The reply carries the error's ``report`` and ``log_level``, so the UI shows
    it in a status chip and not as an error message.
    """

    def handler() -> None:
        """Raise an error that is a status.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        raise ExternalServiceError(
            "The observatory computer is not reachable.", report="status", log_level="INFO"
        )

    registered_methods["test:offline"] = handler
    with caplog.at_level("DEBUG", logger="backend.routers.rpc_router"):
        response = await rpc_router.handle_rpc(RPCRequest(method="test:offline", id=8))
    data = _body(response)["error"]["data"]
    assert (data["report"], data["log_level"]) == ("status", "INFO")
    assert [record.levelname for record in caplog.records] == ["INFO"]
    assert caplog.records[0].exc_info is None


@pytest.mark.anyio
async def test_a_failed_device_is_logged_at_error_with_its_traceback(
    registered_methods: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """A category at ERROR keeps its traceback; the reply says ``error``."""

    def handler() -> None:
        """Raise a device failure.

        Raises
        ------
        HardwareError
            Always.
        """
        raise HardwareError("The mount did not answer.")

    registered_methods["test:device"] = handler
    with caplog.at_level("DEBUG", logger="backend.routers.rpc_router"):
        response = await rpc_router.handle_rpc(RPCRequest(method="test:device", id=9))
    assert _body(response)["error"]["data"]["report"] == "error"
    assert caplog.records[0].levelname == "ERROR"
    assert caplog.records[0].exc_info is not None


@pytest.mark.anyio
async def test_a_refused_mount_command_is_sent_with_its_sentence_and_reason(registered_methods: dict) -> None:
    """The app gets the sentence to show and the facts, as an error."""
    message = (
        "The target is 1.2 degrees above the horizon now. The lowest the telescope may point is 2.0 degrees."
    )
    details = {"reason": "below_altitude_limit", "limit": 2.0, "value": 1.2}

    def refuse() -> None:
        """Refuse as the motion gate does.

        Raises
        ------
        UnsafeMotionError
            Always.
        """
        raise UnsafeMotionError(message, details=details)

    registered_methods["telescope:slew_coordinates"] = refuse
    response = await rpc_router.handle_rpc(RPCRequest(method="telescope:slew_coordinates", id=1))
    error = _body(response)["error"]["data"]
    assert (error["code"], error["message"], error["details"]) == ("conflict", message, details)
    assert (error["report"], error["retryable"]) == ("error", False)
