"""Purpose: Say what the wayfindinglib-core MCP server offers.

Description: The server reflects the public methods of `Wayfinder`. The
tools turn the client's ids into library objects (a target, a star) and its
frame filters into a frame choice before the call.
``observatory`` has seven groups, so each group gets its own prefix, such as
``observatory_performance_get``; its own methods are ``observatory_run`` and
the like. ``planner`` has a method of its own, ``planner_suggest``, and four
objects, and ``review`` has two, each with a prefix of its own, such as
``planner_packages_get`` and ``review_nights_get``. The server's manifest,
``tool_manifest.json`` in this folder, decides which tools a profile may use.
"""

from pathlib import Path

from mcp_servers.common.app_job_tools import APP_JOB_TOOLS, LIVE_STATUS_TOOLS
from mcp_servers.common.reflection import ClientLimits, register_reflected_tools
from mcp_servers.common.tool_registry import ToolRegistry
from wayfindinglib import Wayfinder

SERVER_NAME = "wayfindinglib-core"
"""The server's name in the client configurations."""

MANIFEST_PATH = Path(__file__).resolve().parent / "tool_manifest.json"
"""The reviewed list of this server's tools."""

OBSERVATORY_GROUPS = ("mount", "imaging", "guiding", "remote", "safety", "equipment", "performance")
"""The groups of `Wayfinder.observatory`."""

PLANNER_GROUPS = ("packages", "observations", "sky", "catalogs")
"""The groups of `Wayfinder.planner`."""

REVIEW_CHILDREN = ("nights", "targets")
"""The objects of `Wayfinder.review` that hold its reads."""

BRANCH_PREFIXES = {
    "observatory": "observatory",
    **{f"observatory.{child}": f"observatory_{child}" for child in OBSERVATORY_GROUPS},
    "planner": "planner",
    **{f"planner.{group}": f"planner_{group}" for group in PLANNER_GROUPS},
    **{f"review.{child}": f"review_{child}" for child in REVIEW_CHILDREN},
}
"""Sub-API of `Wayfinder` -> the prefix of its tools' names."""

SOURCES_DEFAULT_STARS = 100
"""How many stars one ``planner_catalogs_query_sources`` call lists when the
client gives no limit. The library lists every match by default."""

SOURCES_MAXIMUM_STARS = 300
"""Most stars one ``planner_catalogs_query_sources`` call lists for an AI
client."""

PERFORMANCE_DEFAULT_NIGHTS = 10
"""How many nights one ``observatory_performance_query`` call lists when the
client gives no limit. The library lists every night by default."""

PERFORMANCE_MAXIMUM_NIGHTS = 50
"""Most nights one ``observatory_performance_query`` call lists for an AI
client."""

CLIENT_LIMITS = {
    "observatory_performance_query": ClientLimits(
        maximums={"limit": PERFORMANCE_MAXIMUM_NIGHTS}, defaults={"limit": PERFORMANCE_DEFAULT_NIGHTS}
    ),
    "planner_catalogs_query_sources": ClientLimits(
        maximums={"limit": SOURCES_MAXIMUM_STARS}, defaults={"limit": SOURCES_DEFAULT_STARS}
    ),
}
"""By tool name, the reply caps an AI client gets."""


def build_registry() -> ToolRegistry:
    """Build the registry with every tool this server can offer.

    Returns
    -------
    registry : `ToolRegistry`
        All tools, before a profile removes any. Path arguments are checked
        against the library folders. The tools in `APP_JOB_TOOLS` and
        `LIVE_STATUS_TOOLS` are left out: the astrometrics-backend server
        serves them, so the app runs their work as its own job and the
        backend, the only owner of the hardware, reads the live state.
    """
    registry = ToolRegistry(sandbox_paths=True)
    register_reflected_tools(
        registry,
        Wayfinder(),
        BRANCH_PREFIXES,
        skip=[*APP_JOB_TOOLS, *LIVE_STATUS_TOOLS],
        limits=CLIENT_LIMITS,
    )
    return registry
