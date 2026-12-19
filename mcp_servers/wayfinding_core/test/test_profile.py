"""Purpose: Tests for the wayfindinglib-core server's tool profile.

Description: The server must offer an AI client only read-only tools. These
tests check that the committed manifest covers every tool the server
registers, and that the profile offers no tool that commands a
device, writes data, or is marked dropped.
"""

from mcp_servers.common.app_job_tools import LIVE_STATUS_TOOLS
from mcp_servers.common.profile import load_manifest
from mcp_servers.common.tool_registry import ToolRegistry
from mcp_servers.wayfinding_core.definition import MANIFEST_PATH


def _profile_copy(registry: ToolRegistry) -> ToolRegistry:
    """Copy the registry and apply the profile to the copy.

    Parameters
    ----------
    registry : `ToolRegistry`
        The full registry.

    Returns
    -------
    copy : `ToolRegistry`
        A registry holding only the tools the profile may use.
    """
    copy = ToolRegistry()
    copy.tools = dict(registry.tools)
    copy.apply_profile(MANIFEST_PATH)
    return copy


def test_manifest_covers_every_registered_tool(registry: ToolRegistry) -> None:
    """A new public method is not served until it is in the manifest."""
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest is not None
    registered = set(registry.tools)
    assert registered - set(manifest["tools"]) == set(), "Tools missing from the manifest"
    assert set(manifest["tools"]) - registered == set(), "Manifest entries with no tool"


def test_profile_offers_no_device_command_or_writer(registry: ToolRegistry) -> None:
    """Hardware commands, writers and dropped tools are all withheld."""
    copy = _profile_copy(registry)
    manifest = load_manifest(MANIFEST_PATH)
    assert copy.tools
    for name in copy.tools:
        entry = manifest["tools"][name]
        assert entry["tool_class"] in ("observe", "compute", "ingest", "process"), name
        assert entry["category"] != "observatory-control", name
    for name in ("observatory_mount_slew", "observatory_mount_park", "observatory_imaging_capture_image"):
        assert name not in copy.tools


def test_the_live_status_tools_are_served_by_the_backend_server(registry: ToolRegistry) -> None:
    """The tools that read live device state are not offered by this server."""
    assert not set(LIVE_STATUS_TOOLS) & set(registry.tools)
    assert not set(LIVE_STATUS_TOOLS) & set(load_manifest(MANIFEST_PATH)["tools"])
