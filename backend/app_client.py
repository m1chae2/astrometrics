"""Purpose: One Python client for the running Astrometrics backend.

Description: A script, a test harness or an MCP server that wants to ask the
running app something uses `AstrometricsApp`. It sends each request to the
backend's ``POST /api/rpc`` route as a JSON-RPC 2.0 message, the same route
the app's window uses, and it asks ``/api/ready`` whether the backend has
finished starting. The backend wraps every result as
``{"status": ..., "data": ...}``; `AstrometricsApp.call` removes that wrapper.

The client reaches the backend on this computer only and ignores the proxy
variables, so a request to 127.0.0.1 is never sent to a proxy. The route takes
no session token (only the WebSockets do), so none is sent. The module uses
only the Python standard library, so importing it starts none of the app.

Usage::

    from backend.app_client import AstrometricsApp

    app = AstrometricsApp()
    if app.is_ready():
        targets = app.call("target:list")
"""

import json
import os
import urllib.error
import urllib.request
from typing import Any

__all__ = [
    "AppRpcError",
    "AppUnreachableError",
    "AstrometricsApp",
]

DEFAULT_HOST = "127.0.0.1"
"""Where the backend listens when nothing says otherwise."""

DEFAULT_PORT = 5000
"""The backend's usual port."""

DEFAULT_TIMEOUT_SECONDS = 60.0
"""How long `AstrometricsApp.call` waits for a reply unless told otherwise."""

_ANY_ADDRESS_HOSTS = ("0.0.0.0", "::", "")  # ruff: ignore[hardcoded-bind-all-interfaces]
"""Bind addresses that mean "listen everywhere". A client cannot connect to
them, so it uses the local address instead."""

#: An opener that ignores ``http_proxy`` and the other proxy variables, so a
#: request to 127.0.0.1 can never be sent to a proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class AppUnreachableError(ConnectionError):
    """The backend could not be reached or sent an answer that is not JSON."""


class AppRpcError(RuntimeError):
    """The backend answered a request with an error.

    Parameters
    ----------
    message : `str`
        What went wrong, in one sentence.
    error : `object`, optional
        The ``error`` record the backend sent, if there was one.

    Attributes
    ----------
    error : `object`
        The backend's ``error`` record, or `None`.
    """

    def __init__(self, message: str, error: object = None) -> None:
        """Keep the backend's error record next to the message."""
        super().__init__(message)
        self.error = error


class AstrometricsApp:
    """A synchronous client for the running Astrometrics backend.

    Parameters
    ----------
    host : `str`, optional
        The backend's host name or address. If `None` (default), the
        ``ASTROMETRICS_BIND_HOST`` environment variable, or 127.0.0.1.
    port : `int`, optional
        The backend's port. If `None` (default), the ``ASTROMETRICS_PORT``
        environment variable, or 5000.
    timeout : `float`, optional
        Seconds to wait for a reply to `call`. Default is 60.
    base_url : `str`, optional
        The whole address, such as ``"http://127.0.0.1:5000"``, in place of
        `host` and `port`. If `None` (default), the ``ASTROMETRICS_API_BASE``
        environment variable is used when `host` and `port` are not given.

    Attributes
    ----------
    base_url : `str`
        The address every request goes to, with no trailing slash.
    timeout : `float`
        Seconds to wait for a reply to `call`.
    """

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        base_url: str | None = None,
    ) -> None:
        """Work out the backend's address; nothing is sent yet."""
        if base_url is None and host is None and port is None:
            base_url = os.environ.get("ASTROMETRICS_API_BASE")
        if base_url is None:
            if host is None:
                host = os.environ.get("ASTROMETRICS_BIND_HOST", DEFAULT_HOST).strip()
            if host in _ANY_ADDRESS_HOSTS:
                host = DEFAULT_HOST
            if port is None:
                port = int(os.environ.get("ASTROMETRICS_PORT", str(DEFAULT_PORT)))
            base_url = f"http://{f'[{host}]' if ':' in host else host}:{port}"
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def post_json(self, endpoint: str, payload: dict | None = None, timeout: float | None = None) -> Any:
        """Post a JSON body to one route and return the parsed JSON answer.

        This is the low-level step under `call`. It does not look inside the
        answer, so a caller that wants the raw JSON-RPC reply, error record
        included, uses it.

        Parameters
        ----------
        endpoint : `str`
            The route, such as ``"/api/rpc"``.
        payload : `dict`, optional
            The JSON body. If `None` (default), an empty object is sent.
        timeout : `float`, optional
            Seconds to wait. If `None` (default), `timeout` of the client.

        Returns
        -------
        answer : `object`
            The parsed JSON answer.

        Raises
        ------
        AppUnreachableError
            If the backend cannot be reached, answers with an HTTP error
            status, or sends something that is not JSON.
        """
        request = urllib.request.Request(
            f"{self.base_url}{endpoint}",
            data=json.dumps(payload or {}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with _OPENER.open(request, timeout=self.timeout if timeout is None else timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise AppUnreachableError(f"The backend request to {endpoint} failed: {error}") from error
        except (urllib.error.URLError, OSError) as error:
            raise AppUnreachableError(f"Could not connect to the backend at {self.base_url}.") from error
        except ValueError as error:  # no valid JSON in the answer
            raise AppUnreachableError(
                f"The backend sent an answer to {endpoint} that is not JSON."
            ) from error

    def call(self, method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        """Call one RPC method of the backend.

        Parameters
        ----------
        method : `str`
            The RPC method name, such as ``"target:list"``.
        params : `dict`, optional
            The method's keyword arguments. If `None` (default), none are
            sent.
        timeout : `float`, optional
            Seconds to wait for the reply. If `None` (default), `timeout` of
            the client.

        Returns
        -------
        result : `object`
            The reply's ``result``, with the backend's ``data`` wrapper
            removed.

        Raises
        ------
        AppRpcError
            If the backend answers with an error.

        Notes
        -----
        `post_json` raises `AppUnreachableError` if the backend cannot be
        reached or answers badly.
        """
        reply = self.post_json(
            "/api/rpc",
            {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1},
            timeout,
        )
        if not isinstance(reply, dict):
            raise AppRpcError(f"{method} failed: the backend sent a malformed answer.")
        if "error" in reply:
            raise AppRpcError(f"{method} failed: {reply['error']}", reply["error"])
        result = reply.get("result")
        # The backend wraps every result as {"status": ..., "data": ...}.
        if isinstance(result, dict) and "data" in result and "status" in result:
            return result["data"]
        return result

    def is_ready(self, timeout: float = 2.0) -> bool:
        """Ask ``/api/ready`` whether the backend has finished starting.

        Parameters
        ----------
        timeout : `float`, optional
            Seconds to wait for the reply. Default is 2.

        Returns
        -------
        ready : `bool`
            `True` on status 200. Any failure to connect or a 503 gives
            `False`.
        """
        try:
            with _OPENER.open(f"{self.base_url}/api/ready", timeout=timeout) as response:
                return response.status == 200
        except urllib.error.URLError, OSError, ValueError:
            return False

    def get_status(self) -> Any:
        """Read the backend's health report.

        This is the ``system:health`` method that the MCP ``app_status`` tool
        reads: the connections (INDI) and the system resources.

        Returns
        -------
        status : `object`
            The health report, with the ``data`` wrapper removed.

        Notes
        -----
        Raises the same errors as `call`.
        """
        return self.call("system:health")
