"""JSON-RPC 2.0 protocol specifications and serialization utilities.

Defines the request model, the success and error replies, and the recursive
serialization utilities for JSON-RPC 2.0 compliance. CORS headers are not set
here: the app's CORS middleware decides them.
"""

import json
import logging
import re
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from astrometricslib.exceptions import NotFoundError

logger = logging.getLogger(__name__)


class RPCRequest(BaseModel):
    """Standard JSON-RPC 2.0 request schema."""

    jsonrpc: str = Field("2.0", description="JSON-RPC protocol version")
    method: str = Field(..., description="Action/Method name to invoke")
    params: dict[str, Any] = Field(default_factory=dict, description="Parameters for the method")
    id: int | str | None = Field(None, description="Request identifier")


class RPCMethodNotFoundError(NotFoundError):
    """Raised when a JSON-RPC method name matches no registered handler.

    This is a dedicated class so the router can tell "no such method" apart
    from a `KeyError` that a service raises while it runs. It is a
    `NotFoundError`, so a caller outside the router, such as the MCP proxy,
    reports it as ``not_found``.
    """


def with_python_names(value: Any) -> Any:
    """Give a result stored by an older version the names used now.

    Results stored before December 2026 name a field like ``targetId``.

    Parameters
    ----------
    value : `Any`
        The stored result.

    Returns
    -------
    value : `Any`
        The same data, with a field named like ``target_id``.
    """
    if isinstance(value, dict):
        return {
            re.sub(r"(?<=[a-z0-9])([A-Z])", lambda part: f"_{part[1].lower()}", key)
            if re.fullmatch(r"[a-z]+[A-Za-z0-9]*", key)
            else key: with_python_names(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [with_python_names(item) for item in value]
    return value


def serialize_rpc_result(obj: Any) -> Any:
    """Recursively serialize the result to a format safe for JSONResponse.

    Handles Pydantic models, Custom objects with serialize(), lists, and dicts.

    Returns
    -------
    result : `~typing.Any`
        A JSON-serializable representation of `obj` -- primitives
        pass through, NaN/Inf floats become `None`, datetimes become
        ISO 8601 strings, and Pydantic/custom/list/dict values are
        recursively converted.
    """
    if obj is None:
        return None
    if isinstance(obj, (int, str, bool)):
        return obj
    if isinstance(obj, float):
        import math

        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    from datetime import date, datetime

    if isinstance(obj, (datetime, date)):
        return obj.isoformat()

    # NumPy scalars and arrays are not JSON-serializable. Convert them to
    # plain Python values (CLAUDE.md: use `.item()` / `.tolist()`), and send
    # the result back through this function so NaN/Inf are still handled.
    import numpy as np

    if isinstance(obj, np.generic):
        return serialize_rpc_result(obj.item())
    if isinstance(obj, np.ndarray):
        return serialize_rpc_result(obj.tolist())
    # The fields' own names. A record of a library also has the names it is
    # stored under, which stay inside the database.
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        return serialize_rpc_result(obj.model_dump())
    if hasattr(obj, "serialize") and callable(obj.serialize):
        return serialize_rpc_result(obj.serialize())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [serialize_rpc_result(item) for item in obj]
    if isinstance(obj, dict):
        return {k: serialize_rpc_result(v) for k, v in obj.items()}

    # Try to verify if it is json serializable
    try:
        import json

        json.dumps(obj)
        return obj
    except TypeError, OverflowError:
        logger.warning(
            "serialize_rpc_result: %s is not JSON-serializable; sending str(). "
            "Convert it to a plain Python value in the service that returns it.",
            type(obj).__name__,
        )
        return str(obj)


def make_rpc_error_response(
    code: int,
    message: str,
    request_id: int | str | None,
    data: dict[str, Any] | None = None,
    status_code: int = 200,
) -> JSONResponse:
    """Construct a standard JSON-RPC error response.

    A well-formed JSON-RPC call gets HTTP status 200 whether it succeeded or
    failed. The error code inside the reply tells the client what went wrong.
    Other statuses are for problems below the RPC layer, such as a request
    that is not valid JSON-RPC.

    Parameters
    ----------
    code : `int`
        The JSON-RPC error code to report.
    message : `str`
        A human-readable description of the error.
    request_id : `int` or `str` or `None`
        The JSON-RPC request identifier to echo back to the caller.
    data : `dict` [`str`, `~typing.Any`], optional
        The `ErrorInfo` record of the error, as JSON-safe data.
    status_code : `int`, optional
        The HTTP status code for the response. Defaults to 200.

    Returns
    -------
    response : `~fastapi.responses.JSONResponse`
        A JSON-RPC error envelope. CORS headers come from the app's
        CORS middleware, not from here.
    """
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    response_body = {"jsonrpc": "2.0", "error": error, "id": request_id}
    return JSONResponse(content=response_body, status_code=status_code)


def encode_rpc_success_body(result: Any, request_id: int | str | None) -> bytes:
    """Turn a handler result into the bytes of a JSON-RPC success reply.

    The conversion of models and NumPy values and the JSON encoding can take
    a few hundred milliseconds for a large result, so the caller runs this in
    a worker thread. It uses the ordinary thread pool and not the heavy lane,
    so a finished result never waits behind queued heavy work. The bytes match
    what ``JSONResponse`` would send.

    Parameters
    ----------
    result : `~typing.Any`
        The raw value the handler returned.
    request_id : `int` or `str` or `None`
        The JSON-RPC request identifier to echo back.

    Returns
    -------
    body : `bytes`
        The UTF-8 encoded JSON-RPC success envelope.
    """
    envelope = {
        "jsonrpc": "2.0",
        "result": {"status": "success", "data": serialize_rpc_result(result)},
        "id": request_id,
    }
    return json.dumps(
        envelope, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    ).encode("utf-8")


def encode_rpc_socket_reply(request_id: int, result: Any = None, error: dict[str, Any] | None = None) -> str:
    """Turn a finished call into the text of a ``/ws/rpc`` reply.

    A success reply is ``{"id", "result"}``, where ``result`` is the same data
    that ``POST /api/rpc`` puts under ``result.data``. A failure reply is
    ``{"id", "error"}``, where ``error`` is the `ErrorInfo` record. The
    conversion can take a few hundred milliseconds for a large result, so the
    caller runs this in a worker thread.

    Parameters
    ----------
    request_id : `int`
        The ``id`` the app sent with the call.
    result : `~typing.Any`, optional
        The raw value the handler returned. Unused when `error` is given.
    error : `dict` [`str`, `~typing.Any`], optional
        The `ErrorInfo` record, as JSON-safe data.

    Returns
    -------
    text : `str`
        The JSON text of the reply.
    """
    reply: dict[str, Any] = {"id": request_id}
    if error is not None:
        reply["error"] = error
    else:
        reply["result"] = serialize_rpc_result(result)
    return json.dumps(reply, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
