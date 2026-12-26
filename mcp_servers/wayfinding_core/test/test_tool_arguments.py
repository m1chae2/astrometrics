"""Purpose: Tests for how wayfindinglib-core tools take client arguments.

Description: The tools pass a client's JSON arguments to the `Wayfinder`
methods as they are. These tests check that a coordinate dictionary and an
ISO time with an offset work, and that no tool asks the client whether to
record a job. The library's own tests check the conversions themselves.
"""

from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration
from mcp_servers.common.tool_registry import ToolRegistry

pytestmark = pytest.mark.anyio


def test_server_only_parameters_are_hidden_from_registered_tool_schemas(registry: ToolRegistry) -> None:
    """Clients are not asked whether to record a job; every run records one."""
    schema = registry.tools["planner_catalogs_predict_deep_catalog"]["tool_def"].input_schema
    assert "register_job" not in schema["properties"]
    assert "magnitude_max" in schema["properties"]


async def test_visibility_accepts_coordinates_and_an_offset_time(
    registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Visibility runs with a coordinate dictionary and a local ISO time."""
    # A made-up site: without one the backend of the tool has no sky to report.
    site = SimpleNamespace(latitude_deg=40.0, longitude_deg=-105.0, elevation_m=1500.0)
    monkeypatch.setattr(AppConfiguration, "get_observatory_site", lambda _config: site)
    result = await registry.execute(
        "planner_sky_get_visibility",
        {
            "objects": [{"id": "M 52", "ra_deg": 351.2, "dec_deg": 61.59}],
            "time": "2026-10-02T22:00:00-06:00",
        },
    )
    assert "M 52" in result[0].text
    assert "altitude_deg" in result[0].text
    assert "2026-10-03T04:00:00Z" in result[0].text
