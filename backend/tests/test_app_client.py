"""Tests for `AstrometricsApp` against a small local fake server."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import pytest

from backend.app_client import AppRpcError, AppUnreachableError, AstrometricsApp


class _FakeBackend(BaseHTTPRequestHandler):
    """Answer like the backend: ``/api/ready`` and ``/api/rpc``."""

    received: ClassVar[list[dict]] = []
    headers_seen: ClassVar[list[str | None]] = []
    credential = "right-token"
    token_requests = 0
    ready = True
    reply: bytes = b""
    status = 200

    def do_GET(self) -> None:
        """Answer the readiness route and the session token route."""
        if self.path == "/api/session-token":
            type(self).token_requests += 1
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"token": type(self).credential}).encode())
            return
        self.send_response(200 if type(self).ready else 503)
        self.end_headers()

    def do_POST(self) -> None:
        """Record the request and send the canned reply."""
        length = int(self.headers["Content-Length"])
        type(self).received.append(json.loads(self.rfile.read(length)))
        type(self).headers_seen.append(self.headers.get("Authorization"))
        if self.headers.get("Authorization") != f"Bearer {type(self).credential}":
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(type(self).reply)

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def app() -> Iterator[AstrometricsApp]:
    """Run the fake backend on a free port and give a client for it.

    Yields
    ------
    app : `AstrometricsApp`
        A client that talks to the fake backend.
    """
    _FakeBackend.received = []
    _FakeBackend.headers_seen = []
    _FakeBackend.credential = "right-token"
    _FakeBackend.token_requests = 0
    _FakeBackend.ready = True
    _FakeBackend.status = 200
    _FakeBackend.reply = json.dumps({"result": {"status": "success", "data": {"x": 1}}}).encode()
    server = HTTPServer(("127.0.0.1", 0), _FakeBackend)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield AstrometricsApp(host="127.0.0.1", port=server.server_address[1], timeout=5.0)
    finally:
        server.shutdown()
        server.server_close()


def test_call_posts_json_rpc_and_unwraps_the_data(app: AstrometricsApp) -> None:
    """``call`` sends the method and parameters, and unwraps the data."""
    assert app.call("target:list", {"limit": 3}) == {"x": 1}
    sent = _FakeBackend.received[0]
    assert (sent["jsonrpc"], sent["method"], sent["params"]) == ("2.0", "target:list", {"limit": 3})


def test_call_sends_empty_params_when_none_are_given(app: AstrometricsApp) -> None:
    """No parameters means an empty object."""
    app.call("a:b")
    assert _FakeBackend.received[0]["params"] == {}


def test_call_returns_an_unwrapped_result_as_is(app: AstrometricsApp) -> None:
    """A result without the status and data wrapper comes back unchanged."""
    _FakeBackend.reply = json.dumps({"result": [1, 2]}).encode()
    assert app.call("a:b") == [1, 2]


def test_call_raises_when_the_backend_reports_an_error(app: AstrometricsApp) -> None:
    """An RPC error becomes `AppRpcError` that keeps the error record."""
    _FakeBackend.reply = json.dumps({"error": {"code": -1, "message": "no"}}).encode()
    with pytest.raises(AppRpcError, match="a:b failed") as raised:
        app.call("a:b")
    assert raised.value.error == {"code": -1, "message": "no"}


def test_call_raises_when_the_reply_is_not_an_object(app: AstrometricsApp) -> None:
    """A JSON answer that is not an object is a malformed reply."""
    _FakeBackend.reply = json.dumps([1, 2]).encode()
    with pytest.raises(AppRpcError, match="malformed answer"):
        app.call("a:b")


def test_call_raises_on_an_http_error_or_bad_json(app: AstrometricsApp) -> None:
    """A 500 status and a non-JSON answer are both `AppUnreachableError`."""
    _FakeBackend.status = 500
    with pytest.raises(AppUnreachableError, match="failed"):
        app.call("a:b")
    _FakeBackend.status = 200
    _FakeBackend.reply = b"not json"
    with pytest.raises(AppUnreachableError, match="not JSON"):
        app.call("a:b")


def test_is_ready_follows_the_ready_route(app: AstrometricsApp) -> None:
    """200 is ready and 503 is not."""
    assert app.is_ready() is True
    _FakeBackend.ready = False
    assert app.is_ready() is False


def test_nothing_listening_is_unreachable_and_not_ready() -> None:
    """A refused connection is "not ready"; `call` cannot connect."""
    server = HTTPServer(("127.0.0.1", 0), _FakeBackend)
    port = server.server_address[1]
    server.server_close()
    app = AstrometricsApp(port=port, timeout=1.0)
    assert app.is_ready(timeout=0.5) is False
    with pytest.raises(AppUnreachableError, match="Could not connect"):
        app.call("a:b")


def test_get_status_calls_system_health(app: AstrometricsApp) -> None:
    """``get_status`` is the ``system:health`` method."""
    assert app.get_status() == {"x": 1}
    assert _FakeBackend.received[0]["method"] == "system:health"


def test_the_address_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The port, bind host and base URL variables are used."""
    monkeypatch.delenv("ASTROMETRICS_API_BASE", raising=False)
    monkeypatch.setenv("ASTROMETRICS_PORT", "4321")
    monkeypatch.setenv("ASTROMETRICS_BIND_HOST", "0.0.0.0")  # ruff: ignore[hardcoded-bind-all-interfaces]
    assert AstrometricsApp().base_url == "http://127.0.0.1:4321"
    assert AstrometricsApp(port=9).base_url == "http://127.0.0.1:9"
    monkeypatch.setenv("ASTROMETRICS_API_BASE", "http://127.0.0.1:77/")
    assert AstrometricsApp().base_url == "http://127.0.0.1:77"


def test_get_selection_calls_ui_get_selection(app: AstrometricsApp) -> None:
    """`get_selection` reads the selection through ``ui:get_selection``."""
    assert app.get_selection() == {"x": 1}
    assert _FakeBackend.received[0]["method"] == "ui:get_selection"


def test_show_sends_only_the_arguments_given(app: AstrometricsApp) -> None:
    """`show` sends the view, and the target and star only when given."""
    app.show("Planetarium")
    app.show("Image Processing", target="M 31", star="star-7")
    assert _FakeBackend.received[0]["method"] == "ui:show"
    assert _FakeBackend.received[0]["params"] == {"view": "Planetarium"}
    assert _FakeBackend.received[1]["params"] == {
        "view": "Image Processing",
        "target": "M 31",
        "star": "star-7",
    }


def test_save_screenshot_returns_the_saved_path(app: AstrometricsApp) -> None:
    """`save_screenshot` sends the path when given and returns the path."""
    _FakeBackend.reply = json.dumps({
        "result": {"status": "success", "data": {"path": "/tmp/a.png", "width": 1, "height": 2}}
    }).encode()
    assert app.save_screenshot() == "/tmp/a.png"
    assert app.save_screenshot("/tmp/a.png") == "/tmp/a.png"
    assert _FakeBackend.received[0]["method"] == "ui:save_screenshot"
    assert _FakeBackend.received[0]["params"] == {}
    assert _FakeBackend.received[1]["params"] == {"path": "/tmp/a.png"}


def test_get_displays_calls_ui_get_displays(app: AstrometricsApp) -> None:
    """`get_displays` reads the names through ``ui:get_displays``."""
    assert app.get_displays() == {"x": 1}
    assert _FakeBackend.received[0]["method"] == "ui:get_displays"


def test_call_sends_the_session_token_it_asked_the_backend_for(app: AstrometricsApp) -> None:
    """The token comes from ``/api/session-token`` once and is kept."""
    app.call("a:b")
    app.call("a:b")
    assert _FakeBackend.headers_seen == ["Bearer right-token"] * 2
    assert _FakeBackend.token_requests == 1


def test_call_asks_again_after_a_401(app: AstrometricsApp) -> None:
    """A backend that started again has a new token; the client fetches it."""
    app.call("a:b")
    _FakeBackend.credential = "new-token"
    assert app.call("a:b") == {"x": 1}
    assert _FakeBackend.headers_seen[-1] == "Bearer new-token"
    assert _FakeBackend.token_requests == 2


def test_a_stale_given_token_is_replaced_after_a_401(app: AstrometricsApp) -> None:
    """A refused token given by the caller is replaced once."""
    stale = "stale"
    given = AstrometricsApp(base_url=app.base_url, timeout=5.0, session_token=stale)
    assert given.call("a:b") == {"x": 1}
    _FakeBackend.credential = "other"
    _FakeBackend.token_requests = 0
    assert given.call("a:b") == {"x": 1}


def test_a_library_call_sends_the_library_path_and_arguments(app: AstrometricsApp) -> None:
    """A proxy call posts ``library:call`` with the path and JSON arguments."""
    assert app.call_library("astrometrics", "stars.query", kwargs={"limit": 3}) == {"x": 1}
    sent = _FakeBackend.received[0]
    assert sent["method"] == "library:call"
    assert sent["params"] == {
        "library": "astrometrics",
        "path": "stars.query",
        "args": [],
        "kwargs": {"limit": 3},
    }


def test_the_wayfinder_proxy_names_its_library(app: AstrometricsApp) -> None:
    """``app.wayfinder`` calls go to the Wayfinder; each proxy is made once."""
    app.wayfinder.observatory.get_status(parts=["mount"])
    params = _FakeBackend.received[0]["params"]
    assert (params["library"], params["path"], params["args"], params["kwargs"]) == (
        "wayfinder",
        "observatory.get_status",
        [],
        {"parts": ["mount"]},
    )
    assert app.wayfinder is app.wayfinder
    assert app.wayfinder is not app.astrometrics


def test_models_arrays_paths_and_dates_cross_as_json(app: AstrometricsApp) -> None:
    """A library model, a NumPy array, a path and a date become plain JSON."""
    import datetime
    from pathlib import Path

    import numpy as np

    from astrometricslib import Target

    app.astrometrics.tools.use(
        Target(id="M 13", name="M 13"), np.array([1.5, 2.5]), Path("/a/b.fits"), datetime.date(2026, 12, 18)
    )
    args = _FakeBackend.received[0]["params"]["args"]
    assert args[0]["id"] == "M 13"
    assert args[1:] == [[1.5, 2.5], str(Path("/a/b.fits")), "2026-12-18"]


def test_an_argument_that_cannot_be_sent_is_refused_before_any_request(app: AstrometricsApp) -> None:
    """A callable has no JSON form: `TypeError`, and nothing is sent."""
    with pytest.raises(TypeError, match="cannot be sent"):
        app.astrometrics.tools.use(lambda: None)
    assert _FakeBackend.received == []


def test_a_private_step_is_not_a_proxy_path(app: AstrometricsApp) -> None:
    """A name that starts with an underscore is an `AttributeError`."""
    with pytest.raises(AttributeError):
        app.astrometrics._catalog_access  # ruff: ignore[useless-expression]
    with pytest.raises(TypeError, match="not callable"):
        app.astrometrics()
    assert _FakeBackend.received == []


def test_the_backend_refusing_a_path_reaches_the_script_as_an_error(app: AstrometricsApp) -> None:
    """The backend's refusal comes back as `AppRpcError`."""
    _FakeBackend.reply = json.dumps({"error": {"code": -1, "message": "not public"}}).encode()
    with pytest.raises(AppRpcError, match="library:call failed"):
        app.astrometrics.targets.delete("x")


def test_the_proxy_shows_the_real_library_names_and_help(app: AstrometricsApp) -> None:
    """``dir``, help and signature come from the real library."""
    import inspect

    names = dir(app.astrometrics)
    assert {"targets", "processing", "jobs"} <= set(names)
    assert not any(name.startswith("_") for name in names)
    assert "slew" in dir(app.wayfinder.observatory.mount)
    assert "close" not in dir(app.wayfinder)
    assert app.astrometrics.targets.get.__doc__ == inspect.getdoc(app.astrometrics.targets.get)
    assert "stand-in" not in (app.astrometrics.targets.get.__doc__ or "")
    assert list(inspect.signature(app.astrometrics.targets.get).parameters) == ["target_id"]
    assert "Stack" in inspect.getdoc(app.astrometrics.processing.stacking.run)
    assert dir(app.astrometrics.targets.get) == []
    assert _FakeBackend.received == []


def test_wait_for_job_polls_until_the_job_ends(app: AstrometricsApp, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait reads ``jobs:query`` until the status is final."""
    answers = iter(["running", "running", "completed"])

    def fake_call(method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        """Answer each poll with the next status.

        Returns
        -------
        reply : `dict`
            A ``jobs:query`` answer.
        """
        assert (method, params) == ("jobs:query", {"job_id": "job-1"})
        return {"job": {"id": "job-1", "status": next(answers)}}

    monkeypatch.setattr(app, "call", fake_call)
    assert app.wait_for_job("job-1", poll_seconds=0.0)["status"] == "completed"


def test_wait_for_job_gives_up_after_its_timeout(
    app: AstrometricsApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that keeps running past the timeout raises `TimeoutError`."""
    monkeypatch.setattr(app, "call", lambda *args, **kwargs: {"job": {"status": "running"}})
    with pytest.raises(TimeoutError, match="still running"):
        app.wait_for_job("job-1", poll_seconds=0.01, timeout_seconds=0.03)
