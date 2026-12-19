"""Shared HTTP helper that MCP tools use to reach the backend.

The helper sends one POST through `backend.app_client.AstrometricsApp` (a
blocking client) on a worker thread and returns the backend's parsed JSON
answer. A request that cannot reach the backend, or that gets a bad answer,
raises `ExternalServiceError`, so the MCP adapter reports it as an error
result.
"""

import asyncio
import os
from typing import Any

from astrometricslib.exceptions import ExternalServiceError
from backend.public_interface import AppUnreachableError, AstrometricsApp

API_BASE = os.getenv("ASTROMETRICS_API_BASE", "http://127.0.0.1:5000")


async def post_to_backend(endpoint: str, payload: dict | None = None, timeout: float = 120.0) -> Any:
    """Send a POST request to the backend.

    Parameters
    ----------
    endpoint : `str`
        API endpoint path.
    payload : `dict`, optional
        JSON body. If `None` (default), an empty body is sent.
    timeout : `float`, optional
        Request timeout in seconds. Default is 120.0.

    Returns
    -------
    result : `Any`
        The parsed JSON answer.

    Raises
    ------
    ExternalServiceError
        If the backend cannot be reached, answers with an HTTP error
        status, or sends something that is not JSON.
    """
    app = AstrometricsApp(base_url=API_BASE)
    try:
        return await asyncio.to_thread(app.post_json, endpoint, payload or {}, timeout)
    except AppUnreachableError as exc:
        raise ExternalServiceError(str(exc), details={"endpoint": endpoint}) from exc
