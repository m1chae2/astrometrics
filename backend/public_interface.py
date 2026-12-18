"""Purpose: Declare everything the backend lets a client reach.

Description: This module is the one list of the backend's public interface.
It has two parts:

* `RPC_METHODS`, every method the ``/api/rpc`` route answers. The app
  calls them with ``callBackend(method, params)``. The MCP backend server
  and the Electron shell call some of them too.
* `UI_EVENTS`, every event the backend pushes to the app over the
  ``/ws/events`` WebSocket, with what each one means.
* `ROUTES`, the few HTTP and WebSocket routes for what RPC cannot carry:
  the event and terminal WebSockets, the image and FITS file folders, the
  Matplotlib figure pages, and the start-up routes.
* The launcher contract: the names and the choice file that a program which
  starts the backend (a launcher, such as ``simulator.launch``) shares with
  it. The code is in `backend.launch_contract`, which imports only the
  standard library; this module re-exports it, so a launcher imports
  everything it needs from here and starts none of the app.

The RPC router refuses to register a method that is not in `RPC_METHODS`,
and a test checks that every declared method has a handler. Another test
checks that the routes the app mounts are exactly `ROUTES`, and a third that
every event the backend sends is in `UI_EVENTS`. The UI's generated types
(``ui/common/types/backendTypes.ts``) list the same method names, event names
and route paths, so the app cannot call or wait for anything else.
"""

from dataclasses import dataclass
from typing import Literal

# The one Python client for these routes (RPC calls and the readiness check).
# It uses only the standard library, so importing it starts none of the app.
from backend.app_client import AppRpcError, AppUnreachableError, AstrometricsApp
from backend.launch_contract import (
    ACTIVE_SOURCE_VARIABLE,
    CHOICE_FILE_NAME,
    LAUNCH_ERROR_VARIABLE,
    LAUNCH_NOTES_VARIABLE,
    LAUNCHER_VARIABLE,
    MISSING_PROGRAMS_VARIABLE,
    NO_TELESCOPE,
    REAL,
    REAL_CONFIG_HOME_VARIABLE,
    REAL_CONFIG_PATH_VARIABLE,
    REAL_DATA_HOME_VARIABLE,
    REAL_STATE_HOME_VARIABLE,
    RESTART_EXIT_CODE,
    SIMULATED,
    SOURCES,
    SourceChoice,
    choice_file_path,
    normalize_source,
    read_choice,
    write_choice,
)

__all__ = [
    "ACTIVE_SOURCE_VARIABLE",
    "CHOICE_FILE_NAME",
    "LAUNCHER_VARIABLE",
    "LAUNCH_ERROR_VARIABLE",
    "LAUNCH_NOTES_VARIABLE",
    "MISSING_PROGRAMS_VARIABLE",
    "NO_TELESCOPE",
    "REAL",
    "REAL_CONFIG_HOME_VARIABLE",
    "REAL_CONFIG_PATH_VARIABLE",
    "REAL_DATA_HOME_VARIABLE",
    "REAL_STATE_HOME_VARIABLE",
    "RESTART_EXIT_CODE",
    "ROUTES",
    "RPC_METHODS",
    "SIMULATED",
    "SOURCES",
    "UI_EVENTS",
    "AppRpcError",
    "AppUnreachableError",
    "AstrometricsApp",
    "Route",
    "RouteKind",
    "SourceChoice",
    "UiEvent",
    "choice_file_path",
    "normalize_source",
    "read_choice",
    "route_path",
    "write_choice",
]

#: Every RPC method the backend serves, grouped by the part of the app that
#: uses it.
RPC_METHODS: tuple[str, ...] = (
    # System, settings and notifications
    "system:health",
    "system:catalog_status",
    "system:static_mounts",
    "system:frontend_log",
    "system:get_config",
    "system:save_config",
    "system:introspection",
    "system:cameras",
    "system:filters",
    "system:pulse",
    "system:notifications",
    "system:save",
    # Python terminal and its documentation
    "terminal:execute",
    "terminal:get_workspace",
    "terminal:get_preloaded_objects",
    "terminal:get_recent_runs",
    "terminal:completions",
    "terminal:list_recipes",
    "terminal:get_recipe",
    "terminal:list_scripts",
    "terminal:read_script",
    "terminal:save_script",
    "terminal:reset_workspace",
    "terminal:stop",
    "docs:list_topics",
    "docs:search_topics",
    "docs:get_topic",
    # Remote control of the desktop app's screens
    "ui:editor_get",
    "ui:editor_set",
    "ui:navigate",
    "ui:set_selection",
    "ui:inspect_variable",
    # Saves a picture of the desktop app's main window (for the user guides).
    "ui:capture_window",
    # Hand-off of the workspace to a paired phone
    "handoff:get_state",
    "handoff:update_state",
    "handoff:beam",
    "handoff:list_devices",
    "handoff:send_alert",
    "handoff:share_file",
    # Guiding
    "guiding:status",
    "guiding:start",
    "guiding:stop",
    "guiding:capture_frame",
    # Telescope mount, focuser, filter wheel and raw INDI properties
    "telescope:connect",
    "telescope:abort_motion",
    "telescope:apply_promotion_decision",
    "telescope:focus_move",
    "telescope:get_focuser_position",
    "telescope:manual_move",
    "telescope:park",
    "telescope:set_filter",
    "telescope:set_slew_rate",
    "telescope:set_tracking",
    "telescope:slew_coordinates",
    "telescope:slew_target",
    "telescope:status",
    "telescope:sync",
    "telescope:is_syncing",
    "telescope:unpark",
    "telescope:indi_devices",
    "telescope:indi_properties",
    "telescope:set_indi_property",
    # Alignment and tracking history
    "telescope:alignment_start",
    "telescope:alignment_stop",
    "telescope:list_alignment_sessions",
    "telescope:get_session_alignment",
    "telescope:get_cumulative_tracking_data",
    "telescope:sync_logs",
    "telescope:get_performance_envelope",
    # Equipment set-up and control mode
    "observatory:list_cameras",
    "observatory:get_equipment_configuration",
    "observatory:list_configurations",
    "observatory:set_default_configuration",
    "observatory:set_active_camera",
    "observatory:get_active_telescope",
    "observatory:set_active_telescope",
    "observatory:get_source",
    "observatory:set_source",
    "observatory:enter_monitoring_mode",
    "observatory:enter_controller_mode",
    "observatory:record_guider_calibration",
    "observatory:record_focus_model",
    # Ingestion of new frames
    "ingestion:start",
    "ingestion:status",
    "ingestion:scan",
    "ingestion:stats",
    "ingestion:list_files",
    "ingestion:reindex",
    # Stacking and the job list
    "processing:stack",
    "processing:siril_open",
    "processing:cancel",
    "processing:status",
    "processing:delete_job",
    # A target's current stack in one short answer (a read).
    "processing:stack_summary",
    # Makes a stack's preview picture again without restacking (a background
    # job; writes the pictures and the target's processed-image pointer). An
    # optional `stack_path`, or `camera_id` and `focal_length_mm`, names one of
    # the target's stacks by camera and optic; that stack gets its own
    # pictures and the pointer is left alone.
    "processing:remake_preview",
    # What a stack would do with its frames: the frames it would set aside and
    # why, and the darks, flats and bias each exposure group would use (a read;
    # a background job, because it reads every frame).
    "processing:check_stack",
    # The frames the stacker set aside for a target, with the reason (a read).
    "quality:set_aside_frames",
    # A typical frame and a reference star for the viewer's Blink button
    # (a read).
    "quality:choose_blink_pair",
    # Measures a stack and the one before it the same way and compares them
    # (a background job; it records a job and writes no quality rows).
    "quality:measure_stack",
    # Measures a target's light frames and stores the numbers (a write).
    "quality:record_frame_measurements",
    # Stacks some of a target's frames apart from its library stack and
    # measures the noise of each result (writes).
    "processing:measure_noise",
    # Quality measurements: the stored ones, and what each metric means.
    # Parameter names are the library's snake_case names (target_id, not
    # targetId); the router drops names it does not know.
    "quality:query",
    "quality:metrics",
    "quality:resolve_rows",
    # The job history. `detail="warnings"` lists the warnings one job detected.
    "jobs:query",
    # Astrometry, photometry and spectroscopy analysis.
    # `analyze_image` takes `target_id`, `image_files`, `filter_name`, `type`
    # and an optional `stages` (a list from the library's selectable stages;
    # omitted, the backend chooses as the Analyze Target button does). An
    # optional `stack_path` (the file of one of the target's stacks) names the
    # stack to analyze; a path that is no stack of the target is refused with
    # the target's stacks. Left out, each stage takes the newest stack of its
    # kind. An optional `camera_id` and `focal_length_mm` choose the target's
    # stack of that camera and optic instead. An optional `force` runs
    # astrometry on a stack whose star names are current (an unchanged stack
    # is skipped without it).
    "analysis:analyze_image",
    "analysis:get_results",
    "analysis:cancel",
    # Runs the astrometry run on one stack (`target_id`, `stack_path`, optional
    # `force`) as its own job; the run names the stack's stars last.
    # `get_stack_identification` gives the stack's labels with `hasPhotometry`,
    # `hasSpectroscopy`, `namedCount`, `photometryCount`, `spectroscopyCount`
    # and `noPlateSolution`, and its `objects`
    # (galaxies, nebulae and groups with their ellipse in picture pixels and
    # on the sky; an empty list for a stack made before objects were kept).
    # The labels sit on the stack's processed picture (moved by its crop
    # corner); `on_stack: true` keeps them on the stack's own pixels, for a
    # viewer that draws the stack file.
    "analysis:identify_stack",
    "analysis:get_stack_identification",
    # Target library
    "target:list",
    "target:get",
    "target:create",
    "target:update",
    "target:delete",
    "target:add_data",
    "target:send_to_phone",
    "target:refresh",
    # A target's frames and every stack it has (images and spectra, newest
    # first): `stacks` entries have `stackedImage`, `configurationKey`,
    # `configurationId`, `camera`, `focalLengthMm`, `filter`, `framesStacked`,
    # `isSpectrum`, `createdAt` and `isDefaultConfiguration`.
    "target:get_files",
    "target:get_frame_statuses",
    "target:put_back_frames",
    "target:get_camera_index",
    "target:get_frames",
    "target:get_frames_grouped",
    "target:get_frame_header",
    # Star library
    "astronomy:list",
    "astronomy:count",
    "astronomy:target_data_availability",
    "astronomy:spectral_class_summary",
    "astronomy:get",
    "astronomy:save",
    "astronomy:delete",
    "astronomy:analyze_periodicity",
    "astronomy:get_overlay_stars",
    "astronomy:get_status",
    "astronomy:visible",
    # Planetarium
    "planetarium:get_sources",
    "planetarium:get_targets",
    "planetarium:get_visibility",
    "planetarium:get_observer_location",
    "planetarium:get_catalog_sources",
    "planetarium:list_catalog_drivers",
    "planetarium:get_deep_catalog_status",
    "planetarium:get_constellation_lines",
    "planetarium:get_counts",
    "planetarium:get_galaxy_targets",
    "stars:query_filtered",
    "planetarium:get_stack_pictures",
    # Camera capture
    "imaging:capture",
    "imaging:stop_capture",
    # Images and FITS files
    # `list_pictures` (`target_id`) lists every stretched FITS picture of a
    # target, newest first: `path`, `kind` ("black and white" or "color"),
    # `configurationKey`, `camera`, `focalLengthMm`, `stackPath` and
    # `modifiedTime`.
    "images:list_pictures",
    "images:get_target_frame",
    "images:get_light_frame_data",
    "images:convert_fits",
    "images:measure_star_profile",
    "images:map_position",
    "images:measure_detections",
    "images:delete",
    "images:last",
    # Calibration frames
    "calibration:measure_sensor_noise",
    "calibration:measure_frames",
    # Mosaics
    "mosaic:preview",
    "mosaic:create",
    # Night plan and observation packages: read them, edit them, tick a
    # checklist item. A session write sends the `plan:changed` event; a package
    # write sends the `packages:changed` event.
    "plan:current_session",
    "plan:list_packages",
    "plan:package_for_target",
    "plan:create_package",
    "plan:edit_package",
    "plan:refresh_suggestions",
    "plan:tick_checklist_item",
    # Quality advice and night history (all reads)
    "advisory:target_report",
    "advisory:tonight",
    "advisory:star_shapes",
    "advisory:depth_goal",
    "advisory:set_depth_goal",
    "history:nights",
    "history:night_quality",
    "history:target_changes",
    "history:live_session_status",
    "observatory:safety_status",
    "calibration:query",
    "calibration:assess",
    # Sequencer queue
    "sequencer:get_queue",
    "sequencer:create_plan",
    "sequencer:add",
    "sequencer:remove",
    "sequencer:reorder",
    "sequencer:begin",
    "sequencer:pause",
    "sequencer:abort",
    "sequencer:modify",
)


@dataclass(frozen=True)
class UiEvent:
    """One event the backend pushes to the app over ``/ws/events``.

    Attributes
    ----------
    name : `str`
        The event's action name, as the app receives it.
    meaning : `str`
        What happened, in one sentence.
    """

    name: str
    meaning: str


#: Every event the backend pushes to the app. The app listens for these by
#: name (``socketClient.on('action', ...)``). A test checks that every event
#: the backend code sends is listed here.
UI_EVENTS: tuple[UiEvent, ...] = (
    UiEvent(
        "catalog:changed", "The stellar catalog was written to somewhere, so cached star lists are stale."
    ),
    UiEvent(
        "quality:measured",
        "A frame measurement job stored new quality rows. The payload is "
        "{targetId, framesMeasured, rowsWritten, observingNightIds}.",
    ),
    UiEvent(
        "library:frames_updated",
        "A frame sync (the Download Frames button, an automatic download or an AI tool) copied new frames "
        "into the library, before they are measured. The payload is "
        "{targetId, framesAdded, isCalibration}, where isCalibration is true when the sync was of a "
        "calibration folder (bias, dark or flat) and not a target.",
    ),
    UiEvent(
        "calibration:measured",
        "The background measuring of new dark and bias frames (it starts after an ingest or a calibration "
        "folder sync) has ended. The payload is empty. The calibration library reads the set health again.",
    ),
    UiEvent(
        "library:guiding_updated",
        "A guide log sync (the sync button or the automatic download) stored guiding samples. The "
        "payload is {nightIds, samplesStored}, where nightIds lists the observing nights the samples "
        "belong to. Past-night guiding views read again.",
    ),
    UiEvent(
        "plan:changed",
        "A write changed the night plan. The payload is {sessionId, revision, changed}, where "
        "revision is the plan revision now stored and changed lists the kind of each change.",
    ),
    UiEvent(
        "packages:changed",
        "A write created, edited, reopened, dismissed, brought back, re-framed, deleted or promoted an "
        "observation package, or a suggestion refresh ran. The payload is {packageId, targetId, kind, "
        "revision}; kind says which, and a promotion has no revision. After a refresh, kind is "
        '"refreshed", packageId and targetId are null, and the payload adds the counts added, updated, '
        "deleted, completed, reverted and checklistItemsAdded, and the ids deletedPackageIds (suggestions "
        "removed) and completedPackageIds.",
    ),
    UiEvent("system_state_update", "The mount, processing jobs or health status changed."),
    UiEvent("log", "A backend log line, for the app's log panel."),
    UiEvent("handoff", "The shared workspace state changed, such as the selected target."),
    UiEvent("navigate-mode", "Another client asked the app to switch to a screen."),
    UiEvent("inspect-variable", "Another client asked the terminal to show a variable."),
    UiEvent(
        "capture-window",
        "Another client asked the desktop app to save a picture of its main window. The payload is "
        "{path}, the PNG file to write; Electron checks it before saving.",
    ),
    UiEvent("device_alert", "A device needs attention; shown on a paired phone."),
    UiEvent("terminal:agent_exec", "An AI agent ran code in the terminal."),
    UiEvent("terminal:plot_generated", "The terminal made a plot to show."),
    UiEvent("editor:sync", "The script editor's text was replaced by another client."),
    UiEvent("scripts:changed", "A user script was saved, so the User Scripts list is out of date."),
)

#: The kinds of route: a plain HTTP route, a WebSocket, or a folder of files.
RouteKind = Literal["http", "websocket", "files"]


@dataclass(frozen=True)
class Route:
    """One HTTP route, WebSocket or file folder the backend serves.

    Attributes
    ----------
    name : `str`
        A short camelCase name. The UI's generated route constants use it.
    path : `str`
        The path as FastAPI writes it, with ``{name}`` for a path part.
    kind : `RouteKind`
        ``"http"``, ``"websocket"`` or ``"files"``.
    purpose : `str`
        What the route is for, in one sentence.
    optional : `bool`
        `True` when the app mounts the route only if its folder exists or
        differs from another folder already mounted.
    """

    name: str
    path: str
    kind: RouteKind
    purpose: str
    optional: bool = False


#: Every route the app mounts.
ROUTES: tuple[Route, ...] = (
    Route("rpc", "/api/rpc", "http", "Answers every RPC method in RPC_METHODS."),
    Route("ready", "/api/ready", "http", "Says whether start-up warm-up has finished."),
    Route("sessionToken", "/api/session-token", "http", "Gives the WebSocket token to the app."),
    Route("pairingInfo", "/api/pairing-info", "http", "Tells a companion phone how to connect."),
    Route("root", "/", "http", "Says the backend is running."),
    Route("eventsSocket", "/ws/events", "websocket", "Streams live events and telemetry to the app."),
    Route(
        "rpcSocket",
        "/ws/rpc",
        "websocket",
        "Carries app requests without the browser's limit of 6 at a time.",
    ),
    Route("terminalSocket", "/ws/terminal", "websocket", "Runs the plain Python terminal."),
    Route("figureSocket", "/ws/figure/{figure_id}", "websocket", "Drives one interactive Matplotlib figure."),
    Route("figureScript", "/figure/mpl.js", "http", "Serves the Matplotlib figure script."),
    Route("figurePage", "/figure/{figure_id}", "http", "Serves the page of one interactive figure."),
    Route("figureDownload", "/figure/{figure_id}/download.{fmt}", "http", "Downloads a figure as an image."),
    Route(
        "staticFrames",
        "/static/frames",
        "files",
        "Serves raw frames, then stacks, by their path in the frames folder.",
        optional=True,
    ),
    Route("staticLibrary", "/static", "files", "Serves files by their path in the library folder."),
    Route("figureStatic", "/mpl_static", "files", "Serves Matplotlib's figure styles.", optional=True),
    Route("figureImages", "/_images", "files", "Serves Matplotlib's toolbar icons.", optional=True),
    Route(
        "figurePageImages",
        "/figure/_images",
        "files",
        "Serves Matplotlib's toolbar icons to a figure page.",
        optional=True,
    ),
)


def route_path(name: str) -> str:
    """Give the path of a declared route.

    Parameters
    ----------
    name : `str`
        The route's `Route.name`.

    Returns
    -------
    path : `str`
        The route's path.

    Raises
    ------
    KeyError
        If no route has that name.
    """
    for route in ROUTES:
        if route.name == name:
            return route.path
    raise KeyError(name)
