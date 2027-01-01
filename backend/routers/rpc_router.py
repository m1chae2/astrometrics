"""Single-action JSON-RPC 2.0 router for the high-level interface backend.

Routes every RPC call through the one ``POST /api/rpc`` route. Each method
must be declared in `backend.public_interface.RPC_METHODS`; this module
only says which container service method serves it.
"""

import contextlib
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from astrometricslib.exceptions import ConfigurationError, ErrorInfo, to_error_info
from astrometricslib.jobs import log_context, new_request_id
from backend.container import container
from backend.public_interface import RPC_METHODS
from backend.rpc_inputs import check_inputs, handler_function
from backend.services.infrastructure import phone_motion, session_auth
from backend.services.infrastructure.frontend_log import log_frontend_message
from backend.services.infrastructure.heavy_lane import run_heavy, run_sky, unless_given_up, user_call
from backend.services.infrastructure.rpc_timing import RpcTiming
from backend.services.observatory.session_rules import connects_device
from backend.services.rpc_protocol import (
    RPCMethodNotFoundError,
    RPCRequest,
    encode_rpc_success_body,
    make_rpc_error_response,
)

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/api", tags=["rpc"])

#: The declared method names, checked by `RPCHandlerRegistry.register`.
_DECLARED_METHODS = frozenset(RPC_METHODS)

#: The handler of each RPC method. A pair names a container service (a
#: dotted name reaches a nested object, such as
#: ``wayfinder.planner.schedules``) and the method to call on it.
HANDLERS: dict[str, Callable[..., Any] | tuple[str, str]] = {
    # System, settings and notifications
    "system:health": ("maintenance_service", "check_health"),
    "system:catalog_status": ("stellar_service", "offline_catalog_status"),
    "system:programs": ("settings_service", "get_programs"),
    "system:static_mounts": ("settings_service", "get_static_mounts"),
    "system:frontend_log": log_frontend_message,
    "system:get_config": ("config_service", "get_all_config"),
    "system:can_locate": ("location_service", "is_available"),
    "system:locate": ("location_service", "locate"),
    "system:save_config": ("settings_service", "save_config"),
    "system:cameras": ("config_service", "get_available_cameras"),
    "system:filters": ("filter_service", "get_available_filters"),
    "system:notifications": ("notification_service", "get_notifications"),
    "system:save": ("target_service", "save_targets"),
    # A script's call of a public library method, run on the backend's own
    # `Astrometrics` or `Wayfinder` (the one writer and hardware owner).
    # Reached through `app.astrometrics` and `app.wayfinder` of the app
    # client. The AI's profile withholds it.
    "library:call": ("library_call_service", "call"),
    # Documentation topics, read by the AI's `docs_get` tool
    "docs:get_topic": ("documentation_service", "get_doc_topic"),
    # Remote control of the desktop app's screens
    "ui:show": ("handoff_service", "show"),
    "ui:get_displays": ("handoff_service", "get_displays"),
    "ui:get_selection": ("app_selection_service", "get_app_selection"),
    "ui:save_screenshot": ("handoff_service", "save_screenshot"),
    # What is picked in Image Processing, read by scripts and the AI.
    "ui:set_selection": ("app_selection_service", "set_selection"),
    # Waits (up to 10 s) until the desktop app has saved the window picture.
    "ui:capture_window": ("handoff_service", "capture_window"),
    # Hand-off of the workspace to a paired phone
    "handoff:get_state": ("handoff_service", "get_state"),
    "handoff:update_state": ("handoff_service", "update_state"),
    # A phone's access: its key and how to reach this computer
    "phone:get_access": ("phone_access_service", "get_access"),
    "phone:create_key": ("phone_access_service", "create_key"),
    "phone:remove_key": ("phone_access_service", "remove_key"),
    # Guiding. `guiding:capture_frame` takes one guide-camera picture; it is
    # not the continuous loop `guiding:start` runs.
    "guiding:status": ("guiding_service", "get_status"),
    "guiding:start": ("guiding_service", "start_guiding"),
    "guiding:stop": ("guiding_service", "stop_guiding"),
    "guiding:capture_frame": ("guiding_service", "capture_frame"),
    # Telescope mount, focuser, filter wheel and raw INDI properties. The
    # service answers True for a command the library accepted.
    "telescope:abort_motion": ("telescope_service", "abort_motion"),
    "telescope:focus_move": ("telescope_service", "focus_move"),
    "telescope:get_focuser_position": ("telescope_service", "get_focuser_position"),
    "telescope:refocus": ("telescope_service", "refocus"),
    "telescope:warm_camera": ("telescope_service", "warm_camera"),
    "telescope:manual_move": ("telescope_service", "manual_move"),
    "telescope:park": ("target_imaging_executor", "park_telescope"),
    "telescope:set_filter": ("telescope_service", "set_filter"),
    "telescope:set_slew_rate": ("telescope_service", "set_slew_rate"),
    "telescope:set_tracking": ("telescope_service", "set_tracking"),
    # The UI sends RA in hours; the service sends degrees.
    "telescope:slew_coordinates": ("telescope_service", "slew_coordinates"),
    "telescope:slew_target": ("telescope_service", "slew_target"),
    # The service writes the mount position as text and adds the guiding
    # history and alignment state to `observatory.get_status`. It reuses
    # the background loop's last poll while that is fresh.
    "telescope:status": ("telescope_service", "get_recent_status"),
    # Frame syncs and their running state belong to the backend's
    # SyncService, which takes the UI's `object_id`.
    "telescope:sync": ("sync_service", "start_sync"),
    "telescope:is_syncing": ("sync_service", "is_syncing"),
    "telescope:unpark": ("telescope_service", "unpark_telescope"),
    "telescope:indi_devices": ("indi_diagnostics_service", "get_devices"),
    "telescope:indi_properties": ("indi_diagnostics_service", "get_properties"),
    "telescope:set_indi_property": ("indi_diagnostics_service", "set_property"),
    # Alignment and tracking history
    "telescope:alignment_start": ("alignment_service", "start_alignment"),
    "telescope:alignment_stop": ("alignment_service", "cancel_alignment"),
    "telescope:sync_logs": ("sync_service", "sync_telescope_logs"),
    # Equipment set-up and control mode
    "observatory:list_cameras": ("equipment_service", "list_camera_profiles"),
    "observatory:get_equipment_configuration": ("equipment_service", "get_equipment_configuration"),
    "observatory:list_configurations": ("equipment_service", "list_configurations"),
    "observatory:set_default_configuration": ("equipment_service", "set_default_configuration"),
    "observatory:set_active_camera": ("equipment_service", "set_active_camera"),
    "observatory:get_active_telescope": ("equipment_service", "get_active_telescope"),
    "observatory:set_active_telescope": ("equipment_service", "set_active_telescope"),
    "observatory:get_horizon_zones": ("equipment_service", "get_horizon_zones"),
    "observatory:set_horizon_zones": ("equipment_service", "set_horizon_zones"),
    "observatory:clear_horizon_zones": ("equipment_service", "clear_horizon_zones"),
    "observatory:get_skyline_map": ("skyline_map_service", "get_skyline_map"),
    "observatory:safety_status": ("equipment_service", "get_safety_status"),
    "observatory:get_source": ("observatory_source_service", "get_source"),
    "observatory:set_source": ("observatory_source_service", "set_source"),
    "observatory:set_up_simulator": ("observatory_source_service", "set_up_simulator"),
    "observatory:get_computer_setup": ("computer_setup_service", "get_setup"),
    "observatory:open_computer_setup": ("computer_setup_service", "open_terminal"),
    "observatory:enter_monitoring_mode": ("equipment_service", "enter_monitoring_mode"),
    "observatory:enter_controller_mode": ("equipment_service", "enter_controller_mode"),
    # Ingestion of new frames
    "ingestion:start": ("ingestion_service", "start_ingestion_by_args"),
    "ingestion:status": ("ingestion_service", "get_ingestion_status"),
    "ingestion:scan": ("ingestion_service", "scan_remote_targets_rpc"),
    "ingestion:stats": ("ingestion_service", "get_remote_stats"),
    "ingestion:list_files": ("ingestion_service", "list_remote_files"),
    "ingestion:reindex": ("ingestion_service", "start_reindex"),
    # Stacking and the job list
    "processing:stack": ("image_processing_service", "stack_target"),
    "processing:cancel": ("image_processing_service", "cancel_processing_jobs"),
    "processing:status": ("image_processing_service", "get_processing_status"),
    # A short answer about a target's current stack, read from the numbers the
    # stacking stage saved with it. Nothing is measured and nothing is written.
    # A target with no saved stack summary raises `NotFoundError`.
    "processing:stack_summary": ("stack_review_service", "get_stack_summary"),
    # Makes a stack's preview picture again from the stack that is there. It
    # takes about a minute, so the service starts it as a background job and
    # answers at once with the result or the job to follow. A write (pictures
    # and the target's processed-image pointer), so the AI's read-only
    # profile withholds it.
    "processing:remake_preview": ("stack_review_service", "start_preview_remake"),
    # What a stack would do with its frames: which it would set aside and why,
    # and which darks, flats and bias each exposure group would use. It reads
    # every frame, so the service runs it as a background job. Nothing is
    # stacked, moved, stored or saved.
    "processing:check_stack": ("stack_review_service", "start_stack_check"),
    # The signal and exposure chart of one stack, from stored numbers. Nothing
    # is measured or written.
    "processing:stacking_gain": ("stacking_gain_service", "get_stacking_gain"),
    # The frames the stacker set aside for a target, each with the reason.
    # Nothing is moved, measured or written.
    "quality:set_aside_frames": ("target_service", "get_set_aside_frames"),
    # A typical frame and a reference star for the viewer's Blink button
    # (a read).
    "quality:choose_blink_pair": ("quality_measurement_service", "choose_blink_pair"),
    # Compares a target's stack with the previous one. A failed plate solve can
    # take about ten minutes, so the service starts it as a background job.
    "quality:measure_stack": ("stack_review_service", "start_stack_comparison"),
    # The stored measurements of a target, as a plain list of rows (a read).
    "quality:query": ("quality_measurement_service", "query_measurements"),
    # The job history, read-only. `detail="warnings"` lists the warnings one
    # job detected, from the stored quality rows that carry its id.
    "jobs:query": ("job_history_service", "query"),
    # Photometry and spectroscopy analysis
    "analysis:analyze_image": ("analysis_orchestrator", "run_analysis"),
    "analysis:get_results": ("analysis_orchestrator", "get_analysis_results"),
    "analysis:cancel": ("analysis_orchestrator", "cancel_analysis"),
    "analysis:identify_stack": ("analysis_orchestrator", "identify_stack"),
    "analysis:get_stack_identification": ("analysis_orchestrator", "get_stack_identification"),
    # Target library
    "target:list": ("target_service", "get_all_targets_list"),
    "target:get": ("target_service", "send_targets"),
    "target:create": ("target_service", "send_new_target"),
    "target:lookup": ("target_service", "lookup_target"),
    "target:update": ("target_service", "update_target"),
    "target:delete": ("target_service", "delete_target"),
    "target:add_data": ("target_service", "add_target_data"),
    "target:send_to_phone": ("target_service", "send_to_phone"),
    "target:refresh": ("target_service", "refresh_target_images_by_id"),
    "target:get_files": ("target_service", "get_file_list"),
    # Each frame's state (included, not stacked yet, set aside), with reasons.
    "target:get_frame_statuses": ("target_service", "get_frame_statuses"),
    # Moves chosen set-aside frames back into the target (a user action).
    "target:put_back_frames": ("target_service", "put_back_frames"),
    "target:get_camera_index": ("target_service", "get_camera_index"),
    "target:get_frames_grouped": ("target_service", "get_frame_stats_grouped"),
    "target:get_frame_header": ("target_service", "get_frame_header"),
    # Star library
    "astronomy:list": ("stellar_service", "get_displayable_stellar_object_summaries"),
    "astronomy:count": ("stellar_service", "count_displayable_stellar_objects"),
    "astronomy:target_data_availability": ("stellar_service", "get_target_data_availability"),
    "astronomy:get": ("stellar_service", "get_object_fuzzy_by_id"),
    "astronomy:delete": ("stellar_service", "delete_object"),
    "astronomy:analyze_periodicity": ("stellar_service", "analyze_periodicity"),
    "astronomy:get_overlay_stars": ("stellar_service", "get_astrometry_overlay_stars"),
    "astronomy:visible": ("stellar_service", "list_visible_targets"),
    # Planetarium
    "planetarium:get_sources": ("stellar_service", "get_sources"),
    "planetarium:get_targets": ("stellar_service", "get_planetarium_targets"),
    "planetarium:get_visibility": ("stellar_service", "get_visibility"),
    "planetarium:get_sun": ("stellar_service", "get_sun_places"),
    "planetarium:get_observer_location": ("telescope_service", "get_observer_location"),
    "planetarium:get_catalog_sources": ("stellar_service", "get_online_catalog_sources"),
    "planetarium:get_deep_catalog_status": ("stellar_service", "deep_catalog_status"),
    "planetarium:get_constellation_lines": ("stellar_service", "get_constellation_lines"),
    "planetarium:get_counts": ("stellar_service", "get_planetarium_counts"),
    "planetarium:get_galaxy_targets": ("stellar_service", "get_galaxy_targets"),
    "planetarium:get_detected_field_objects": ("stellar_service", "get_detected_field_objects"),
    "stars:query_filtered": ("stellar_service", "query_filtered_stars"),
    "planetarium:get_stack_pictures": ("stellar_service", "get_stack_sky_pictures"),
    # Camera capture
    "imaging:capture": ("imaging_service", "capture_sequence"),
    "imaging:stop_capture": ("imaging_service", "stop_capture"),
    # Images and FITS files
    "images:list_pictures": ("image_service", "list_pictures"),
    "images:get_target_frame": ("image_service", "get_target_frame_by_id"),
    "images:get_light_frame_data": ("image_service", "get_light_frame_data_by_id"),
    "images:convert_fits": ("image_service", "convert_fits"),
    "images:measure_star_profile": ("image_service", "measure_star_profile"),
    "images:map_position": ("image_service", "map_position"),
    "images:measure_detections": ("image_service", "measure_detections"),
    "images:delete": ("image_service", "delete_images"),
    "images:last": ("image_service", "get_last_image"),
    "images:last_quality": ("image_service", "get_last_image_quality"),
    # Calibration frames
    # Measures a camera setting's gain and read noise from the library's
    # flat and bias frames. With `save` true it writes the camera profile in
    # the config (after a backup), so the AI's read-only profile withholds it.
    "calibration:measure_sensor_noise": ("calibration_service", "measure_sensor_noise"),
    # The panels of a mosaic
    "mosaic:preview": ("mosaic_service", "preview_mosaic"),
    # The plan of a night. `plan:current_schedule` reads tonight's schedule and
    # `plan:list_observations` the observations, planned, suggested and past.
    # A write to the schedule sends the `plan:changed` event, a write to an
    # observation `observations:changed`; a stale `expected_revision` answers
    # with the `conflict` error and the current revision in its details.
    "plan:current_schedule": ("plan_service", "read_current_schedule"),
    "plan:edit_schedule": ("plan_service", "edit_schedule"),
    "plan:add_to_tonight": ("plan_service", "add_to_tonight"),
    "plan:arrange_schedule": ("plan_service", "arrange_schedule"),
    "plan:get_clouds": ("cloud_forecast_service", "get_clouds"),
    "plan:list_observations": ("plan_service", "read_observations"),
    "plan:create_observation": ("plan_service", "create_observation"),
    "plan:plan_again": ("plan_service", "plan_again"),
    "plan:edit_observation": ("plan_service", "edit_observation"),
    # How the equipment did on past nights, and what it normally manages
    "performance:query": ("performance_service", "query"),
    "performance:get": ("performance_service", "get"),
    "performance:query_newest_alignments": ("performance_service", "query_newest_alignments"),
    "performance:get_limits": ("performance_service", "get_limits"),
    "calibration:query": ("calibration_service", "query"),
    # Running tonight's schedule
    "sequencer:begin": ("target_imaging_executor", "begin_imaging"),
    "sequencer:pause": ("target_imaging_executor", "pause_imaging"),
    "sequencer:skip": ("target_imaging_executor", "skip_target"),
    "sequencer:stop": ("target_imaging_executor", "stop_imaging"),
    "sequencer:status": ("target_imaging_executor", "current_state"),
    "sequencer:take_darks": ("target_imaging_executor", "take_darks"),
    "sequencer:finish": ("target_imaging_executor", "finish_observation"),
}

#: Methods that spend seconds of pure Python work on a large library: they
#: scan every night, target, frame or catalog row. Python lets one thread run
#: Python code at a time (the global interpreter lock), so every extra busy
#: thread adds a wait of up to 5 ms each time the event loop or a light call
#: needs the lock. Thirty such calls at once, as when a view opens, made a
#: call that takes a millisecond wait more than a second (TPM run
#: 20261106-205416). These methods therefore share the places of the heavy lane
#: (`HEAVY_LANE_SLOTS` in `heavy_lane`) and the others run freely. Add a
#: method here when a trace shows it busy for more than about 100 ms of CPU.
#: Only reads belong here: one that still waits for its place is skipped when
#: the app gives up on it (`run_in_lane`).
HEAVY_METHODS = frozenset({
    "performance:query",
    "performance:get",
    "performance:query_newest_alignments",
    "performance:get_limits",
    "astronomy:list",
    "astronomy:visible",
    "target:get",
    "target:get_frames_grouped",
    "planetarium:get_sources",
    "planetarium:get_catalog_sources",
    "stars:query_filtered",
    "processing:stacking_gain",
})

#: The heavy methods that read the sky map. Together they get one place
#: (`heavy_lane.run_sky`).
SKY_METHODS = frozenset({"planetarium:get_sources", "planetarium:get_catalog_sources"})

#: Heavy methods that are light when they name one record: the parameter
#: that names it. ``target:get`` lists every target when no ``target_id`` is
#: given, and reads one target record when it is.
LIGHT_WHEN_NAMED = {"target:get": "target_id"}


#: Methods the app calls on a timer while it is idle (telescope status and
#: the observatory source and active telescope, every 5 s in the logs). They
#: do not count as user activity for the start-up warm-ups
#: (`heavy_lane.wait_for_quiet_heavy_lane`): an idle app would otherwise keep
#: the warm-up waiting until its 30 s limit. Keep this list small.
POLLED_METHODS = frozenset({
    "telescope:status",
    "observatory:get_source",
    "observatory:get_active_telescope",
})


async def run_in_lane(method: str, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run blocking work in a worker thread, in the lane the method belongs to.

    Parameters
    ----------
    method : `str`
        The RPC method name, which picks the lane.
    function : callable
        The blocking function.
    *args, **kwargs
        Passed to `function`.

    Returns
    -------
    result : `~typing.Any`
        What `function` returns.

    Notes
    -----
    The call's wait for a worker and its run time are written to the
    ``backend.rpc_timing`` log when that log is on (`rpc_timing`).
    """
    heavy = method in HEAVY_METHODS and not kwargs.get(LIGHT_WHEN_NAMED.get(method, ""))
    timing = RpcTiming(method, "heavy" if heavy else "light")
    timed = timing.wrap(function)
    # Every call but the timer polls tells the warm-ups the app is busy.
    activity = contextlib.nullcontext() if method in POLLED_METHODS else user_call()
    try:
        async with activity:
            if heavy:
                # A write is never skipped, whatever lane it is in.
                if method not in LIBRARY_WRITE_METHODS and method not in SETTING_WRITE_METHODS:
                    timed = unless_given_up(timed)
                run = run_sky if method in SKY_METHODS else run_heavy
                return await run(timed, *args, **kwargs)
            return await run_in_threadpool(timed, *args, **kwargs)
    finally:
        timing.report()


class RPCHandlerRegistry:
    """Registry that maps each RPC method name to the code that serves it.

    Every method must be declared in `backend.public_interface.RPC_METHODS`.
    A handler is either a ``(service_name, method_name)`` pair naming a
    container service, or a plain function.
    """

    def __init__(self) -> None:
        """Build the registry and register every handler."""
        self._handlers: dict[str, Callable[..., Any] | tuple[str, str]] = {}
        self._register_handlers()

    def register(self, method: str, handler: Callable[..., Any] | tuple[str, str]) -> None:
        """Register the handler for one declared RPC method.

        Parameters
        ----------
        method : `str`
            The JSON-RPC method name.
        handler : callable or `tuple`
            Callable or ``(service_name, method_name)`` tuple mapping
            to a container service and method.

        Raises
        ------
        ValueError
            If the method is not declared in
            `backend.public_interface.RPC_METHODS`.
        """
        if method not in _DECLARED_METHODS:
            raise ValueError(f"RPC method {method!r} is not declared in backend/public_interface.py")
        self._handlers[method] = handler

    def _register_handlers(self) -> None:
        """Register the handler of every declared method."""
        for method, handler in HANDLERS.items():
            self.register(method, handler)

    async def execute(self, method: str, params: dict[str, Any]) -> Any:
        """Execute the handler registered or reflected for a method.

        Resolves the explicitly registered handler. A service name may be
        dotted, such as ``wayfinder.observatory``, to reach a nested object.
        Checks for coroutines and awaits them if necessary.

        Parameters
        ----------
        method : `str`
            The JSON-RPC method key.
        params : `dict`
            Key-value parameters to bind to the handler's signature.

        Returns
        -------
        result : `~typing.Any`
            The return value of the invoked handler.

        Raises
        ------
        ConfigurationError
            If the service or method a registration names is not set up
            in the container.
        RPCMethodNotFoundError
            If no handler is registered for `method`.

        Notes
        -----
        Raises `InvalidArgumentError` if a parameter is unknown, missing or
        of a wrong type (`check_inputs`).
        """
        # First, try to resolve via explicitly registered handlers
        handler = None
        if method in self._handlers:
            val = self._handlers[method]
            if isinstance(val, tuple):
                service_name, method_name = val
                service = container
                for part in service_name.split("."):
                    service = getattr(service, part, None)
                if not service:
                    raise ConfigurationError(
                        f"Service '{service_name}' not found or initialized in Container"
                    )
                handler = getattr(service, method_name, None)
                if not handler:
                    raise ConfigurationError(f"Method '{method_name}' not found on service '{service_name}'")
            else:
                handler = val

        if not handler:
            raise RPCMethodNotFoundError(f"Method '{method}' not found in RPC registry")

        kwargs = check_inputs(method, handler_function(self._handlers[method]), params)

        if inspect.iscoroutinefunction(handler):
            result = await RpcTiming(method, "event-loop").run_coroutine(handler(**kwargs))
        else:
            result = await run_in_lane(method, handler, **kwargs)

        return result


# Singleton Registry Instance
rpc_registry = RPCHandlerRegistry()

#: The RPC methods that write the library, each with the kind of data it
#: changes. While another program holds the library claim the backend refuses
#: them at once, with an error that names the holder. After one succeeds, the
#: backend sends the app the ``library:changed`` event with that kind
#: (``domain``), so the screens showing that data read it again. A value of
#: `None` means the method sends no event of its own here: a background job
#: that announces its result when it ends (see `startup.publish_running_jobs`),
#: or a write whose service already sends a more exact event
#: (``plan:changed``, ``observations:changed``, ``quality:measured``,
#: ``library:frames_updated``).
LIBRARY_WRITE_METHODS: dict[str, str | None] = {
    # Targets and their frames
    "target:create": "targets",
    "target:update": "targets",
    "target:delete": "targets",
    "target:add_data": "targets",
    "target:refresh": "targets",
    "target:put_back_frames": "targets",
    "images:delete": "targets",
    # Stars
    "astronomy:delete": "stars",
    # Jobs that write: they announce their result when they end
    "processing:stack": None,
    "processing:remake_preview": None,
    "analysis:analyze_image": None,
    "analysis:identify_stack": None,
    "ingestion:start": None,
    "ingestion:reindex": None,
    "quality:measure_stack": None,
    # Quality and calibration
    "calibration:measure_sensor_noise": None,
    # Planning and control records (the services send their own events)
    "plan:edit_schedule": None,
    "plan:add_to_tonight": None,
    "plan:arrange_schedule": None,
    "plan:create_observation": None,
    "plan:plan_again": None,
    "plan:edit_observation": None,
}

#: The RPC methods that change a setting (a file, not the library database).
#: They need no library claim, and each sends the ``library:changed`` event
#: with the domain ``settings``.
SETTING_WRITE_METHODS: frozenset[str] = frozenset({
    "system:save_config",
    "observatory:set_default_configuration",
    "observatory:set_active_camera",
    "observatory:set_active_telescope",
    "observatory:set_source",
    "observatory:set_horizon_zones",
    "observatory:clear_horizon_zones",
})


def _refuse_library_write_if_read_only(method: str) -> None:
    """Refuse a library write while another program holds the library claim.

    Parameters
    ----------
    method : `str`
        The RPC method about to run.

    If the method writes the library and another program holds the claim,
    the error that names the holder is raised.
    """
    if method not in LIBRARY_WRITE_METHODS or container.library_claim is None:
        return
    refusal = container.library_claim.refusal()
    if refusal is not None:
        raise refusal


def _announce_write(method: str) -> None:
    """Tell the app that a write succeeded, so its views refresh.

    Parameters
    ----------
    method : `str`
        The RPC method that succeeded.
    """
    if method.startswith("plan:") and container.target_imaging_executor is not None:
        container.target_imaging_executor.note_plan_changed()
    domain = "settings" if method in SETTING_WRITE_METHODS else LIBRARY_WRITE_METHODS.get(method)
    if domain is not None and container.astrometrics_service is not None:
        container.astrometrics_service.broadcast_library_changed(domain, method)


def _text_param(params: dict[str, Any], name: str) -> str | None:
    """Give a parameter's value if it is a string.

    Parameters
    ----------
    params : `dict` [`str`, `~typing.Any`]
        The parameters of an RPC call.
    name : `str`
        The parameter to read.

    Returns
    -------
    value : `str` or `None`
        The value, or `None` if the parameter is missing or not a string.
    """
    value = params.get(name)
    return value if isinstance(value, str) else None


def _log_rpc_failure(method: str, exc: Exception, info: ErrorInfo) -> None:
    """Log a failed RPC call once, at the level the error asks for.

    Each error says its own log level (``log_level``): a missing item is an
    answer (``INFO``), a bad argument or a conflict is a ``WARNING``, an
    offline device is a status (``INFO``), and a failed device, disk, service
    or pipeline is an ``ERROR``. A line at ``ERROR`` or above carries the
    traceback. An unexpected exception (code ``internal``) is always an
    ``ERROR`` with its traceback.

    Parameters
    ----------
    method : `str`
        The RPC method that failed.
    exc : `Exception`
        The exception the method raised.
    info : `ErrorInfo`
        The error as reported to the caller.
    """
    if info.code == "internal":
        logger.error("RPC %s raised an unexpected error", method, exc_info=exc)
        return
    level = info.log_level_number
    logger.log(
        level,
        "RPC %s failed (%s): %s",
        method,
        info.code,
        info.message,
        exc_info=exc if level >= logging.ERROR else None,
    )


@dataclass(frozen=True)
class RpcOutcome:
    """What one RPC call produced: a result or an error, never both.

    Attributes
    ----------
    result : `~typing.Any`
        The raw value the handler returned. Unused when `error` is set.
    error : `ErrorInfo` or `None`
        The error as reported to the caller, or `None` on success.
    rpc_code : `int`
        The JSON-RPC error code that goes with `error`.
    body : `~typing.Any`
        What the caller's encoder made of `result`, or `None`.
    """

    result: Any = None
    body: Any = None
    error: ErrorInfo | None = None
    rpc_code: int = 0


async def _is_reconnect(method: str, params: dict[str, Any]) -> bool:
    """Say whether a request is the one Connect that a session allows.

    Only for that one write is the device read, in a worker thread.

    Parameters
    ----------
    method : `str`
        The RPC method name.
    params : `dict` [`str`, `~typing.Any`]
        The parameters of the call.

    Returns
    -------
    is_reconnect : `bool`
        As `TelescopeService.is_reconnect`.
    """
    service = container.telescope_service
    if service is None or connects_device(method, params) is None:
        return False
    return await run_in_threadpool(service.is_reconnect, method, params)


async def dispatch_rpc(
    method: str, params: dict[str, Any], encode: Callable[[Any], Any] | None = None
) -> RpcOutcome:
    """Run one RPC call and turn every failure into an `ErrorInfo`.

    Both the HTTP route and the ``/ws/rpc`` socket call this, so the lanes,
    the user-activity marker, the timing log and the error mapping are the
    same on both.

    Parameters
    ----------
    method : `str`
        The RPC method name.
    params : `dict` [`str`, `~typing.Any`]
        The parameters of the call.
    encode : callable, optional
        Turns the result into the reply the caller sends. It runs in a worker
        thread, so a large result does not stall the event loop, and it is
        not heavy-lane work: a finished result must not wait behind queued
        heavy builds. A failure in it becomes an error like any other.

    Returns
    -------
    outcome : `RpcOutcome`
        The handler's result and its encoded `body`, or the error to report.
    """
    request_id = new_request_id()
    with log_context(
        request_id=request_id,
        method=method,
        target_id=_text_param(params, "target_id") or _text_param(params, "target"),
        session_id=_text_param(params, "session_id"),
    ):
        try:
            # Before any check: a stop also ends an arrow held on a phone.
            phone_motion.note_request(method, params)
            _refuse_library_write_if_read_only(method)
            # While a session runs, only Park and Stop command the equipment,
            # and a device that dropped out may be connected again.
            executor = container.target_imaging_executor
            if executor is not None and not await _is_reconnect(method, params):
                executor.refuse_if_locked(method, params)
            # Before it runs, so that a slow command is already known.
            if container.telescope_service is not None:
                container.telescope_service.note_request(method, params)
            result = await rpc_registry.execute(method, params)
            # A Stop of the motion also ends the session, after the motion.
            if method == "telescope:abort_motion" and container.target_imaging_executor is not None:
                await run_in_threadpool(container.target_imaging_executor.end_for_stop)
            _announce_write(method)
            body = await run_in_threadpool(encode, result) if encode is not None else None
            return RpcOutcome(result=result, body=body)
        except RPCMethodNotFoundError as exc:
            logger.warning("RPC method not found: %s", method)
            info = ErrorInfo(code="not_found", message=f"Method not found: {exc!s}", request_id=request_id)
            return RpcOutcome(error=info, rpc_code=-32601)
        except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] -- RPC boundary: every failure becomes an error reply
            info = to_error_info(exc, request_id)
            _log_rpc_failure(method, exc, info)
            return RpcOutcome(error=info, rpc_code=info.rpc_code)


def require_session_token(authorization: str | None = Header(default=None)) -> None:
    """Refuse a request to ``/api/rpc`` that does not carry the session token.

    The token goes in an ``Authorization: Bearer <token>`` header. A hostile
    web page cannot read the token (the routes that give it out are
    protected by CORS), so it cannot call the backend's methods.

    Parameters
    ----------
    authorization : `str`, optional
        The request's ``Authorization`` header.

    Raises
    ------
    fastapi.HTTPException
        With status 401 when the header is missing or the token is wrong.
    """
    scheme, _, supplied = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not session_auth.is_token_valid(supplied.strip()):
        raise HTTPException(status_code=401, detail="A valid session token is required.")


@router.post("/rpc", dependencies=[Depends(require_session_token)])
async def handle_rpc(request: RPCRequest) -> Response:
    """Serve the unified entrypoint for all frontend JSON-RPC calls.

    Invokes the appropriate service method and envelopes the result.

    Parameters
    ----------
    request : `RPCRequest`
        The standard JSON-RPC request.

    Returns
    -------
    response : `~fastapi.responses.Response`
        A JSON-RPC success or error envelope. A success reply is encoded in
        a worker thread, so a large result does not stall the event loop.
    """
    outcome = await dispatch_rpc(
        request.method, request.params, lambda result: encode_rpc_success_body(result, request.id)
    )
    if outcome.error is not None:
        info = outcome.error
        return make_rpc_error_response(outcome.rpc_code, info.message, request.id, info.model_dump())
    return Response(content=outcome.body, status_code=200, media_type="application/json")
