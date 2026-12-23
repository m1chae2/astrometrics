"""Purpose: Tests for the AI tools that read live device state.

Description: The status tools of the mount, camera, guider, safety rules and
equipment, and the live night status, run in the backend through its
``library:call`` method, because only the backend owns the hardware. These
tests replace the HTTP call with canned replies and check which library path
and arguments each tool sends, that left-out arguments are not sent, that
the backend server serves the tools and the library server does not, and that
a tool fails clearly when the backend is not running.
"""

import asyncio
from typing import Any

import pytest

from astrometricslib.exceptions import ExternalServiceError
from backend.public_interface import RPC_METHODS
from mcp_servers.backend import definition
from mcp_servers.common.app_job_tools import LIVE_STATUS_TOOLS
from mcp_servers.common.profile import load_manifest
from mcp_servers.wayfinding_core import definition as wayfinding_definition

pytestmark = pytest.mark.anyio


def fake_backend(monkeypatch: pytest.MonkeyPatch, data: Any) -> list[dict]:
    """Answer every RPC call with `data`.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Pytest's monkeypatch fixture.
    data : `Any`
        The result the backend gives.

    Returns
    -------
    requests : `list` [`dict`]
        Every JSON-RPC request the tools sent.
    """
    requests: list[dict] = []

    async def fake_post(endpoint: str, payload: dict | None = None, timeout: float = 120.0) -> dict:
        """Record the request and answer.

        Returns
        -------
        reply : `dict`
            A JSON-RPC success reply.
        """
        await asyncio.sleep(0)
        requests.append(payload or {})
        return {"jsonrpc": "2.0", "id": "mcp-proxy", "result": {"status": "success", "data": data}}

    monkeypatch.setattr(definition, "post_to_backend", fake_post)
    return requests


def test_the_backend_server_serves_the_live_tools_and_the_library_server_does_not() -> None:
    """Each live tool is in the backend server and its manifest only."""
    backend_tools = definition.build_registry().tools
    assert set(LIVE_STATUS_TOOLS) <= set(backend_tools)
    assert not set(LIVE_STATUS_TOOLS) & set(wayfinding_definition.build_registry().tools)
    assert set(LIVE_STATUS_TOOLS) <= set(load_manifest(definition.MANIFEST_PATH)["tools"])
    assert "library:call" in RPC_METHODS


async def test_each_live_tool_sends_its_wayfinder_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each tool calls ``library:call`` for its `Wayfinder` method."""
    registry = definition.build_registry()
    requests = fake_backend(monkeypatch, {"state": "ok"})
    for name, path in LIVE_STATUS_TOOLS.items():
        requests.clear()
        result = await registry.execute(name, {})
        assert requests[0]["method"] == "library:call"
        assert requests[0]["params"] == {"library": "wayfinder", "path": path, "kwargs": {}}
        assert "ok" in result[0].text
        assert registry.tools[name]["tool_def"].description.endswith("which must be running.")


async def test_arguments_are_sent_and_left_out_ones_are_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live night status passes its choices to the library as given."""
    registry = definition.build_registry()
    requests = fake_backend(monkeypatch, {})
    await registry.execute(
        "review_nights_get_live_status", {"window_min": 5.0, "include": ["autofocus_runs"]}
    )
    assert requests[0]["params"]["kwargs"] == {"window_min": 5.0, "include": ["autofocus_runs"]}


async def test_a_tool_fails_clearly_when_the_backend_is_not_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no backend, the call raises and nothing is read in this process."""

    async def unreachable(*args: Any, **kwargs: Any) -> Any:
        """Fail as the HTTP helper does when the backend is down.

        Raises
        ------
        ExternalServiceError
            Always.
        """
        await asyncio.sleep(0)
        raise ExternalServiceError("Could not connect to the backend at http://127.0.0.1:5000.")

    monkeypatch.setattr(definition, "post_to_backend", unreachable)
    with pytest.raises(ExternalServiceError, match="Could not connect"):
        await definition.execute_rpc("library:call", {})
    result = await definition.build_registry().execute("observatory_get_status", {"parts": ["mount"]})
    assert "Could not connect to the backend" in result[0].text
