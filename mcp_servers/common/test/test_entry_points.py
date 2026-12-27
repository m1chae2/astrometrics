"""Purpose: Check that each Python MCP server starts and lists its tools.

Description: ``python -m mcp_servers.astrometrics_core`` and the other
server packages run the ``main`` function of the package's ``__main__``
module. These tests call that function in this
process, with the stdin/stdout loop replaced by a stand-in. The stand-in
records what the server would have served, so the test sees the server name
and the tool list without starting a subprocess that waits for a client.
"""

import importlib
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a real second process is the point
import sys
from pathlib import Path
from typing import Any

import pytest

SERVERS = [
    ("mcp_servers.astrometrics_core.__main__", "astrometrics-core", "target_query", 10),
    ("mcp_servers.wayfinding_core.__main__", "wayfindinglib-core", "planner_sky_get_visibility", 10),
    ("mcp_servers.backend.__main__", "astrometrics-backend", "app_status", 2),
]
"""Entry module, server name it announces, one tool it must offer, and the
fewest tools it may list."""


@pytest.mark.parametrize(("module_name", "server_name", "expected_tool", "minimum_tools"), SERVERS)
def test_entry_point_builds_its_registry_and_lists_tools(
    module_name: str,
    server_name: str,
    expected_tool: str,
    minimum_tools: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``main()`` builds the registry, applies the profile and serves it."""
    entry_module = importlib.import_module(module_name)
    served: dict[str, Any] = {}

    def fake_run_server(name: str, instructions: str, tools: Any, **options: Any) -> None:
        """Record the server's arguments instead of reading stdin."""
        served.update(name=name, instructions=instructions, tools=tools, options=options)

    monkeypatch.setattr(entry_module, "run_server", fake_run_server)
    monkeypatch.setattr(entry_module, "configure_logging", lambda *args, **kwargs: None)

    entry_module.main()

    assert served["name"] == server_name
    assert served["instructions"]
    tool_names = {tool.name for tool in served["tools"].get_tool_definitions()}
    assert expected_tool in tool_names
    assert len(tool_names) > minimum_tools


@pytest.mark.parametrize(
    "module_name",
    [
        "mcp_servers.astrometrics_core.__main__",
        "mcp_servers.wayfinding_core.__main__",
        "mcp_servers.backend.__main__",
    ],
)
def test_entry_point_watches_the_config_file_before_serving(
    module_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server turns on config watching in its start-up step."""
    entry_module = importlib.import_module(module_name)
    watched: list[bool] = []

    class FakeConfiguration:
        """A stand-in configuration that records the watch request."""

        def watch_for_changes(self) -> None:
            """Record that watching was turned on."""
            watched.append(True)

    monkeypatch.setattr(entry_module, "get_configuration", lambda: FakeConfiguration())

    entry_module.prepare()

    assert watched == [True]


CLAIM_PROGRAM = """
import asyncio
import sys

from astrometricslib import Astrometrics, configure_logging, get_configuration
from astrometricslib.foundation.storage import process_locks
from mcp_servers.{package} import __main__ as entry_module

entry_module.configure_logging = lambda *args, **kwargs: None


def serve(name, instructions, registry, before_start=None, **options):
    before_start()
    for tool in sys.argv[1:]:
        asyncio.run(registry.execute(tool, {{}}))


entry_module.run_server = serve
entry_module.main()
print("claims after reading", len(process_locks._library_claims))
Astrometrics(get_configuration()).targets.create("Claim test {package}")
print("claims after a write in a job", len(process_locks._library_claims))
process_locks.claim_library()
print("claims after claiming", len(process_locks._library_claims))
"""
"""Starts a server, runs read tools, writes, then claims. Counts the claims."""


@pytest.mark.parametrize(
    ("package", "read_tools"),
    [
        ("astrometrics_core", ["target_query", "star_query", "jobs_query"]),
        ("wayfinding_core", ["planner_observations_query", "planner_schedules_query"]),
    ],
)
def test_starting_a_server_and_reading_takes_no_library_claim(
    package: str, read_tools: list[str], tmp_path: Path
) -> None:
    """The app can still claim the library while a server is open.

    A claim outside a job lasts until the process ends, so each server runs
    in a process of its own. The claim at the end shows that the count would
    see one.
    """
    environment = os.environ.copy()
    environment["XDG_CACHE_HOME"] = str(tmp_path / "cache")
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", CLAIM_PROGRAM.format(package=package), *read_tools],
        capture_output=True,
        text=True,
        env=environment,
        cwd=Path(__file__).resolve().parents[3],
        timeout=120,
        check=False,
    )
    assert "claims after reading 0" in result.stdout, result.stdout + result.stderr
    assert "claims after a write in a job 0" in result.stdout, result.stdout + result.stderr
    assert "claims after claiming 1" in result.stdout, result.stdout + result.stderr
