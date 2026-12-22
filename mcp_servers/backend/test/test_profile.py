"""Purpose: Tests for the astrometrics-backend MCP server's tool profile.

Description: The backend server must not offer an AI client the code runner
or the generic RPC call. These tests check that the committed manifest covers
every tool the server registers, and that the profile offers
only the reviewed backend tools and the job tools that start work in the app.
"""

from mcp_servers.backend.definition import MANIFEST_PATH, build_registry
from mcp_servers.common.app_job_tools import APP_JOB_TOOLS
from mcp_servers.common.profile import load_manifest


def test_backend_manifest_covers_every_registered_tool() -> None:
    """A new backend tool is not served until it is in the manifest."""
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest is not None
    assert set(build_registry().tools) == set(manifest["tools"])


def test_profile_gets_only_the_reviewed_backend_tools() -> None:
    """The generic RPC call is withheld."""
    registry = build_registry()
    registry.apply_profile(MANIFEST_PATH)
    served = set(registry.tools)
    assert served == {
        "app_status",
        "app_controls",
        "docs_get",
        "terminal_add_script",
        "observatory_equipment_get_status",
        "observatory_guiding_get_status",
        "observatory_mount_get_status",
        "observatory_safety_get_status",
        "review_nights_get_live_status",
        *APP_JOB_TOOLS,
    }
    # The interim block of the imaging status still holds.
    assert "observatory_imaging_get_status" in registry.withheld
    assert "backend_call_rpc" in registry.withheld
