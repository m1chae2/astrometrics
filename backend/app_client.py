"""Purpose: One Python client for the running Astrometrics backend.

Description: A script, a test harness or an MCP server that wants to ask the
running app something uses `AstrometricsApp`. It sends each request to the
backend's ``POST /api/rpc`` route as a JSON-RPC 2.0 message, the same route
the app's window uses, and it asks ``/api/ready`` whether the backend has
finished starting. The backend wraps every result as
``{"status": ..., "data": ...}``; `AstrometricsApp.call` removes that wrapper.

The client reaches the backend on this computer only and ignores the proxy
variables, so a request to 127.0.0.1 is never sent to a proxy. The ``/api/rpc``
route needs the backend's session token. The client asks the backend it
talks to for the token (``/api/session-token``) the first time it needs it,
keeps it, and asks again if the backend answers 401 (it started again and
chose a new token). A script therefore needs no setup. The module uses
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
    session_token : `str`, optional
        The backend's session token. If `None` (default), the client asks the
        backend for it when the first request needs it.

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
        session_token: str | None = None,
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
        self._session_token = session_token

    def _get_session_token(self, refresh: bool = False) -> str:
        """Give the backend's session token, asking the backend if needed.

        Parameters
        ----------
        refresh : `bool`, optional
            Ask the backend again even if a token is kept. Use it after a
            401 answer. Default is `False`.

        Returns
        -------
        session_token : `str`
            The token to send as ``Authorization: Bearer``.

        Raises
        ------
        AppUnreachableError
            If the backend cannot be reached or does not give a token.
        """
        if self._session_token is None or refresh:
            try:
                with _OPENER.open(f"{self.base_url}/api/session-token", timeout=self.timeout) as response:
                    self._session_token = str(json.loads(response.read())["token"])
            except (urllib.error.URLError, OSError) as error:
                raise AppUnreachableError(f"Could not connect to the backend at {self.base_url}.") from error
            except (ValueError, KeyError, TypeError) as error:
                raise AppUnreachableError("The backend did not give a session token.") from error
        return self._session_token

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
        body = json.dumps(payload or {}).encode()
        for attempt in (1, 2):
            request = urllib.request.Request(
                f"{self.base_url}{endpoint}",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._get_session_token(refresh=attempt == 2)}",
                },
            )
            try:
                with _OPENER.open(request, timeout=self.timeout if timeout is None else timeout) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as error:
                if error.code == 401 and attempt == 1:
                    continue  # the backend started again with a new token: ask for it once more
                raise AppUnreachableError(f"The backend request to {endpoint} failed: {error}") from error
            except (urllib.error.URLError, OSError) as error:
                raise AppUnreachableError(f"Could not connect to the backend at {self.base_url}.") from error
            except ValueError as error:  # no valid JSON in the answer
                raise AppUnreachableError(
                    f"The backend sent an answer to {endpoint} that is not JSON."
                ) from error
        raise AppUnreachableError(f"The backend refused the session token for {endpoint}.")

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

    def get_selection(self) -> Any:
        """Read what the user has selected in the app.

        Returns
        -------
        selection : `object`
            A dictionary with ``view`` (the screen that is open), ``target``
            (``id`` and ``name`` of the selected target, or `None`) and
            ``star`` (the selected star, or `None` when no star is
            selected).

        Notes
        -----
        Raises the same errors as `call`.
        """
        return self.call("ui:get_selection")

    def get_displays(self) -> list[str]:
        """Read the names of the app's displays, in screen order.

        Returns
        -------
        displays : `list` [`str`]
            The names `show` accepts, such as ``"Planetarium"``.

        Notes
        -----
        Raises the same errors as `call`.
        """
        return self.call("ui:get_displays")

    def show(self, view: str, target: str | None = None, star: str | None = None) -> None:
        """Open a screen in the app and select a target or star there.

        Parameters
        ----------
        view : `str`
            The screen to open, such as ``"Planetarium"`` or
            ``"Image Processing"``.
        target : `str`, optional
            The target to select, such as ``"M 31"``. Screens with no target
            list ignore it.
        star : `str`, optional
            The id of a star's record in the library, to select in Image
            Processing (give `target` too) or the Astronomy Manager.

        Notes
        -----
        Raises the same errors as `call`; a `view` the app does not have
        gives `AppRpcError`. The call returns when the request is sent, not
        when the screen has drawn.
        """
        params: dict[str, Any] = {"view": view}
        if target is not None:
            params["target"] = target
        if star is not None:
            params["star"] = star
        self.call("ui:show", params)

    def save_screenshot(self, path: str | None = None) -> str:
        """Save a picture of the app's window as a PNG file.

        Parameters
        ----------
        path : `str`, optional
            Where to save it, a file name ending in ``.png``. If `None`
            (default), the picture goes in the app's scratch folder under a
            name made from the time.

        Returns
        -------
        saved_path : `str`
            The file that was written.

        Notes
        -----
        Raises the same errors as `call`. The desktop app must be open,
        because the window is part of it.
        """
        result = self.call("ui:save_screenshot", {} if path is None else {"path": str(path)})
        return result["path"]
