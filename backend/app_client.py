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

The backend is the only writer of the library and the only owner of the
hardware. A script therefore makes its writes and its telescope commands
through ``app.astrometrics`` and ``app.wayfinder``, which use the libraries'
own names and run each call in the backend (see `backend.library_proxy`).

Usage::

    from backend.app_client import AstrometricsApp

    app = AstrometricsApp()
    if app.is_ready():
        targets = app.call("target:list")
        status = app.wayfinder.observatory.get_status(parts=["mount"])["mount"]
"""

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from backend.library_proxy import LibraryProxy

__all__ = [
    "AppRpcError",
    "AppUnreachableError",
    "AstrometricsApp",
]

DEFAULT_HOST = "127.0.0.1"
"""Where the backend listens when nothing says otherwise."""

DEFAULT_PORT = 5000
"""The backend's usual port."""

FINISHED_JOB_STATUSES = ("completed", "failed", "cancelled")
"""The job statuses that mean the job has ended."""

DEFAULT_TIMEOUT_SECONDS = 60.0
"""How long `AstrometricsApp.call` waits for a reply unless told otherwise."""

RESULT_READS = 20
"""How often the result of an ended job is asked for, twice a second."""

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
        self._proxies: dict[str, LibraryProxy] = {}

    @property
    def astrometrics(self) -> LibraryProxy:
        """The backend's `Astrometrics`, for the calls that write the library.

        It has the library's own sub-API and method names, for example
        ``app.astrometrics.processing.stacking.run(target)``; each call runs
        in the backend. Read the library directly with a local
        `Astrometrics()`; use this for changes. Results are plain data, and
        a pipeline call answers with its job (see `backend.library_proxy`).

        Returns
        -------
        proxy : `LibraryProxy`
            The stand-in for the library's object.
        """
        return self._get_proxy("astrometrics")

    @property
    def wayfinder(self) -> LibraryProxy:
        """The backend's `Wayfinder`, for the live telescope and its records.

        It has the library's own names, for example
        ``app.wayfinder.observatory.get_status(parts=["mount"])["mount"]``. The
        calls run in the backend's own instance, so the sequencer, the safety
        checks and the screens see them.

        Returns
        -------
        proxy : `LibraryProxy`
            The stand-in for the library's object.
        """
        return self._get_proxy("wayfinder")

    def _get_proxy(self, library: str) -> LibraryProxy:
        """Give the proxy for one library, making it the first time.

        Parameters
        ----------
        library : `str`
            ``"astrometrics"`` or ``"wayfinder"``.

        Returns
        -------
        proxy : `LibraryProxy`
            The same object every time.
        """
        if library not in self._proxies:
            self._proxies[library] = LibraryProxy(
                self.call_library,
                library,
                app_folders=lambda: self.call("system:get_config")["Image Library"],
            )
        return self._proxies[library]

    def call_library(
        self, library: str, path: str, args: list | None = None, kwargs: dict | None = None
    ) -> Any:
        """Run one public library method in the backend.

        This is what ``app.astrometrics`` and ``app.wayfinder`` call. Use
        those; call this to name a path in a string.

        Parameters
        ----------
        library : `str`
            ``"astrometrics"`` or ``"wayfinder"``.
        path : `str`
            The dotted path of the method, such as ``"targets.get"``.
        args : `list`, optional
            The positional arguments, as JSON values.
        kwargs : `dict`, optional
            The keyword arguments, as JSON values.

        Returns
        -------
        result : `object`
            The method's result as plain data. A call that runs as a
            background job is waited for.

        Raises
        ------
        AppRpcError
            If a call that ran as a background job failed.

        Notes
        -----
        Raises the same errors as `call`. The backend refuses a path that is
        not a public library call with an `AppRpcError`.
        """
        answer = self.call(
            "library:call",
            {"library": library, "path": path, "args": args or [], "kwargs": kwargs or {}},
        )
        if not isinstance(answer, dict) or not {"status", "job_id"} <= set(answer):
            return answer
        if "result" in answer:
            return answer["result"]
        if answer["job_id"] is None:
            raise AppRpcError(
                str(answer.get("message") or "The call is still running, with no job to follow.")
            )
        self.wait_for_job(answer["job_id"])
        # The result is stored a moment after the job ends.
        for _attempt in range(RESULT_READS):
            job = self.call("jobs:query", {"job_id": answer["job_id"], "detail": "full"})["job"]
            if job["status"] != "completed" or "result" in (job["output_metrics"] or {}):
                break
            time.sleep(0.5)
        if job["status"] != "completed":
            raise AppRpcError(job["message"] or f"The job ended as {job['status']}.")
        return (job["output_metrics"] or {}).get("result")

    def wait_for_job(
        self, job_id: str, poll_seconds: float = 2.0, timeout_seconds: float | None = None
    ) -> Any:
        """Wait until a job the backend runs has ended.

        Parameters
        ----------
        job_id : `str`
            The job's id, from a call that answered ``"status": "running"``.
        poll_seconds : `float`, optional
            Seconds between checks. Default is 2.
        timeout_seconds : `float`, optional
            Give up after this many seconds. If `None` (default), wait for
            the end.

        Returns
        -------
        job : `object`
            The job's record (``jobs:query``), with its final ``status``.

        Raises
        ------
        TimeoutError
            If the job is still running when `timeout_seconds` pass.

        Notes
        -----
        Raises the same errors as `call`. Read the finished job's log and
        result with a local ``Astrometrics().jobs``.
        """
        started = time.monotonic()
        while True:
            job = self.call("jobs:query", {"job_id": job_id})["job"]
            if job["status"] in FINISHED_JOB_STATUSES:
                return job
            if timeout_seconds is not None and time.monotonic() - started >= timeout_seconds:
                raise TimeoutError(f"Job {job_id} is still {job['status']} after {timeout_seconds} s.")
            time.sleep(poll_seconds)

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
