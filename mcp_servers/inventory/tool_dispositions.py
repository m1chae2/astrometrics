"""Purpose: Record the decision about every MCP tool the project serves.

Description: The MCP tool inventory (``tool_inventory.py``) lists every tool
and drafts a safety class for it from its name. This module holds what a
person decided after reading the code behind each tool:

* a **category** for each tool (for example ``stars`` or ``targets``),
* a **disposition**: offer the tool, fix it first, keep it away from AI
  clients, or drop it,
* a corrected class where the drafted one was wrong, and a short note that
  says why.

``DECISIONS`` names every tool the servers serve. The two library servers
offer every public library method as a tool, so a new public method has no
row until someone adds one. Until then the inventory marks it
``undecided``, no client gets it, and a test fails. Adding a library
method is therefore also a choice about the AI tool list.

When a public method is renamed, its tool is renamed too, and its row in
``DECISIONS`` moves to the new name.
"""

import re
from dataclasses import dataclass

CATEGORIES = {
    "image-processing": (
        "Pipelines (stacking, astrometry, photometry, spectroscopy), quality checks, rendering and plots."
    ),
    "calibration": "The dark, bias and flat library.",
    "targets": "Targets and the frame records that belong to them.",
    "stars": "The star catalog and sky lookups.",
    "observatory-control": "Commands to a device. Out of scope: every tool here is dropped.",
    "observatory-status": "Live status, equipment state and analysis of past nights.",
    "observatory-sync": "Moving frames and logs from the telescope computer to this one.",
    "observatory-config": "Tools that change equipment selection, safety rules and stored models.",
    "planning-sessions": "Observation planning, visibility, mosaics and observing sessions.",
    "jobs-history": "Running jobs, finished jobs, their logs and where each data product came from.",
    "app": "What the person sees and controls in the app, plus backend status.",
    "developer": "Checks on the project's own code. Not for observing work.",
}
"""The categories a tool can belong to."""

DISPOSITIONS = {
    "keep": "Offered to the profiles that its class allows.",
    "fix": "Not offered until a change lets an AI client use it safely.",
    "withhold": "Never offered to an AI client: it writes, runs code or reaches every backend method.",
    "drop": "Not offered: out of scope, replaced by a broader tool, or of no use to an AI client.",
    "undecided": "No decision yet. Not offered.",
}
"""What happens to a tool."""

READ_ONLY_NOTE = "The AI is read-only, so a tool that writes is not offered."
"""Note for a writer that has no read-only form."""

DEVICE_COMMAND_NOTE = (
    "Commanding a device (mount, cameras, focuser, filter wheel, enclosure) is out of scope."
)
"""Note for a tool that commands a device."""

INTERIM_BLOCKS = {
    "observatory_mount_get_status": "Connects every INDI device that is off; app_status reports the mount.",
    "observatory_safety_get_status": "Connects every INDI device that is off and cannot read the enclosure.",
    "observatory_imaging_get_status": "Returns empty filter and focuser sections without hardware access.",
}
"""Read-only tools that stay hidden from the AI until a known hazard is fixed.
They keep their ``keep`` disposition."""


@dataclass(frozen=True)
class ToolDecision:
    """A decision about one tool.

    Attributes
    ----------
    disposition : `str`
        One of ``DISPOSITIONS``.
    note : `str`
        Why, in plain words.
    tool_class : `str` or `None`
        A corrected class. `None` keeps the drafted class.
    """

    disposition: str
    note: str = ""
    tool_class: str | None = None


DECISIONS = {
    # ---- Withheld: code runners and the whole-app channel ----
    "electron_run_python": ToolDecision("withhold", "Runs AI-written Python inside the backend."),
    "backend_call_rpc": ToolDecision(
        "withhold", "Reaches every backend method, including the night plan writes."
    ),
    "terminal_inspect_api": ToolDecision("withhold", "Builds Python code from its argument. Console only."),
    "terminal_get_recent_runs": ToolDecision("keep"),
    "terminal_add_script": ToolDecision("keep"),
    "terminal_get_workspace": ToolDecision("withhold", "Console only. Has no use without the code runner."),
    "ui_editor_sync": ToolDecision("withhold", "Console code editor. Has no use without the code runner."),
    "ui_inspect_variable": ToolDecision(
        "withhold", "Console variable viewer. Has no use without the code runner."
    ),
    # ---- Connection tools: not device commands, but not needed ----
    "observatory_equipment_connect": ToolDecision(
        "drop", "Opens the INDI session, which the status tools already open on demand."
    ),
    # ---- Withheld: the user decided an AI may not change configuration ----
    "observatory_equipment_set_active": ToolDecision(
        "withhold", "Writes the active telescope and camera into the configuration file."
    ),
    "observatory_equipment_set_pointing_limits": ToolDecision(
        "withhold", "Writes the telescope's safety limits into the configuration file."
    ),
    "observatory_configuration_create": ToolDecision("withhold", "Writes the database. The AI is read-only."),
    "observatory_configuration_update": ToolDecision("withhold", "Writes the database. The AI is read-only."),
    "observatory_configuration_set_default": ToolDecision(
        "withhold", "Changes a setting. The AI is read-only."
    ),
    "observatory_configuration_scan": ToolDecision(
        "withhold", "Writes the database and the frame records. The AI is read-only."
    ),
    "observatory_safety_update": ToolDecision(
        "withhold", "Applies an operator's decision. Needs the operator."
    ),
    # ---- Fix first ----
    "star_get_spectrum": ToolDecision(
        "withhold", "A script convenience. The AI reads a star's spectrum through star_get and star_query."
    ),
    "star_measure_periodicity": ToolDecision("keep", tool_class="compute"),
    "star_record_periodicity": ToolDecision(
        "withhold",
        "Writes the period and transit results into the live star catalog, and the AI is read-only;"
        " it runs the same searches with star_measure_periodicity.",
        "change-data",
    ),
    "processing_astrometry_solve": ToolDecision("keep", tool_class="compute"),
    "processing_enhancement_get_bright_objects": ToolDecision(
        "withhold",
        "Asks SIMBAD and saves a list beside the stack; the AI works with bright objects through "
        "processing_enhance.",
        tool_class="observe",
    ),
    # ---- Drop ----
    "planning_sky_get_constellation_lines": ToolDecision(
        "drop", "Draws the Planetarium with about 750 fixed line segments, which is of no use to an AI."
    ),
    "execution_run": ToolDecision("drop", "Needs callables that MCP cannot send. No MCP use today."),
    "execution_create_recorder": ToolDecision(
        "drop", "Builds an object. The result is only a text label over MCP."
    ),
    # ---- Not offered yet: parts of the old sync set not built ----
    "observatory_remote_sync_frames": ToolDecision("keep", "", "ingest"),
    "observatory_remote_sync_logs": ToolDecision("keep", "", "ingest"),
    "quality_frames_measure": ToolDecision("keep"),
    "review_nights_get_live_status": ToolDecision("keep", "", "ingest"),
    "visualization_render": ToolDecision("keep"),
    "visualization_get_sky_picture": ToolDecision(
        "drop", "Places a target's picture on the Planetarium sky, which is of no use to an AI client."
    ),
    "visualization_render_newest": ToolDecision("keep"),
    "visualization_plot_image": ToolDecision("keep"),
    "review_alignment_get_polar_alignment": ToolDecision(
        "drop",
        "The backend shows polar alignment, and an AI reads the stored runs through review_alignment_query.",
    ),
    "review_alignment_record_external": ToolDecision(
        "drop", "Stores the syncs other programs queued, and the AI is read-only.", "ingest"
    ),
    "review_alignment_query": ToolDecision("keep"),
    "review_alignment_query_nights": ToolDecision("keep"),
    "review_alignment_get_pointing_model": ToolDecision("keep"),
    "review_targets_get_frame_guiding": ToolDecision("keep"),
    "app_status": ToolDecision("keep"),
    "app_controls": ToolDecision("keep"),
    "observatory_remote_get_frame_locations": ToolDecision("keep"),
    **dict.fromkeys(
        (
            "processing_astrometry_run",
            "processing_photometry_run",
            "processing_spectroscopy_run",
        ),
        ToolDecision(
            "keep", "Needs a stack_path, and a missing one is refused with the target's stacks.", "process"
        ),
    ),
    "processing_cancel": ToolDecision("keep", "", "process"),
    "processing_enhance": ToolDecision("keep", "", "process"),
    "processing_enhancement_run": ToolDecision("keep", "", "process"),
    "processing_stacking_run": ToolDecision("keep", "", "process"),
    "target_measure_field_centers": ToolDecision("keep"),
    "target_resolve": ToolDecision("keep", tool_class="observe"),
    "target_count_by_camera": ToolDecision("keep", tool_class="observe"),
    "target_count_by_night": ToolDecision("keep", tool_class="observe"),
    "target_frames_get_newest": ToolDecision("keep", tool_class="observe"),
    "target_query": ToolDecision("keep"),
    "planning_catalogs_query_sources": ToolDecision("keep"),
    "star_query": ToolDecision("keep"),
    "star_get": ToolDecision("keep"),
    "visualization_get_star_overlay": ToolDecision("keep", tool_class="observe"),
    "star_get_data_version": ToolDecision(
        "drop", "Gives an opaque cache token for the star catalog, which is of no use to an AI client."
    ),
    "star_count_by_class": ToolDecision("keep", tool_class="observe"),
    "star_count_by_target": ToolDecision("keep", tool_class="observe"),
    "star_get_statistics": ToolDecision("keep", tool_class="observe"),
    "calibration_query": ToolDecision("keep"),
    "calibration_match": ToolDecision("keep", tool_class="observe"),
    "calibration_measure_sensor_noise": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_profile": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_sky": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_stars": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_widths": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_sky_gradient": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_sky_corners": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_aperture": ToolDecision("keep", tool_class="compute"),
    "quality_frames_map_positions": ToolDecision("keep", tool_class="compute"),
    "quality_blocks_measure_robust_sigma": ToolDecision(
        "drop",
        "A Command Console building block: a spread of numbers the caller already has. Of no use to an AI "
        "client.",
    ),
    "quality_blocks_measure_clipped_values": ToolDecision(
        "drop",
        "A Command Console building block: clips numbers the caller already has. Of no use to an AI client.",
    ),
    "quality_frames_get_blink_partner": ToolDecision("keep", tool_class="compute"),
    "quality_stacks_measure": ToolDecision("keep"),
    "visualization_plot_target": ToolDecision("keep"),
    "visualization_plot_star": ToolDecision("keep"),
    "visualization_plot_astrometry": ToolDecision("keep"),
    "visualization_plot_photometry": ToolDecision("keep"),
    "visualization_plot_spectroscopy": ToolDecision("keep"),
    "visualization_plot_focus": ToolDecision("keep"),
    "visualization_plot_asteroids": ToolDecision("keep"),
    "planning_catalogs_query": ToolDecision("keep"),
    "planning_sky_get_visibility": ToolDecision("keep"),
    "review_targets_get_report": ToolDecision("keep"),
    "review_targets_get_result": ToolDecision("keep"),
    "planning_sky_get_tonight_advice": ToolDecision("keep"),
    "planning_sessions_get": ToolDecision("keep"),
    "planning_sessions_query": ToolDecision("keep"),
    "planning_packages_get": ToolDecision("keep", tool_class="observe"),
    "planning_packages_query": ToolDecision("keep", tool_class="observe"),
    "planning_packages_query_suggestion_log": ToolDecision("keep", tool_class="observe"),
    "planning_packages_get_for_target": ToolDecision("keep"),
    "planning_packages_get_depth_goal": ToolDecision("keep"),
    "planning_packages_set_depth_goal": ToolDecision(
        "withhold",
        "Writes a configuration choice to the database, and an AI may not change configuration.",
        "change-data",
    ),
    "planning_catalogs_get_deep_status": ToolDecision("keep"),
    "planning_catalogs_predict_deep_catalog": ToolDecision("keep", tool_class="compute"),
    "planning_sky_get_panels": ToolDecision("keep"),
    "planning_catalogs_record_deep_catalog": ToolDecision(
        "withhold", "Downloads from Gaia for hours and writes the catalog database."
    ),
    "execution_abort": ToolDecision("withhold", "Closes a session and records it."),
    "execution_reconcile": ToolDecision(
        "withhold", "Writes the calibration counts and the session after a night."
    ),
    # ---- Keep ----
    "review_nights_query": ToolDecision("keep"),
    **dict.fromkeys(
        (
            "review_nights_get",
            "review_nights_get_target_changes",
            "review_nights_get_capture",
            "review_nights_get_sky_coverage",
            "review_nights_get_recurring_issues",
            "review_nights_query_ekos_sessions",
            "review_nights_get_ekos_session",
            "review_guiding_get_night",
            "review_guiding_query_runs",
        ),
        ToolDecision("keep"),
    ),
    "jobs_query": ToolDecision("keep"),
    "jobs_get": ToolDecision("keep"),
    "jobs_get_log": ToolDecision("keep"),
    "jobs_get_warnings": ToolDecision("keep"),
    "jobs_get_lineage": ToolDecision("keep"),
    "quality_records_query": ToolDecision("keep"),
    "quality_records_get_capture_settings": ToolDecision("keep", tool_class="observe"),
    "quality_records_get_calibration_identities": ToolDecision("keep", tool_class="observe"),
    "quality_records_get_paths": ToolDecision("keep", tool_class="observe"),
    "quality_records_get": ToolDecision("keep", tool_class="observe"),
    "quality_records_get_data_version": ToolDecision(
        "drop", "Gives an opaque cache token for stored quality rows, which is of no use to an AI client."
    ),
    "quality_records_get_camera_data_version": ToolDecision(
        "drop", "Gives an opaque cache token for a camera's measurements, which is of no use to an AI client."
    ),
    "quality_stacks_get_data_version": ToolDecision(
        "drop",
        "Gives an opaque cache token for stack-level measurements, which is of no use to an AI client.",
    ),
    "target_get_data_version": ToolDecision(
        "drop", "Gives an opaque cache token for one target, which is of no use to an AI client."
    ),
    "target_get_record_versions": ToolDecision(
        "drop", "Gives an opaque cache token for each target record, which is of no use to an AI client."
    ),
    "quality_records_get_metric": ToolDecision("keep"),
    "quality_stacks_record_night_contributions": ToolDecision(
        "withhold",
        "Stacks frames and writes noise into the quality database, and the AI is read-only; it "
        "reads the stored numbers with quality_records_query.",
        "change-data",
    ),
    "quality_stacks_record_odd_even_noise": ToolDecision(
        "withhold",
        "Stacks two halves of the frames and writes noise into the quality database, and the AI is "
        "read-only; it reads the stored numbers with quality_records_query.",
        "change-data",
    ),
    "target_frames_get_statuses": ToolDecision(
        "drop", "Fills the File Browser's Status column, and quality_set_aside_frames serves an AI client."
    ),
    "target_frames_get_set_aside": ToolDecision("keep", tool_class="observe"),
    "quality_records_get_metrics": ToolDecision("keep"),
    "observatory_mount_stop": ToolDecision(
        "drop", "Commands the mount, so it is dropped with the other hardware tools."
    ),
    "observatory_guiding_stop": ToolDecision(
        "drop", "Ends this app's guide loop. Dropped with the other hardware tools.", "safe-stop"
    ),
    "review_performance_get_envelope": ToolDecision("keep", "", "observe"),
    "review_guiding_measure_unguided_error": ToolDecision("keep", "", "observe"),
    "review_guiding_measure_spectrum": ToolDecision("keep", "", "observe"),
    "review_performance_measure_focus_temperature": ToolDecision("keep", "", "observe"),
    "review_performance_predict_sky_rate": ToolDecision("keep", "", "observe"),
    "review_targets_get_star_shapes": ToolDecision("keep", "", "observe"),
    "observatory_mount_get_centering_exposure": ToolDecision("keep", "", "observe"),
    "observatory_remote_check_connection": ToolDecision("keep", "", "observe"),
    # ---- Status reads of the control children ----
    "observatory_mount_get_status": ToolDecision("keep", "", "observe"),
    "observatory_imaging_get_status": ToolDecision("keep", "", "observe"),
    "observatory_guiding_get_status": ToolDecision("keep", "", "observe"),
    "observatory_guiding_query_guider_calibrations": ToolDecision("keep", "", "observe"),
    "observatory_imaging_query_focus_models": ToolDecision("keep", "", "observe"),
    "observatory_safety_get_status": ToolDecision("keep", "", "observe"),
    "observatory_equipment_get_active": ToolDecision("keep", "", "observe"),
    "observatory_configuration_get": ToolDecision("keep", "", "observe"),
    "observatory_configuration_get_default": ToolDecision("keep", "", "observe"),
    "observatory_configuration_query": ToolDecision("keep", "", "observe"),
    "observatory_equipment_get_status": ToolDecision("keep", "", "observe"),
    "observatory_remote_query_folders": ToolDecision("keep", "", "observe"),
    "observatory_remote_query_files": ToolDecision("keep", "", "observe"),
    "observatory_imaging_check_capture": ToolDecision("keep", "", "observe"),
    "observatory_equipment_set_device_property": ToolDecision(
        "drop",
        "Sets a raw INDI property, which commands a device. Belongs to the dropped control side.",
        "actuate",
    ),
    "calibration_assess": ToolDecision("keep"),
    "calibration_frames_record": ToolDecision(
        "withhold",
        "Writes the measured numbers of dark and bias frames to the quality store and their "
        "stamps to the calibration index. The AI is read-only.",
        tool_class="compute",
    ),
    "calibration_record_sensor_noise": ToolDecision(
        "withhold",
        "It writes a measured gain and read noise into the camera profile in the configuration file. "
        "The AI is read-only.",
        tool_class="compute",
    ),
    "target_frames_get_rotation": ToolDecision(
        "drop", "Turns a raw frame for display only, which is of no use to an AI client."
    ),
    "target_frames_get_header": ToolDecision("keep", tool_class="observe"),
    "target_frames_query": ToolDecision(
        "drop",
        "Returns whole frame records, which can overflow the reply. Scripts and wayfindinglib use it. "
        "review_targets_get_frame_guiding already serves an AI client.",
    ),
    "calibration_get_profile": ToolDecision("keep", tool_class="observe"),
    "target_frames_add": ToolDecision(
        "withhold", "Moves files into the library from any path. The AI is read-only; wayfindinglib calls it."
    ),
    "calibration_frames_add": ToolDecision(
        "withhold", "Moves files into the calibration library from any path. The AI is read-only."
    ),
    "target_frames_get_nights": ToolDecision("keep", tool_class="observe"),
    "quality_stacks_get_aperture_record": ToolDecision(
        "drop",
        "Reads a file from any path and returns every aperture, which can overflow the reply. "
        "Scripts and wayfindinglib use it.",
    ),
    "processing_stacking_predict": ToolDecision(
        "drop",
        "Reads every frame of the target and takes minutes, so the app runs it as a background job;"
        " an AI lists set-aside frames with quality_set_aside_frames.",
    ),
    "processing_stacking_predict_weights": ToolDecision(
        "drop", "Takes per-frame lists that only forecast code holds. An AI client has no way to supply them."
    ),
    "docs_get": ToolDecision("keep"),
    "ui_run_tests": ToolDecision("keep"),
    "ui_diagnose_code": ToolDecision("keep"),
    "ui_audit_accessibility": ToolDecision("keep"),
    "ui_build_check": ToolDecision("keep"),
    "typegen_contract_validator": ToolDecision("keep"),
    # ---- Class corrections found by reading the code ----
    "observatory_safety_set_mode": ToolDecision(
        "withhold",
        "Writes the Safe Mode toggle to the database, and an AI may not change configuration.",
        "change-data",
    ),
    "observatory_guiding_create_guider_calibration": ToolDecision(
        "withhold",
        "Saves a guider calibration record that the delegation rules trust, and the AI is read-"
        "only; it reads the saved one with observatory_guiding_status.",
        "change-data",
    ),
    "observatory_imaging_create_focus_model": ToolDecision(
        "withhold",
        "Saves a focus model record that the delegation rules trust, and the AI is read-only; it "
        "reads the saved one with observatory_imaging_status.",
        "change-data",
    ),
    "target_frames_restore": ToolDecision(
        "withhold",
        "Moves frames out of a target's _excluded folder, and the AI is read-only; it lists them "
        "with quality_set_aside_frames.",
        "change-data",
    ),
    # ---- Records: dropped ----
    # ---- No use, empty, or cannot be called through MCP ----
    # ---- Not wanted by the user ----
    "observatory_guiding_start": ToolDecision(
        "drop", "Starts this app's guide loop, which sends guide pulses: the dropped control side.", "actuate"
    ),
    "review_guiding_record_spectrum": ToolDecision(
        "drop", "Recomputes and stores the mount's model, which the user does not want an AI to trigger."
    ),
    # ---- Writers with no read-only form ----
    **dict.fromkeys(
        (
            "calibration_frames_scan",
            "star_create",
            "star_update",
            "target_add",
            "target_create",
            "target_update",
            "planning_packages_create_mosaic",
            "planning_packages_create",
            "planning_sessions_create",
            "planning_sessions_add",
            "planning_sessions_update",
            "planning_sessions_remove",
            "planning_packages_update",
            "planning_packages_restore",
            "planning_packages_record_suggestions",
        ),
        ToolDecision("withhold", READ_ONLY_NOTE),
    ),
    "processing_asteroids_run": ToolDecision(
        "withhold", "Writes results, and the AI is read-only.", "change-data"
    ),
    "quality_frames_record": ToolDecision(
        "withhold",
        "Writes frame measurements into the quality database, and the AI is read-only; it reads the"
        " stored numbers with quality_query.",
        "change-data",
    ),
    **dict.fromkeys(
        ("quality_stacks_record_noise_growth",),
        ToolDecision(
            "withhold",
            "Stacks subsets of a target's frames and writes noise into the quality database, which "
            "takes minutes; the AI reads the stored numbers with quality_query.",
            "change-data",
        ),
    ),
    "target_frames_scan": ToolDecision(
        "withhold", "Writes the frame records, and a dry run that only reports would let an AI use it."
    ),
    # ---- Device commands ----
    **dict.fromkeys(
        (
            "observatory_guiding_capture",
            "observatory_imaging_capture",
            "observatory_imaging_move_focuser",
            "observatory_imaging_set_filter",
            "observatory_imaging_stop",
            "observatory_mount_move",
            "observatory_mount_park",
            "observatory_mount_set_slew_rate",
            "observatory_mount_set_tracking",
            "observatory_mount_slew",
            "observatory_mount_unpark",
        ),
        ToolDecision("drop", DEVICE_COMMAND_NOTE),
    ),
    # ---- Replaced by a broader tool ----
    "target_get": ToolDecision("drop", "Use target_query instead."),
    "backend_health_check": ToolDecision("drop", "Use app_status instead."),
    "ui_navigate_mode": ToolDecision("drop", "Use app_controls instead."),
}
"""Tool name -> the decision about it. Every served tool has one."""


def decision_for(name: str) -> ToolDecision | None:
    """Find the decision about a tool.

    Parameters
    ----------
    name : `str`
        The tool's current name.

    Returns
    -------
    decision : `ToolDecision` or `None`
        The row under the name, or `None`.
    """
    return DECISIONS.get(name)


CATEGORY_RULES = (
    (
        re.compile(
            r"^(electron_run_python|backend_call_rpc|terminal_.+|backend_health_check|docs_get|app_status|app_controls"
            r"|ui_(navigate_mode|pause_pipelines|resume_pipelines|editor_sync"
            r"|inspect_variable))$"
        ),
        "app",
    ),
    (
        re.compile(
            r"^(ui_(run_tests|diagnose_code|audit_accessibility|build_check)|typegen_contract_validator)$"
        ),
        "developer",
    ),
    (re.compile(r"^calibration_"), "calibration"),
    (re.compile(r"^target_"), "targets"),
    (re.compile(r"^star_"), "stars"),
    (re.compile(r"^(processing_|diagnostics_|quality_|visualization_)"), "image-processing"),
    (re.compile(r"^jobs_"), "jobs-history"),
    (re.compile(r"^(planning_|execution_)"), "planning-sessions"),
    (re.compile(r"^review_save_"), "observatory-config"),
    (re.compile(r"^review_"), "observatory-status"),
    (
        re.compile(r"^observatory_([a-z]+_(save_|set_active_)|safety_(set_mode|update)$)"),
        "observatory-config",
    ),
)
"""Name patterns tried in order. Observatory tools fall through to
`categorize_tool`, which also looks at the class."""

SYNC_NAME_PATTERN = re.compile(r"remote|sync|download|ingest")
"""Observatory tools with these words in the name move frames or logs."""


def categorize_tool(name: str, tool_class: str) -> str:
    """Choose the category for a tool from its name and class.

    Parameters
    ----------
    name : `str`
        The tool's name.
    tool_class : `str`
        The tool's class. Hardware tools are told apart by it.

    Returns
    -------
    category : `str`
        One of ``CATEGORIES``, or ``"uncategorized"`` if nothing matched.
    """
    for pattern, category in CATEGORY_RULES:
        if pattern.search(name):
            return category
    if name.startswith("observatory_"):
        if tool_class in ("actuate", "safe-stop"):
            return "observatory-control"
        if SYNC_NAME_PATTERN.search(name):
            return "observatory-sync"
        return "observatory-status"
    return "uncategorized"


def find_problems(served_names: set[str], valid_classes: set[str]) -> list[str]:
    """Check the decisions against the live tool list.

    Parameters
    ----------
    served_names : `set` [`str`]
        Names of the tools the servers serve now.
    valid_classes : `set` [`str`]
        The class names the inventory allows.

    Returns
    -------
    problems : `list` [`str`]
        One message per problem: a served tool with no decision, a decision
        or interim block for a tool no server serves, an unknown
        disposition or class, or a tool that is not offered with no note.
    """
    problems = [f"{name!r} has no decision" for name in sorted(served_names) if decision_for(name) is None]
    problems += [
        f"interim block for {name!r}, which no server serves"
        for name in INTERIM_BLOCKS
        if name not in served_names
    ]
    for name, decision in DECISIONS.items():
        if name not in served_names:
            problems.append(f"decision for {name!r}, which no server serves")
        if decision.disposition not in DISPOSITIONS or decision.disposition == "undecided":
            problems.append(f"{name}: unknown disposition {decision.disposition!r}")
        if decision.disposition != "keep" and not decision.note:
            problems.append(f"{name}: a tool that is not offered needs a note that says why")
        if decision.tool_class is not None and decision.tool_class not in valid_classes:
            problems.append(f"{name}: unknown class {decision.tool_class!r}")
    return problems
