"""Purpose: Declare everything the backend lets a client reach.

Description: This module is the one list of the backend's public interface.
It has two parts:

* `RPC_METHODS`, every method the ``/api/rpc`` route answers. The app
  calls them with ``callBackend(method, params)``. The MCP backend server
  and the Electron shell call some of them too.
* `UI_EVENTS`, every event the backend pushes to the app over the
  ``/ws/events`` WebSocket, with what each one means.
* `ROUTES`, the few HTTP and WebSocket routes for what RPC cannot carry:
  the event and request WebSockets, the image and FITS file folders, and the
  start-up routes.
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
    REAL_CACHE_HOME_VARIABLE,
    REAL_CONFIG_HOME_VARIABLE,
    REAL_CONFIG_PATH_VARIABLE,
    REAL_DATA_HOME_VARIABLE,
    REAL_STATE_HOME_VARIABLE,
    RESTART_EXIT_CODE,
    SETUP_COMMAND_VARIABLE,
    SETUP_RESTART_EXIT_CODE,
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
    "DISPLAYS",
    "LAUNCHER_VARIABLE",
    "LAUNCH_ERROR_VARIABLE",
    "LAUNCH_NOTES_VARIABLE",
    "MISSING_PROGRAMS_VARIABLE",
    "NO_TELESCOPE",
    "REAL",
    "REAL_CACHE_HOME_VARIABLE",
    "REAL_CONFIG_HOME_VARIABLE",
    "REAL_CONFIG_PATH_VARIABLE",
    "REAL_DATA_HOME_VARIABLE",
    "REAL_STATE_HOME_VARIABLE",
    "RESTART_EXIT_CODE",
    "ROUTES",
    "RPC_METHODS",
    "SETUP_COMMAND_VARIABLE",
    "SETUP_RESTART_EXIT_CODE",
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

#: The app's displays, in screen order. The one list: ``ui:show`` accepts
#: these names, ``ui:get_displays`` returns them, and the generated
#: ``DISPLAYS`` and ``DisplayName`` in ``ui/common/types/backendTypes.ts``
#: type the window's panels against them.
DISPLAYS: tuple[str, ...] = (
    "Image Viewer",
    "Astronomy Manager",
    "Planetarium",
    "Image Processing",
    "Observatory Manager",
    "Observation Manager",
)

#: Every RPC method the backend serves, grouped by the part of the app that
#: uses it.
RPC_METHODS: tuple[str, ...] = (
    # System, settings and notifications
    "system:health",
    "system:catalog_status",
    "system:programs",
    "system:static_mounts",
    "system:frontend_log",
    "system:get_config",
    "system:can_locate",
    "system:locate",
    "system:save_config",
    "system:cameras",
    "system:filters",
    "system:notifications",
    "system:save",
    # A script's call of a public library method, run on the backend's own
    # `Astrometrics` or `Wayfinder` (`library`, a dotted `path`, `args` and
    # `kwargs`); the app client offers it as `app.astrometrics` and
    # `app.wayfinder`
    "library:call",
    # Documentation topics
    "docs:get_topic",
    # Remote control of the desktop app's screens
    # Opens a screen and selects a target or star (ui:show); reads the
    # selection; saves a picture of the app window.
    "ui:show",
    "ui:get_displays",
    "ui:get_selection",
    "ui:save_screenshot",
    "ui:set_selection",
    # Saves a picture of the desktop app's main window (for the user guides).
    "ui:capture_window",
    # Hand-off of the workspace to a paired phone
    "handoff:get_state",
    "handoff:update_state",
    # A phone's access (the key shown in Settings). `get_access`
    # reads; `create_key` makes or replaces the key; `remove_key` deletes it.
    # All answer {key, hostName, address, port}. A phone uses `/ws/events` and
    # `/ws/rpc` with that key (see `PHONE_CLOSED_METHODS`).
    "phone:get_access",
    "phone:create_key",
    "phone:remove_key",
    # Guiding
    "guiding:status",
    "guiding:start",
    "guiding:stop",
    "guiding:capture_frame",
    # Telescope mount, focuser, filter wheel and raw INDI properties
    "telescope:abort_motion",
    "telescope:focus_move",
    "telescope:get_focuser_position",
    "telescope:manual_move",
    "telescope:park",
    "telescope:refocus",
    "telescope:set_filter",
    "telescope:set_slew_rate",
    "telescope:set_tracking",
    "telescope:slew_coordinates",
    "telescope:slew_target",
    "telescope:status",
    "telescope:sync",
    "telescope:is_syncing",
    "telescope:unpark",
    "telescope:warm_camera",
    "telescope:indi_devices",
    "telescope:indi_properties",
    "telescope:set_indi_property",
    # Alignment, and the logs of the telescope computer
    "telescope:alignment_start",
    "telescope:alignment_stop",
    "telescope:sync_logs",
    # Equipment set-up and control mode
    "observatory:list_cameras",
    "observatory:get_equipment_configuration",
    "observatory:list_configurations",
    "observatory:set_default_configuration",
    "observatory:set_active_camera",
    "observatory:get_active_telescope",
    "observatory:set_active_telescope",
    # The keep-out zones of the equipment in use: blocked parts of the sky,
    # each `{azimuth_start_deg, azimuth_end_deg, min_clear_altitude_deg}`.
    # `set_horizon_zones` takes `zones`, replaces the whole list and refuses
    # an overlap; `clear_horizon_zones` empties it. Both answer
    # `{zones, previous, backup}`, where `backup` is a file with the previous
    # list.
    "observatory:get_horizon_zones",
    "observatory:set_horizon_zones",
    "observatory:clear_horizon_zones",
    # The sky that trees and houses leave open (a read): every cell clear,
    # thin, blocked, unknown or below the telescope's minimum altitude (also
    # given as `min_altitude_deg`), with the spots of the newest skyline scan
    # and those a running scan has still to look at. `view` is `even` (the
    # default) or `raw`. `skyline:map_changed` says when to read it again.
    "observatory:get_skyline_map",
    "observatory:get_source",
    "observatory:set_source",
    "observatory:set_up_simulator",
    # The step of the telescope computer's setup that needs your password:
    # `get` answers `{command, can_open_terminal}`, `open` opens a terminal
    # with the command on the computer that runs the backend.
    "observatory:get_computer_setup",
    "observatory:open_computer_setup",
    "observatory:enter_monitoring_mode",
    "observatory:enter_controller_mode",
    # Ingestion of new frames
    "ingestion:start",
    "ingestion:status",
    "ingestion:scan",
    "ingestion:stats",
    "ingestion:list_files",
    "ingestion:reindex",
    # Stacking and the job list
    "processing:stack",
    "processing:cancel",
    "processing:status",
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
    # The signal and exposure chart of one stack (`target_id`, `stack_path`),
    # or why there is none (a read).
    "processing:stacking_gain",
    # The frames the stacker set aside for a target, with the reason (a read).
    "quality:set_aside_frames",
    # A typical frame and a reference star for the viewer's Blink button
    # (a read).
    "quality:choose_blink_pair",
    # Measures a stack and the one before it the same way and compares them
    # (a background job; it records a job and writes no quality rows).
    "quality:measure_stack",
    # The stored measurements of a target. Parameter names are the library's
    # snake_case names (target_id, not target_id); the router refuses a
    # name it does not know.
    "quality:query",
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
    "target:lookup",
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
    "target:get_frames_grouped",
    "target:get_frame_header",
    # Star library
    "astronomy:list",
    "astronomy:count",
    "astronomy:target_data_availability",
    "astronomy:get",
    "astronomy:delete",
    "astronomy:analyze_periodicity",
    "astronomy:get_overlay_stars",
    "astronomy:visible",
    # Planetarium
    "planetarium:get_sources",
    "planetarium:get_targets",
    "planetarium:get_visibility",
    # The Sun's place a day before, at and a day after `time` (a read).
    "planetarium:get_sun",
    "planetarium:get_observer_location",
    "planetarium:get_catalog_sources",
    "planetarium:get_deep_catalog_status",
    "planetarium:get_constellation_lines",
    "planetarium:get_counts",
    "planetarium:get_galaxy_targets",
    "planetarium:get_detected_field_objects",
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
    "images:last_quality",
    # Calibration frames
    "calibration:measure_sensor_noise",
    # The panels of a mosaic
    "mosaic:preview",
    # The plan of a night: tonight's schedule and the observations. A write to
    # the schedule sends the `plan:changed` event, a write to an observation
    # `observations:changed`.
    "plan:current_schedule",
    "plan:edit_schedule",
    "plan:add_to_tonight",
    "plan:arrange_schedule",
    "plan:get_clouds",
    "plan:list_observations",
    "plan:create_observation",
    "plan:plan_again",
    "plan:edit_observation",
    # How the equipment did on past nights, and what it normally manages (all
    # reads)
    "performance:query",
    "performance:get",
    "performance:query_newest_alignments",
    "performance:get_limits",
    # Quality advice (reads)
    "observatory:safety_status",
    "calibration:query",
    # The observing session, the run of tonight's schedule. `begin` also goes
    # on
    # after a pause, and `status` reads the state that the
    # `system_state_update` event carries as `session`. While a session runs,
    # every other telescope and camera command is refused.
    "sequencer:begin",
    "sequencer:pause",
    "sequencer:skip",
    "sequencer:stop",
    "sequencer:status",
    "sequencer:take_darks",
    "sequencer:finish",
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
        "{target_id, frames_measured, observing_night_ids}.",
    ),
    UiEvent(
        "library:picture_arrived",
        "A new picture was copied while a frame sync still runs, before it is measured. Last Image reads "
        "again. The payload is empty.",
    ),
    UiEvent(
        "library:frames_updated",
        "A frame sync (the Download Frames button, an automatic download or an AI tool) ended, with new "
        "frames in the library and measured. The payload is "
        "{target_id, frames_added, is_calibration}, where is_calibration is true when the sync was of a "
        "calibration folder (bias, dark or flat) and not a target.",
    ),
    UiEvent(
        "skyline:map_changed",
        "The skyline scan wrote its map or stopped writing it, or new pictures showed more open sky. The "
        "Planetarium reads the map again. The payload is empty.",
    ),
    UiEvent(
        "library:guiding_updated",
        "A guide log sync (the sync button or the automatic download) stored guiding samples. The "
        "payload is {night_ids, samples_stored}, where night_ids lists the observing nights the samples "
        "belong to. Past-night guiding views read again.",
    ),
    UiEvent(
        "plan:changed",
        "A write changed a night's schedule. The payload is {schedule_id, revision, changed}, where "
        "revision is the revision now stored and changed lists the kind of each change.",
    ),
    UiEvent(
        "observations:changed",
        "A write created, edited, deleted, dismissed, brought back or planned an observation, or a "
        "suggestion refresh ran. The payload is {observation_id, target_id, kind, revision}; kind says "
        'which. After a refresh, kind is "refreshed", observation_id and target_id are null, and the '
        "payload adds the counts added, updated, deleted, recorded and checklist_items_added, and "
        "deleted_observation_ids (the suggestions removed).",
    ),
    UiEvent(
        "library:changed",
        "Library data changed through a write of the backend, such as a target, star or setting edit. The "
        "payload is {domain, reason}. The domain is targets, stars, settings or jobs (any data may be "
        "new); the reason is the RPC method, or library:claimed. The views showing that data read it again.",
    ),
    UiEvent(
        "job:ended",
        "A job ended, whichever program ran it. It is sent once for each job, and nothing else tells of "
        "it. The payload is the job's full record, as jobs:query gives it. Any library data may be new, "
        "above all that of the job's target.",
    ),
    UiEvent(
        "system_state_update",
        "The mount, processing jobs, health status, library claim, alerts or observing session changed. "
        "The processing part lists the running jobs, as "
        "jobs:query gives them. The session part is what sequencer:status answers. The library part "
        "says whether another program holds the library (the backend can then only read) and who. "
        "The alerts part lists {id, kind, message, since} for what the user must act on now. It is null "
        "until the telescope was read once after a start of the backend; the apps then change nothing.",
    ),
    UiEvent("log", "A backend log line, for the app's log panel."),
    UiEvent("handoff", "The shared workspace state changed, such as the selected target."),
    UiEvent("navigate-mode", "Another client asked the app to switch to a screen."),
    UiEvent(
        "capture-window",
        "Another client asked the desktop app to save a picture of its main window. The payload is "
        "{path}, the PNG file to write; Electron checks it before saving.",
    ),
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
    Route("sessionToken", "/api/session-token", "http", "Gives the token to the app on this computer."),
    Route("pairingInfo", "/api/pairing-info", "http", "Tells a companion phone where to connect."),
    Route("root", "/", "http", "Says the backend is running."),
    Route("eventsSocket", "/ws/events", "websocket", "Streams live events and telemetry to the app."),
    Route(
        "rpcSocket",
        "/ws/rpc",
        "websocket",
        "Carries app requests without the browser's limit of 6 at a time.",
    ),
    Route(
        "staticFrames",
        "/static/frames",
        "files",
        "Serves raw frames, then stacks, by their path in the frames folder.",
        optional=True,
    ),
    Route("staticLibrary", "/static", "files", "Serves files by their path in the library folder."),
)


#: The RPC methods a phone may not call. It may call every other one. A script
#: call (``library:call``) runs almost any library function. The phone key
#: calls are closed so that someone who copied the key cannot replace it and
#: lock the owner's phone out. The setup terminal opens on the computer that
#: runs the backend, where a phone's user cannot type.
PHONE_CLOSED_METHODS: frozenset[str] = frozenset({
    "library:call",
    "observatory:open_computer_setup",
    "phone:get_access",
    "phone:create_key",
    "phone:remove_key",
})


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
