"""Purpose: Tests for the astrometricslib-core MCP server's tool list.

Description: Checks that the server reflects the expected `Astrometrics`
methods with their documented arguments, never offers a delete method, that
its committed manifest covers every tool, that the profile gets
no writer or device command, and that a picture comes back to the
client as an image.
"""

import asyncio
import base64
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from PIL import Image

from astrometricslib import Camera, JobSummary, ObservatoryConfiguration, Telescope, Visualization
from astrometricslib.arguments import Page
from mcp_servers.astrometrics_core.definition import CLIENT_LIMITS, MANIFEST_PATH, build_registry
from mcp_servers.common.profile import load_manifest
from mcp_servers.common.reflection import register_reflected_tools
from mcp_servers.common.tool_registry import MAXIMUM_REPLY_BYTES, ToolRegistry

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Run the asynchronous tests in this module on asyncio only.

    Returns
    -------
    backend : `str`
        ``"asyncio"``.
    """
    return "asyncio"


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    """Build the server's registry once for the module.

    Returns
    -------
    registry : `ToolRegistry`
        Every tool, before a profile removes any.
    """
    return build_registry()


def test_the_main_sub_apis_are_reflected(registry: ToolRegistry) -> None:
    """Tools of the top-level and nested sub-APIs are registered."""
    names = set(registry.tools)
    for name in (
        "target_query",
        "target_create",
        "visualization_render",
        "visualization_plot_image",
        "jobs_get_checks",
        "star_query",
        "processing_stacking_compare",
        "quality_records_query",
        "quality_records_get_metrics",
        "calibration_query",
        "typegen_contract_validator",
    ):
        assert name in names, name


def test_delete_methods_are_never_offered_as_tools(registry: ToolRegistry) -> None:
    """Deleting is left to the app's own UI, so no delete tool is reflected."""
    names = set(registry.tools)
    assert not [name for name in names if "_delete" in name or name.startswith("delete")]
    assert "target_update" in names


async def test_a_reflected_tool_runs(registry: ToolRegistry) -> None:
    """Running a reflected tool returns text content."""
    reply = await registry.execute("target_query", {})
    assert reply
    assert reply[0].type == "text"


def test_frame_quality_has_the_documented_arguments(registry: ToolRegistry) -> None:
    """`quality_frames_measure` takes a frame choice and optional settings."""
    schema = registry.tools["quality_frames_measure"]["tool_def"].input_schema
    assert set(schema["properties"]) == {
        "frames",
        "include",
        "trend_frames",
        "trend_threshold_pct",
        "bias_level_adu",
        "predict_exposure_s",
    }
    assert schema.get("required") == ["frames"]


def test_jobs_query_has_the_documented_arguments(registry: ToolRegistry) -> None:
    """`jobs_query` takes the documented filters, none required."""
    schema = registry.tools["jobs_query"]["tool_def"].input_schema
    assert set(schema["properties"]) == {
        "target",
        "job_type",
        "status",
        "active",
        "until",
        "limit",
        "offset",
    }
    assert not schema.get("required")


def test_jobs_tools_keep_ai_answers_small(registry: ToolRegistry) -> None:
    """`jobs_query` caps jobs and `jobs_get_log` caps log lines."""
    assert registry.tools["jobs_query"]["tool_def"].input_schema["properties"]["limit"]["maximum"] == 50
    log_schema = registry.tools["jobs_get_log"]["tool_def"].input_schema
    assert log_schema["properties"]["limit"]["maximum"] == 200
    assert log_schema["required"] == ["job"]


def test_manifest_covers_every_registered_tool(registry: ToolRegistry) -> None:
    """Every registered tool has a manifest entry, and none is stale."""
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest is not None
    registered = set(registry.tools)
    assert registered - set(manifest["tools"]) == set(), "Tools missing from the manifest"
    assert set(manifest["tools"]) - registered == set(), "Manifest entries with no tool"


def test_profile_offers_no_writer_or_device_command(registry: ToolRegistry) -> None:
    """The manifest keeps writers, device commands and code out."""
    copy = ToolRegistry()
    copy.tools = dict(registry.tools)
    copy.apply_profile(MANIFEST_PATH)
    manifest = load_manifest(MANIFEST_PATH)
    assert copy.tools
    for name in copy.tools:
        entry = manifest["tools"][name]
        assert entry["tool_class"] in ("observe", "compute", "ingest", "process", "develop", "author"), name
        assert entry["disposition"] == "keep", name


def test_a_rendered_frame_reaches_the_client_as_an_image(tmp_path: Path) -> None:
    """`visualization_render` replies with a PNG and its description."""
    generator = np.random.default_rng(1)
    data = generator.normal(1000.0, 20.0, (200, 300)).astype(np.float32)
    data[100, 150] = 50000.0
    frame = tmp_path / "frame.fits"
    fits.PrimaryHDU(data).writeto(frame)

    copy = ToolRegistry()
    copy.register("view", "View a frame.")(lambda: Visualization(None, None).render(str(frame)))
    content = asyncio.run(copy.execute("view", {}))

    assert content[0].type == "image"
    assert content[0].mime_type == "image/png"
    assert Image.open(BytesIO(base64.b64decode(content[0].data))).size[0] > 0
    description = json.loads(content[1].text)
    assert description["full_width_px"] == 300
    assert "picture" not in description


def test_render_takes_the_image_as_a_path(registry: ToolRegistry) -> None:
    """The image is sent as a path; the overlays are on the figure tool."""
    tool = registry.tools["visualization_render"]
    schema = tool["tool_def"].input_schema
    assert schema["properties"]["image"]["type"] == "string"
    assert schema["required"] == ["image"]
    assert "overlays" in registry.tools["visualization_plot_image"]["tool_def"].input_schema["properties"]


def test_a_large_jobs_request_is_refused_before_the_method_runs(registry: ToolRegistry) -> None:
    """Too many jobs gets an error reply."""
    content = asyncio.run(registry.execute("jobs_query", {"limit": 51}))
    assert "invalid_argument" in content[0].text


def test_a_jobs_list_leaves_out_the_stored_numbers() -> None:
    """`jobs_query` empties the large fields; `jobs_get` keeps them."""
    job = JobSummary(id="a", job_type="stacking", status="completed", output_metrics={"stars": 42})
    api = SimpleNamespace(jobs=SimpleNamespace(query=lambda limit=None: Page.of([job]), get=lambda: job))
    copy = ToolRegistry()
    register_reflected_tools(copy, api, {"jobs": "jobs"}, limits=CLIENT_LIMITS)

    listed = json.loads(asyncio.run(copy.execute("jobs_query", {}))[0].text)
    whole = json.loads(asyncio.run(copy.execute("jobs_get", {}))[0].text)

    assert listed["items"][0]["id"] == "a" and listed["items"][0]["output_metrics"] is None
    assert whole["output_metrics"] == {"stars": 42}


def test_an_equipment_list_can_read_each_cameras_profile() -> None:
    """``fields`` with ``camera.profile`` gives the sensor facts as JSON."""
    camera = Camera(
        id="c", name="ZWO ASI 533MM Pro", pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008
    )
    telescope = Telescope(id="t", name="Lens", focal_length_mm=135)
    configuration = ObservatoryConfiguration(id="setup", telescope=telescope, camera=camera)
    api = SimpleNamespace(equipment=SimpleNamespace(query=lambda: Page.of([configuration])))
    copy = ToolRegistry()
    register_reflected_tools(copy, api, {"equipment": "equipment"}, limits=CLIENT_LIMITS)

    reply = json.loads(asyncio.run(copy.execute("equipment_query", {"fields": ["camera.profile"]}))[0].text)

    assert reply["items"][0]["id"] == "setup"
    assert reply["items"][0]["camera"]["profile"]["is_generic_fallback"] is False


def test_the_quality_root_replaces_the_diagnostics_tools(registry: ToolRegistry) -> None:
    """Quality tools are named ``quality_*``; none is ``diagnostics_*``."""
    names = set(registry.tools)
    assert not [name for name in names if name.startswith("diagnostics_")]
    assert {"quality_frames_measure", "processing_stacking_compare"} <= names
    assert "quality_check_spectral_frames" not in names


def test_the_stored_quality_query_has_the_documented_arguments(registry: ToolRegistry) -> None:
    """`quality_records_query` offers the stored-read filters, all optional."""
    schema = registry.tools["quality_records_query"]["tool_def"].input_schema
    assert set(schema["properties"]) == {
        "metric",
        "level",
        "target",
        "night",
        "camera",
        "telescope",
        "since",
        "until",
        "latest_only",
        "variant",
        "library_only",
        "limit",
        "offset",
    }
    assert not schema.get("required")


async def test_quality_metrics_reply_is_json_under_the_size_limit(registry: ToolRegistry) -> None:
    """The metric list fits one reply; the levels are a list of names."""
    reply = await registry.execute("quality_records_get_metrics", {"checkpoint": "frame"})
    assert len(reply[0].text.encode()) < MAXIMUM_REPLY_BYTES
    specs = json.loads(reply[0].text)
    assert specs
    for spec in specs:
        assert spec["checkpoint"] == "frame"
        assert isinstance(spec["levels"], list)
        assert all(isinstance(level, str) for level in spec["levels"])
        assert isinstance(spec["decisions"], list)
    one = json.loads(
        (await registry.execute("quality_records_get_metric", {"name": specs[0]["name"]}))[0].text
    )
    assert one["name"] == specs[0]["name"]


def test_quality_metrics_offers_optional_arguments(registry: ToolRegistry) -> None:
    """`quality_records_get_metrics` takes an optional `checkpoint`."""
    schema = registry.tools["quality_records_get_metrics"]["tool_def"].input_schema
    assert set(schema["properties"]) == {"checkpoint"}
    assert not schema.get("required")


def test_star_query_lists_a_page_of_stars_for_an_ai_client(registry: ToolRegistry) -> None:
    """`star_query` lists 50 stars unless asked, and refuses more than 200."""
    schema = registry.tools["star_query"]["tool_def"].input_schema
    assert schema["properties"]["limit"]["maximum"] == 200
    assert "uses 50 when it is left out" in schema["properties"]["limit"]["description"]
    content = asyncio.run(registry.execute("star_query", {"limit": 201}))
    assert "invalid_argument" in content[0].text


def test_star_query_takes_a_sky_circle_as_plain_numbers(registry: ToolRegistry) -> None:
    """`star_query` offers a circle in plain numbers, not near or radius."""
    properties = registry.tools["star_query"]["tool_def"].input_schema["properties"]
    assert {"ra_deg", "dec_deg", "radius_deg"} <= set(properties)
    assert "near" not in properties
    assert "radius" not in properties


def test_the_circle_numbers_become_a_position_and_an_angle() -> None:
    """The tool builds the library's `near` and `radius` from degrees."""
    from mcp_servers.common.reflection import circle_arguments

    arguments = circle_arguments(
        "star_query", {"ra_deg": 299.9, "dec_deg": 22.72, "radius_deg": 2.1, "limit": 5}
    )
    assert arguments["limit"] == 5
    assert "ra_deg" not in arguments
    assert arguments["near"].ra.deg == pytest.approx(299.9)
    assert arguments["near"].dec.deg == pytest.approx(22.72)
    assert arguments["radius"].to_value("deg") == pytest.approx(2.1)
    assert circle_arguments("star_query", {"limit": 5}) == {"limit": 5}


@pytest.mark.parametrize(
    "arguments",
    [
        {"ra_deg": 10.0},
        {"ra_deg": 10.0, "dec_deg": 5.0},
        {"ra_deg": 360.0, "dec_deg": 5.0, "radius_deg": 1.0},
        {"ra_deg": -1.0, "dec_deg": 5.0, "radius_deg": 1.0},
        {"ra_deg": 10.0, "dec_deg": 91.0, "radius_deg": 1.0},
        {"ra_deg": 10.0, "dec_deg": -90.5, "radius_deg": 1.0},
        {"ra_deg": 10.0, "dec_deg": 5.0, "radius_deg": 0.0},
        {"ra_deg": 10.0, "dec_deg": 5.0, "radius_deg": -2.0},
        {"ra_deg": "ten", "dec_deg": 5.0, "radius_deg": 1.0},
    ],
)
def test_a_bad_sky_circle_is_refused(registry: ToolRegistry, arguments: dict) -> None:
    """A partial circle, or a number out of range, is an invalid argument."""
    content = asyncio.run(registry.execute("star_query", arguments))
    assert "invalid_argument" in content[0].text


def test_star_query_still_refuses_near_and_radius(registry: ToolRegistry) -> None:
    """The library's own circle arguments cannot be sent by a client."""
    content = asyncio.run(registry.execute("star_query", {"radius": 1.0}))
    assert "invalid_argument" in content[0].text
