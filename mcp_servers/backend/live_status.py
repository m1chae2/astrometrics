"""Purpose: The AI tools that read live device state, through the backend.

Description: The status of the mount, the camera, the guider, the safety
rules and the equipment, and the status of the night in progress, come from
the devices and from the logs the observatory computer writes. Only the
running backend owns the hardware (and the library's writer claim), so a
separate server process cannot read them. Each tool here calls the
backend's ``library:call`` method, which runs the same `Wayfinder` method on
the backend's own instance and answers with plain data. The tools keep the
names the ``wayfindinglib-core`` server gave them, and
`mcp_servers.common.app_job_tools.LIVE_STATUS_TOOLS` makes that server leave
them out.

The tools need the running backend. When it is not running, a call fails
with "Could not connect to the backend"; nothing is read in this process
instead.
"""

from typing import Any

from mcp_servers.backend.definition import ToolFunction, execute_rpc, tool
from mcp_servers.common.app_job_tools import LIVE_STATUS_TOOLS

LIVE_TOOL_SPECS: list[tuple[str, str, dict[str, Any], ToolFunction]] = []
"""The live status tools: name, description, argument schema and function.
`mcp_servers.backend.definition.build_registry` registers them."""

_INCLUDE = {"type": "array", "items": {"type": "string"}}


def _make_tool(name: str, description: str, properties: dict[str, Any]) -> None:
    """Register one live status tool.

    Parameters
    ----------
    name : `str`
        The tool's name, a key of `LIVE_STATUS_TOOLS`.
    description : `str`
        What the tool does, shown to the client.
    properties : `dict` [`str`, `Any`]
        The JSON schema of the tool's arguments.
    """
    path = LIVE_STATUS_TOOLS[name]

    async def read_live_status(**arguments: Any) -> Any:
        """Run the method in the backend.

        Returns
        -------
        status : `Any`
            The method's result as plain data.
        """
        kwargs = {key: value for key, value in arguments.items() if value is not None}
        return await execute_rpc("library:call", {"library": "wayfinder", "path": path, "kwargs": kwargs})

    tool(
        name,
        description + " Runs in the app's backend, which must be running.",
        {
            "type": "object",
            "properties": properties,
        },
        specs=LIVE_TOOL_SPECS,
    )(read_live_status)


_make_tool(
    "observatory_equipment_get_status",
    "Read the equipment profile, the site and the device connections.",
    {
        "include": {
            **_INCLUDE,
            "description": (
                "Sections to read: telescope, camera, guide_scope, guide_camera, camera_profiles, "
                "configuration, observer_location, commissioning_runs, indi_devices and indi_properties "
                "(needs device_name). Most of them when omitted."
            ),
        },
        "device_name": {"type": "string", "description": "The INDI device to inspect, for indi_properties."},
    },
)
_make_tool(
    "observatory_guiding_get_status",
    "Read the saved guider models, and the guiding going on now.",
    {
        "include": {
            **_INCLUDE,
            "description": (
                "Sections to read: calibration, spectrum_analysis, plate_scale and live (whether guiding "
                "runs, its RMS error and newest samples). The first three when omitted."
            ),
        },
    },
)
_make_tool(
    "observatory_imaging_get_status",
    "Read the filter wheel, the focuser, the camera and the focus model.",
    {
        "include": {
            **_INCLUDE,
            "description": (
                "Sections to read: filters, current_filter, focuser, camera, focus_model and capture. "
                "All of them when omitted."
            ),
        },
    },
)
_make_tool(
    "observatory_mount_get_status",
    "Read the mount's position, tracking and connection (and its pier side, parked state and ambient "
    "temperature and humidity).",
    {},
)
_make_tool(
    "observatory_safety_get_status",
    "Read the safety rules, weather verdict, enclosure and delegation policy.",
    {
        "include": {
            **_INCLUDE,
            "description": (
                "Sections to read: rule_set, assessment, enclosure, enclosure_state, delegation_policy and "
                "divergence (needs capability). Every section but divergence when omitted."
            ),
        },
        "capability": {
            "type": "string",
            "description": "The capability whose agreement evidence to summarize.",
        },
    },
)
_make_tool(
    "review_nights_get_live_status",
    (
        "Report how the current observing session is going, right now: it reads the newest Ekos analyze log "
        "and KStars text log, and reports the guiding accuracy over the last few minutes, the latest "
        "exposures with any that look ruined, each dither and whether it worked, guiding excursions, "
        "the pier side, the camera temperature, and exposure counts. With include it adds sections of "
        "tonight's Ekos "
        "record, such as autofocus_runs, aborted_captures, guide_state_events, mount_state_events, "
        "align_events and mount_positions. The log records when a capture aborted but not why."
    ),
    {
        "window_min": {"type": "number", "description": "Length of the recent-guiding window, in minutes."},
        "force": {
            "type": "boolean",
            "description": "Copy the newest logs from the observatory computer first.",
        },
        "include": {
            **_INCLUDE,
            "description": (
                "Sections to add: captures, aborted_captures, autofocus_runs, align_events, "
                "guide_state_events, mount_state_events, temperatures and mount_positions."
            ),
        },
    },
)
