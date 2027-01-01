// Purpose: The desktop's answers as Kotlin types. Generated: do not edit.
// Written by build/codegen/generate_kotlin.py.
@file:Suppress("ktlint", "MaxLineLength", "LongParameterList")

package org.astrometrics.remote.desktop.wire

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

/** The answer to a request to analyze. */
@Serializable
data class AnalysisStart(
    val status: String,
    @SerialName("job_id") val jobId: String,
    @SerialName("log_file") val logFile: String?,
    val stages: List<String>?,
    val configuration: String? = null,
)

/** A job as the apps show it. */
@Serializable
data class AppJob(
    val id: String,
    @SerialName("job_type") val jobType: String,
    @SerialName("target_id") val targetId: String?,
    val status: String,
    @SerialName("progress_done") val progressDone: Long,
    @SerialName("progress_total") val progressTotal: Long,
    val message: String,
    @SerialName("created_at") val createdAt: String?,
    @SerialName("updated_at") val updatedAt: String?,
    @SerialName("completed_at") val completedAt: String?,
    @SerialName("is_active") val isActive: Boolean,
    @SerialName("looks_stale") val looksStale: Boolean,
    @SerialName("idle_min") val idleMin: Long?,
    @SerialName("input_metrics") val inputMetrics: Map<String, JsonElement>?,
    @SerialName("output_metrics") val outputMetrics: Map<String, JsonElement>?,
    @SerialName("log_file_path") val logFilePath: String?,
    @SerialName("pipeline_version") val pipelineVersion: String?,
    @SerialName("library_version") val libraryVersion: String?,
    val parameters: Map<String, JsonElement>,
    @SerialName("camera_profile") val cameraProfile: AppliedCameraProfile?,
    val catalogs: Map<String, String?>,
    val kind: String?,
    val label: String,
    @SerialName("is_listed") val isListed: Boolean,
    @SerialName("error_detail") val errorDetail: String?,
)

/** Which camera profile a pipeline run used, and the numbers from it. */
@Serializable
data class AppliedCameraProfile(
    @SerialName("camera_name") val cameraName: String?,
    @SerialName("profile_name") val profileName: String,
    @SerialName("is_generic_fallback") val isGenericFallback: Boolean,
    @SerialName("clip_ceiling_adu") val clipCeilingAdu: Double,
    @SerialName("clip_ceiling_source") val clipCeilingSource: String,
    @SerialName("saturation_threshold_adu") val saturationThresholdAdu: Double,
    @SerialName("saturation_threshold_source") val saturationThresholdSource: String,
    @SerialName("saturation_threshold_can_be_reached") val saturationThresholdCanBeReached: Boolean,
    @SerialName("has_quantum_efficiency_curve") val hasQuantumEfficiencyCurve: Boolean,
)

/** A galaxy, nebula or group drawn on a stack. */
@Serializable
data class AstrometryOverlayObject(
    val name: String,
    @SerialName("simbad_id") val simbadId: String,
    val kind: String,
    /** Pixels from 1, on the stack's processed picture. */
    val x: Double,
    val y: Double,
    @SerialName("major_axis_px") val majorAxisPx: Double,
    @SerialName("minor_axis_px") val minorAxisPx: Double,
    /** The major axis in the picture, in degrees from +x toward +y. */
    @SerialName("angle_deg") val angleDeg: Double,
    @SerialName("ra_deg") val raDeg: Double,
    @SerialName("dec_deg") val decDeg: Double,
    @SerialName("major_axis_arcmin") val majorAxisArcmin: Double,
    @SerialName("minor_axis_arcmin") val minorAxisArcmin: Double,
    @SerialName("shape_assumed") val shapeAssumed: Boolean,
    val members: List<String>,
    @SerialName("reference_width") val referenceWidth: Double,
    @SerialName("reference_height") val referenceHeight: Double,
)

/** A star on a stack, with its name. */
@Serializable
data class AstrometryOverlayStar(
    val id: String,
    val name: String,
    /** Pixels from 1, on the stack's processed picture. */
    val x: Double,
    val y: Double,
    @SerialName("match_kind") val matchKind: String? = null,
    @SerialName("is_catalog_identified") val isCatalogIdentified: Boolean? = null,
    @SerialName("ra_deg") val raDeg: Double? = null,
    @SerialName("dec_deg") val decDeg: Double? = null,
    @SerialName("g_mag") val gMag: Double? = null,
    @SerialName("gaia_source_id") val gaiaSourceId: String? = null,
    @SerialName("name_source") val nameSource: String? = null,
    @SerialName("library_id") val libraryId: String? = null,
    @SerialName("has_photometry") val hasPhotometry: Boolean? = null,
    @SerialName("has_spectroscopy") val hasSpectroscopy: Boolean? = null,
    @SerialName("reference_width") val referenceWidth: Double,
    @SerialName("reference_height") val referenceHeight: Double,
    @SerialName("radius_px") val radiusPx: Double? = null,
)

/** The answer to a request to stop an analysis. */
@Serializable
data class CancelAnalysisResult(
    val cancelled: Boolean,
    @SerialName("own_process") val ownProcess: Boolean,
    /** Why the job was not stopped; null when it was. */
    val reason: String?,
)

/** The answer to a request to stop a stacking job. */
@Serializable
data class CancelProcessingResult(
    val status: String,
    /** Why the job was not stopped; null when it was. */
    val message: String?,
)

/** The delegation state of one capability, and since when. */
@Serializable
data class CapabilityDelegation(
    val capability: String,
    val state: String,
    @SerialName("effective_since") val effectiveSince: String,
    @SerialName("promotion_evidence_note") val promotionEvidenceNote: String,
)

/** One combination of equipment and exposure settings. */
@Serializable
data class CaptureSetting(
    val camera: String,
    val telescope: String?,
    @SerialName("focal_length_mm") val focalLengthMm: Double?,
    @SerialName("pixel_scale_arcsec") val pixelScaleArcsec: Double?,
    @SerialName("filter_name") val filterName: String?,
    @SerialName("exposure_s") val exposureS: Double?,
    val gain: Long?,
    val offset: Long?,
    val binning: Long?,
    @SerialName("temperature_c") val temperatureC: Double?,
)

/** What was taken for an observation, counted from its own frames. */
@Serializable
data class CapturedFrames(
    /** Every frame taken. */
    @SerialName("frame_count") val frameCount: Long,
    /** How many of them were set aside later. */
    @SerialName("frames_excluded") val framesExcluded: Long,
    /** The total exposure of the frames kept, in seconds. */
    @SerialName("exposure_s") val exposureS: Double,
    /** How much of the plan is there, from 0 to 1. `None` when nothing was planned. */
    @SerialName("planned_fraction") val plannedFraction: Double?,
    /** When the first frame began. */
    @SerialName("started_at") val startedAt: String,
    /** When the last frame ended. */
    @SerialName("ended_at") val endedAt: String,
)

/** One fix the user means to try, kept with the night's schedule. */
@Serializable
data class ChecklistItem(
    @SerialName("item_id") val itemId: String,
    /** The name of the quality rule that raised the item. */
    val rule: String,
    /** The capture setting the item is about. */
    @SerialName("capture_setting") val captureSetting: CaptureSetting?,
    @SerialName("created_at") val createdAt: String,
    /** When the user last ticked the item. None: not ticked. */
    @SerialName("ticked_at") val tickedAt: String?,
    /** Every time the item was ticked, oldest first. The last one equals `ticked_at`. */
    @SerialName("tick_history") val tickHistory: List<String>,
    val note: String,
    /** The item in plain words, for display. Filled from the rule's plain wording, and from its purpose for an item stored without one. */
    val label: String,
)

/** Calibration frames the session takes after all the targets. */
@Serializable
data class DarkRow(
    /** The kind of frame. */
    @SerialName("frame_type") val frameType: String,
    /** A flat's filter; none for the others. */
    val filter: String,
    /** The exposure of one frame, in seconds. `None` for a bias, and for a flat whose exposure is found automatically. */
    @SerialName("exposure_s") val exposureS: Double?,
    val gain: Long?,
    val offset: Long?,
    val binning: Long?,
    /** Frames asked for: the largest count asked for this setting. */
    val count: Long,
    /** Frames taken tonight. */
    @SerialName("frames_taken") val framesTaken: Long,
)

/** The delegation state of every capability -- the observatory phase. */
@Serializable
data class DelegationPolicy(
    val id: String,
    @SerialName("capability_delegations") val capabilityDelegations: List<CapabilityDelegation>,
    @SerialName("updated_at") val updatedAt: String,
)

/** How often and how far to shift the pointing between exposures. */
@Serializable
data class DitherConfig(
    val enabled: Boolean,
    @SerialName("every_n_frames") val everyNFrames: Long,
    val pixels: Double,
)

/** The observatory's roof or dome and its mechanical interlock envelope. */
@Serializable
data class Enclosure(
    val id: String,
    @SerialName("enclosure_type") val enclosureType: String,
    val present: Boolean,
    @SerialName("park_azimuth_deg") val parkAzimuthDeg: Double,
    @SerialName("park_altitude_deg") val parkAltitudeDeg: Double,
    @SerialName("clearance_tolerance_deg") val clearanceToleranceDeg: Double,
    @SerialName("motion_timeout_s") val motionTimeoutS: Long,
    /** Hardware-control protocol driving this enclosure. */
    val protocol: String,
)

/** One row of a plan: a number of equal exposures. */
@Serializable
data class ExposureRequest(
    @SerialName("frame_type") val frameType: String,
    val filter: String,
    /** The exposure of one frame, in seconds. `None` only for a flat, whose exposure is then found automatically, and for a bias, which is taken with the camera's shortest. */
    @SerialName("exposure_s") val exposureS: Double?,
    val count: Long,
    @SerialName("delay_s") val delayS: Double,
    /** The camera's gain setting (a unitless index, not electrons per ADU). None: not set. */
    val gain: Long?,
    /** The constant the camera adds to every pixel. None: not set. */
    val offset: Long?,
    /** The binning factor (1 means no binning). None: not set. */
    val binning: Long?,
)

/** One failure of a device during the night. */
@Serializable
data class Fault(
    val time: String,
    val device: String,
    val reason: String,
    val recovered: Boolean,
)

/** One raw photograph of a target: what the Image Viewer counts. */
@Serializable
data class FrameTransfer(
    val path: String,
    val filter: String,
    @SerialName("exposure_s") val exposureS: Double?,
)

/** Where the camera points and how it is turned, with any mosaic panels. */
@Serializable
data class Framing(
    @SerialName("center_ra_deg") val centerRaDeg: Double,
    @SerialName("center_dec_deg") val centerDecDeg: Double,
    @SerialName("rotation_deg") val rotationDeg: Double,
    val panels: List<MosaicPanel>,
)

/** The workspace state that follows the user between devices. */
@Serializable
data class HandoffState(
    @SerialName("active_mode") val activeMode: String,
    @SerialName("selected_target") val selectedTarget: String?,
    /** The moment the planning screens work at, in ISO 8601 with a UTC offset. Null for Now. */
    @SerialName("planning_time") val planningTime: String?,
    val coordinates: Map<String, JsonElement>,
    val telemetry: Map<String, JsonElement>,
    @SerialName("origin_device") val originDevice: String,
    @SerialName("updated_at") val updatedAt: Double,
)

/** One line from a job's log. */
@Serializable
data class JobLogLine(
    val time: String,
    val level: String,
    val text: String,
)

/** One check a job made on what it measured. */
@Serializable
data class JobMeasurement(
    val pipeline: String,
    val name: String,
    val subject: String,
    @SerialName("subject_level") val subjectLevel: String,
    @SerialName("target_id") val targetId: String?,
    val reason: String,
    val outcome: String,
    val value: Double?,
    val limit: Double?,
    val unit: String?,
    @SerialName("limit_tier") val limitTier: String?,
    @SerialName("limit_derivation") val limitDerivation: String?,
    @SerialName("register_entry") val registerEntry: String?,
    @SerialName("action_taken") val actionTaken: String?,
    @SerialName("measured_at") val measuredAt: String,
    @SerialName("row_id") val rowId: Long?,
)

/** The answer of ``jobs:query``. */
@Serializable
data class JobQueryResult(
    val detail: String,
    val note: String,
    val count: Long?,
    val offset: Long?,
    val truncated: Boolean?,
    val jobs: List<AppJob>?,
    val job: AppJob?,
    @SerialName("log_lines") val logLines: List<JobLogLine>?,
    @SerialName("log_lines_total") val logLinesTotal: Long?,
    @SerialName("log_lines_shown") val logLinesShown: Long?,
    @SerialName("input_metrics") val inputMetrics: String?,
    @SerialName("output_metrics") val outputMetrics: String?,
    val warnings: List<JobMeasurement>?,
    @SerialName("check_count") val checkCount: Long?,
    @SerialName("checks_not_run_count") val checksNotRunCount: Long?,
    @SerialName("parameter_defaults") val parameterDefaults: List<String>?,
)

/** Who may write the library: this backend, or another program. */
@Serializable
data class LibraryClaimStatus(
    /** Another program holds the library, so this backend can only read. */
    @SerialName("read_only") val readOnly: Boolean,
    @SerialName("holder_process_id") val holderProcessId: Long?,
    @SerialName("holder_command") val holderCommand: String,
)

/** One panel of a mosaic grid and where its center is. */
@Serializable
data class MosaicPanel(
    /** Grid row, counted from 0. */
    val row: Long,
    /** Grid column, counted from 0. */
    val col: Long,
    /** Right ascension of the center, as hours, minutes and seconds. */
    @SerialName("ra_str") val raStr: String,
    /** Declination of the center, as degrees, minutes and seconds. */
    @SerialName("dec_str") val decStr: String,
    /** Right ascension of the center, in degrees. */
    @SerialName("ra_deg") val raDeg: Double,
    /** Declination of the center, in degrees. */
    @SerialName("dec_deg") val decDeg: Double,
    /** Short panel name such as "P1_2" (row 1, column 2). */
    @SerialName("panel_id") val panelId: String,
    /** How far the camera is turned, in degrees east of north (the way Ekos and KStars give it). 0 puts the grid rows along declination and the columns along right ascension. */
    @SerialName("rotation_deg") val rotationDeg: Double,
    /** What `rotation_deg` means, in words, for display. */
    @SerialName("rotation_convention") val rotationConvention: String,
    /** The four corners of the panel's field of view, in drawing order: lower left, lower right, upper right, upper left of the camera image. Empty when the field of view is not known. */
    val corners: List<SkyCorner>,
)

/** One thing the night holds, in running order. */
@Serializable
data class NightEvent(
    val kind: String,
    val state: String,
    @SerialName("start_utc") val startUtc: String?,
    @SerialName("end_utc") val endUtc: String?,
    /** How long it takes, in seconds. */
    @SerialName("duration_s") val durationS: Double,
    /** Of a setup or a target. */
    @SerialName("observation_id") val observationId: String?,
    /** What a setup under way does, in words. */
    val step: String?,
    /** Of a target: when the mount changes sides while its pictures are taken. `None` when it does not. The times do not allow for how long that takes. */
    @SerialName("meridian_flip_utc") val meridianFlipUtc: String?,
)

/** The Moon during the night that the plan shows. */
@Serializable
data class NightMoon(
    /** The lit part of the Moon, from 0 to 100. */
    @SerialName("illumination_percent") val illuminationPercent: Double,
    /** Whether it is up at sunset. With no rise or set, it says if it is up all night. */
    @SerialName("up_at_sunset") val upAtSunset: Boolean,
    /** When it rises between sunset and sunrise. `None` if it does not. */
    @SerialName("rise_utc") val riseUtc: String?,
    /** When it sets between sunset and sunrise. `None` if it does not. */
    @SerialName("set_utc") val setUtc: String?,
)

/** An observation as the apps read it. */
@Serializable
data class Observation(
    val id: String,
    @SerialName("target_id") val targetId: String,
    /** The equipment it is planned for. */
    @SerialName("configuration_id") val configurationId: String?,
    /** The observing night, ``YYYY-MM-DD``. `None` until it has one. */
    val night: String?,
    /** ``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``. */
    val status: String,
    val plan: ObservationPlan,
    /** What was taken. `None` with no frames. */
    val captured: CapturedFrames?,
    /** What is left to take and how long it takes. `None` when nothing is left, or the plan has no exposures. */
    val remaining: RemainingTime?,
    /** The dark and flat rows that the library does not hold for the light rows and the plan does not ask for, ready to be added to the plan. Empty when nothing is missing, or when it cannot be told. */
    @SerialName("missing_calibration") val missingCalibration: List<ExposureRequest>,
    /** How the equipment did. `None` until frames were taken, and while they are taken. */
    val performance: ObservationPerformance?,
    /** Why the library suggested it. Kept after you accept it. */
    val suggestion: Suggestion?,
    /** Your own text. */
    val notes: String,
    /** The job that ran it or suggested it. `None` for a night Ekos ran. */
    @SerialName("job_id") val jobId: String?,
    @SerialName("created_at") val createdAt: String,
    /** Counts the changes. A change made from an older copy is refused. */
    val revision: Long,
    /** Pictures of the sky planned. */
    @SerialName("light_frames") val lightFrames: Long,
    /** Those taken. */
    @SerialName("light_frames_taken") val lightFramesTaken: Long,
    /** Time the ones left take, in seconds. */
    @SerialName("light_left_s") val lightLeftS: Double,
    /** The one thing to say about it. `None` when it only waits for its turn. */
    val chip: ObservationChip?,
    /** Whether pictures were taken, so a changed plan would be another observation. */
    @SerialName("is_plan_fixed") val isPlanFixed: Boolean,
    /** "galaxy", "nebula", "cluster" or "star". Two for a cluster with a nebula. */
    @SerialName("target_kinds") val targetKinds: List<String>,
    /** The target is a known variable star, or a variable star was found in its field. */
    @SerialName("is_variable") val isVariable: Boolean,
    /** Your spectra found a star with emission lines in the target's field, or the target is such a star. A possible line counts; a glowing nebula does not. */
    @SerialName("has_emission_star") val hasEmissionStar: Boolean,
    /** Of the observation being taken: how many of its pictures got each word of the live check, such as {"good": 12, "clouded": 3}. Empty for the others. */
    @SerialName("frame_verdicts") val frameVerdicts: Map<String, Long>,
    /** When it is expected to start. `None` outside tonight's schedule and when done. */
    @SerialName("expected_start_utc") val expectedStartUtc: String?,
    /** When it is expected to end. */
    @SerialName("expected_end_utc") val expectedEndUtc: String?,
    /** ``"before_dark"``, ``"after_dawn"``, ``"overlaps"``, ``"not_up"``, ``"sets"`` or ``"late"`` when the plan cannot be kept, else `None`. */
    @SerialName("problem_kind") val problemKind: String?,
    /** When that happens. */
    @SerialName("problem_at_utc") val problemAtUtc: String?,
    /** The one it interrupts, or that interrupts it, for ``"overlaps"``. */
    @SerialName("problem_target") val problemTarget: String?,
    /** ``"start_time"``, ``"altitude"`` or ``"darkness"`` when the telescope waits for it. */
    @SerialName("wait_kind") val waitKind: String?,
    /** When that wait ends. */
    @SerialName("wait_until_utc") val waitUntilUtc: String?,
    /** Minutes the telescope stands still before it, after the observation before it, or after full darkness for the first one. `None` when under five. */
    @SerialName("gap_before_min") val gapBeforeMin: Long?,
    /** Degrees between the Moon and the target in the middle of its expected time or, without one, of the time it is high enough in full darkness. `None` outside tonight's schedule. */
    @SerialName("moon_distance_deg") val moonDistanceDeg: Double?,
    /** Whether moonlight is likely to spoil it: the Moon within 30 degrees, more than half lit and up during its expected pictures or, without them, while it is high enough in full darkness. */
    @SerialName("moon_is_close") val moonIsClose: Boolean,
)

/** The one thing to say about an observation. */
@Serializable
data class ObservationChip(
    /** What it says, for a program. */
    val code: String,
    /** The words to show, such as "Too low". */
    val label: String,
    /** How it looks. */
    val tone: String,
    /** A time to show after the words, as local clock time. `None` for none. */
    @SerialName("at_utc") val atUtc: String?,
)

/** How the equipment did during an observation's own exposures. */
@Serializable
data class ObservationPerformance(
    /** Typical guiding error for each axis, without single jumps. Look at this first. */
    @SerialName("guiding_rms_arcsec") val guidingRmsArcsec: Double?,
    /** Share of the guide frames that were lost, from 0 to 1. */
    @SerialName("guiding_lost_fraction") val guidingLostFraction: Double?,
    /** How far off the target the first slew ended. For a night, the average of all its plate solves. */
    @SerialName("pointing_error_arcsec") val pointingErrorArcsec: Double?,
    /** How fast the target moved while it was tracked. 0 when no drift shows. */
    @SerialName("tracking_drift_arcsec_per_min") val trackingDriftArcsecPerMin: Double?,
    /** Largest change of the focuser temperature since the last focus. */
    @SerialName("focus_change_c") val focusChangeC: Double?,
    /** Time between its exposures not spent on another observation. For a night, all the time from its first to its last picture that was not spent on a picture that is kept. */
    @SerialName("time_lost_s") val timeLostS: Double?,
    /** Remarks, one sentence or two each. */
    val notes: List<String>,
)

/** What an observation asks for. */
@Serializable
data class ObservationPlan(
    /** The rows, in order. */
    val exposures: List<ExposureRequest>,
    /** `None` for no dithering. */
    val dither: DitherConfig?,
    /** The lowest altitude to photograph the target at. */
    @SerialName("minimum_altitude_deg") val minimumAltitudeDeg: Double?,
    /** When it is to run. */
    val timing: String,
    /** The time `timing` is about. `None` with ``SOONEST``. */
    @SerialName("timing_at") val timingAt: String?,
    /** Where the camera points, with any mosaic panels. */
    val framing: Framing?,
    /** The total planned exposure, in seconds. */
    @SerialName("exposure_s") val exposureS: Double,
)

/** A night's schedule as the apps read it. */
@Serializable
data class ObservationSchedule(
    val id: String,
    /** The observing night, ``YYYY-MM-DD``: the local date it begins. */
    val night: String,
    /** The equipment the night is planned for. */
    @SerialName("configuration_id") val configurationId: String,
    /** ``suggested``, ``dismissed``, ``planned``, ``running``, ``complete`` or ``incomplete``. */
    val status: String,
    /** Why it has this status, in one sentence. */
    val reason: String,
    val observations: List<Observation>,
    /** The night's own calibration frames, which belong to no target: dark, flat and bias rows. They are taken after the targets, together with those of the observations, equal ones once: flats first, then darks and biases. */
    val calibration: List<ExposureRequest>,
    /** Of each row of `calibration`, in order, the frames taken: the library's frames of the night at its settings, at most its count. Worked out when the schedule is read and not stored, so `update` does not take it. `None` in a list of schedules. */
    @SerialName("calibration_taken") val calibrationTaken: List<Long>?,
    val checklist: List<ChecklistItem>,
    val weather: List<WeatherSample>,
    val faults: List<Fault>,
    /** The job that ran or suggested it. */
    @SerialName("job_id") val jobId: String?,
    @SerialName("created_at") val createdAt: String,
    /** Counts the changes. A change made from an older copy is refused. */
    val revision: Long,
    /** The Moon this night. `None` when the site is not known. */
    val moon: NightMoon?,
    /** Pictures of the sky planned tonight. */
    @SerialName("light_frames") val lightFrames: Long,
    /** Those taken. */
    @SerialName("light_frames_taken") val lightFramesTaken: Long,
    /** Time the ones still to take need, in seconds. */
    @SerialName("light_left_s") val lightLeftS: Double,
    /** The Sun's noon at the telescope with which this night begins. A picture taken from then on is from this night, whatever zone a screen is in. `None` when the site is not known. */
    @SerialName("night_starts_utc") val nightStartsUtc: String?,
    /** When the Sun sets before this night. */
    @SerialName("sunset_utc") val sunsetUtc: String?,
    /** When it is fully dark (Sun 18 degrees down). `None` if it never is. */
    @SerialName("dark_starts_utc") val darkStartsUtc: String?,
    /** When full darkness ends. */
    @SerialName("dark_ends_utc") val darkEndsUtc: String?,
    /** When the Sun rises after this night. */
    @SerialName("sunrise_utc") val sunriseUtc: String?,
    /** The night's own calibration frames and those of its observations, equal rows merged, in the order they are taken: flats, then darks, then biases. */
    @SerialName("night_darks") val nightDarks: List<DarkRow>,
    /** The night in running order: before each target its gap and setup, the calibration frames last. */
    @SerialName("night_events") val nightEvents: List<NightEvent>,
)

/** Which telescope the backend runs with, real or simulated. */
@Serializable
data class ObservatorySourceState(
    val source: String,
    /** The saved choice. It differs from `source` until the restart. */
    val chosen: String,
    /** The text of the status chip, or an empty text for the real telescope. */
    val label: String,
    @SerialName("restart_pending") val restartPending: Boolean,
    val starting: Boolean,
    val step: String,
    val ready: Boolean,
    val running: Boolean,
    val error: String?,
    @SerialName("missing_programs") val missingPrograms: List<String>,
    val notes: List<String>,
    val available: Boolean,
    @SerialName("unavailable_reason") val unavailableReason: String,
    @SerialName("library_copy") val libraryCopy: Map<String, JsonElement>,
    val failed: Boolean,
    val reason: String,
    val commands: SourceCommands?,
    val setup: SimulatorSetup,
    val launch: Map<String, JsonElement>?,
)

/** What is left of one row of a plan. */
@Serializable
data class RemainingExposure(
    /** The row's filter. */
    val filter: String,
    /** The exposure of one frame, in seconds. */
    @SerialName("exposure_s") val exposureS: Double,
    /** Frames taken and not set aside, whether or not they are in the library yet. */
    @SerialName("frames_taken") val framesTaken: Long,
    /** Frames the row asks for. */
    @SerialName("frames_planned") val framesPlanned: Long,
    /** The time the row still needs by the clock, in seconds. 0 when done. */
    @SerialName("time_s") val timeS: Double,
)

/** What is left of an observation, and how long it takes by the clock. */
@Serializable
data class RemainingTime(
    /** The time still needed, in seconds: the sum of the rows. It leaves out autofocus, and the moves and alignment between targets. */
    @SerialName("time_s") val timeS: Double,
    /** One entry for each row of the plan, in plan order, finished rows included. */
    val exposures: List<RemainingExposure>,
)

/** The current verdict, which rule produced it, and its freshness. */
@Serializable
data class SafetyAssessment(
    val verdict: String,
    @SerialName("triggering_rule_id") val triggeringRuleId: String?,
    @SerialName("assessed_at") val assessedAt: String,
    @SerialName("oldest_reading_at") val oldestReadingAt: String?,
)

/** One environmental threshold the safety monitor evaluates. */
@Serializable
data class SafetyRule(
    val id: String,
    val measurement: String,
    val comparison: String,
    @SerialName("unsafe_threshold") val unsafeThreshold: Double,
    @SerialName("marginal_threshold") val marginalThreshold: Double?,
    @SerialName("staleness_bound_s") val stalenessBoundS: Long,
)

/** The full configured set of environmental safety rules. */
@Serializable
data class SafetyRuleSet(
    val id: String,
    val rules: List<SafetyRule>,
    /** Duration conditions must remain continuously safe before the enclosure may reopen. */
    @SerialName("settling_period_s") val settlingPeriodS: Long,
)

/** The weather verdict, the enclosure and who may command the hardware. */
@Serializable
data class SafetyStatus(
    /** Saved safety rules. */
    @SerialName("rule_set") val ruleSet: SafetyRuleSet?,
    /** Verdict from a fresh weather reading. */
    val assessment: SafetyAssessment?,
    /** The configured enclosure. */
    val enclosure: Enclosure?,
    /** The enclosure's live motion state. */
    @SerialName("enclosure_state") val enclosureState: String?,
    /** Which capabilities this app may command. */
    @SerialName("delegation_policy") val delegationPolicy: DelegationPolicy?,
)

/** Which buttons the apps offer. */
@Serializable
data class SessionActions(
    val start: Boolean,
    val pause: Boolean,
    val skip: Boolean,
    val stop: Boolean,
    val park: Boolean,
    @SerialName("take_darks") val takeDarks: Boolean,
)

/** The row of the plan being taken. */
@Serializable
data class SessionExposure(
    val filter: String,
    @SerialName("exposure_s") val exposureS: Double,
    @SerialName("frames_taken") val framesTaken: Long,
    @SerialName("frames_planned") val framesPlanned: Long,
)

/** The session as every app shows it. */
@Serializable
data class SessionState(
    val state: String,
    @SerialName("target_id") val targetId: String?,
    @SerialName("target_name") val targetName: String?,
    val step: String?,
    val exposure: SessionExposure?,
    @SerialName("remaining_s") val remainingS: Double?,
    @SerialName("next_target_name") val nextTargetName: String?,
    val message: String?,
    val failed: Boolean,
    val refused: Boolean,
    @SerialName("step_label") val stepLabel: String?,
    @SerialName("step_is_held") val stepIsHeld: Boolean,
    val since: String,
    val can: SessionActions,
    @SerialName("start_needs_daylight") val startNeedsDaylight: Boolean,
    @SerialName("start_needs_solar_filter") val startNeedsSolarFilter: Boolean,
    @SerialName("start_near_sun") val startNearSun: List<String>,
    @SerialName("controls_locked") val controlsLocked: Boolean,
    @SerialName("night_exposure_s") val nightExposureS: Double?,
    @SerialName("night_left_s") val nightLeftS: Double?,
    @SerialName("night_setup_s") val nightSetupS: Double?,
    @SerialName("night_ends_at") val nightEndsAt: String?,
    @SerialName("aligned_targets") val alignedTargets: List<String>,
)

/** How far the setup of the simulator is. */
@Serializable
data class SimulatorSetup(
    /** ``unavailable``: this start of the app has no setup to run. ``restart``: Windows must restart, and the setup must then be started again. */
    val state: String,
    /** The step that runs with an estimate in percent, or why it failed. */
    val text: String,
)

/** One corner of a panel, as a point on the sky. */
@Serializable
data class SkyCorner(
    /** Right ascension, in degrees. */
    @SerialName("ra_deg") val raDeg: Double,
    /** Declination, in degrees. */
    @SerialName("dec_deg") val decDeg: Double,
)

/** What the app may command on a simulator. */
@Serializable
data class SourceCommands(
    val allowed: List<String>,
    val off: Map<String, String>,
    val error: String?,
)

/** The names found on a stack. */
@Serializable
data class StackIdentificationResult(
    val stars: List<AstrometryOverlayStar>,
    @SerialName("named_count") val namedCount: Long,
    @SerialName("photometry_count") val photometryCount: Long,
    @SerialName("spectroscopy_count") val spectroscopyCount: Long? = null,
    val objects: List<AstrometryOverlayObject>? = null,
    /** True when the stack has no real plate solution. */
    @SerialName("no_plate_solution") val noPlateSolution: Boolean? = null,
    val notes: List<String>? = null,
)

/** The star names of a stack, and whether a job is making them. */
@Serializable
data class StackIdentificationState(
    val running: Boolean,
    @SerialName("job_id") val jobId: String?,
    /** Share done, 0 to 1, while running. */
    val progress: Double?,
    val message: String?,
    val error: String?,
    val identification: StackIdentificationResult?,
)

/** One stacked image of a target, with the equipment it was made with. */
@Serializable
data class StackTransfer(
    /** The setup's short name, such as ASI533MM@405mm. */
    @SerialName("configuration_key") val configurationKey: String,
    @SerialName("configuration_id") val configurationId: String?,
    val camera: String,
    val telescope: String,
    @SerialName("focal_length_mm") val focalLengthMm: Double?,
    /** The frames in the stack, or `None` when it is not known. */
    @SerialName("frames_stacked") val framesStacked: Long?,
    /** When the stack was made, or `None` when it is not known. */
    @SerialName("created_at") val createdAt: String?,
    val filter: String,
    @SerialName("stacked_image") val stackedImage: String,
    @SerialName("job_id") val jobId: String,
    /** The moving objects found with this stack. */
    val asteroids: List<Map<String, JsonElement>>,
)

/** The answer to a request to stack. */
@Serializable
data class StackingStart(
    val status: String,
    @SerialName("job_id") val jobId: String,
    @SerialName("expected_output") val expectedOutput: String,
    @SerialName("log_file") val logFile: String,
    /** The job of the spectra, when the Luminance is stacked first in ``job_id``. */
    @SerialName("spectra_job_id") val spectraJobId: String? = null,
)

/** Why the library suggests an observation. */
@Serializable
data class Suggestion(
    /** One sentence for the user. */
    val reason: String,
    /** ``partly_measured``, or ``estimate`` for a best case. */
    val confidence: String,
    /** How much time to add, in seconds. */
    @SerialName("exposure_s") val exposureS: Double?,
    /** The faintest star the stack shows now. */
    @SerialName("limiting_magnitude_now") val limitingMagnitudeNow: Double?,
    /** The faintest star it would show with the time added. */
    @SerialName("limiting_magnitude_after") val limitingMagnitudeAfter: Double?,
    /** How much an hour lowers the noise, from 0 to 1. */
    @SerialName("noise_reduction_per_hour") val noiseReductionPerHour: Double?,
    /** ``imaging``, ``photometry`` or ``spectroscopy``. */
    val use: String,
)

/** Something the user must act on, decided by the backend. */
@Serializable
data class SystemAlert(
    val id: String,
    val kind: String,
    val message: String,
    val since: String,
)

/** What the ``system_state_update`` event carries, always whole. */
@Serializable
data class SystemState(
    val telescope: TelescopeStatus,
    /** The jobs that run now. */
    val processing: List<AppJob>,
    val health: Map<String, JsonElement>,
    val library: LibraryClaimStatus,
    /** What the user must act on now. `None` until the telescope was read. */
    val alerts: List<SystemAlert>?,
    /** The observing session. `None` until it was read. */
    val session: SessionState?,
)

/** A target's light frames from one camera. */
@Serializable
data class TargetCameraFrames(
    @SerialName("frame_count") val frameCount: Long,
    @SerialName("last_frame_time") val lastFrameTime: Double?,
)

/** What the target list filters and sorts on. */
@Serializable
data class TargetCameraIndex(
    val cameras: List<TargetCameraSummary>,
    val targets: Map<String, TargetCameras>,
)

/** A configured camera, and how many targets have light frames from it. */
@Serializable
data class TargetCameraSummary(
    val name: String,
    @SerialName("target_count") val targetCount: Long,
)

/** The cameras that took a target's light frames. */
@Serializable
data class TargetCameras(
    @SerialName("last_frame_time") val lastFrameTime: Double?,
    val cameras: Map<String, TargetCameraFrames>,
)

/** One stretched FITS picture of a target, as the picture list gives it. */
@Serializable
data class TargetPicture(
    val path: String,
    val kind: String,
    @SerialName("configuration_key") val configurationKey: String,
    val camera: String,
    @SerialName("focal_length_mm") val focalLengthMm: Double?,
    @SerialName("stack_path") val stackPath: String,
    @SerialName("is_default_configuration") val isDefaultConfiguration: Boolean,
    @SerialName("modified_time") val modifiedTime: Double,
    @SerialName("made_time") val madeTime: Double,
)

/** The main record for an astronomical target (like a galaxy or nebula). */
@Serializable
data class TargetTransfer(
    val id: String,
    @SerialName("common_name") val commonName: String,
    /** Hours, such as 18 53 35.08. Empty when it is not known. */
    val ra: String,
    /** Degrees, such as +33 01 45.03. Empty when it is not known. */
    val dec: String,
    @SerialName("position_unverified") val positionUnverified: Boolean,
    @SerialName("simbad_object_type") val simbadObjectType: String?,
    /** The length on the sky. Without a width and an angle, the object is drawn as a circle. */
    @SerialName("major_axis_arcmin") val majorAxisArcmin: Double?,
    /** The width. Sent only with the angle, and from the same catalog as the length. */
    @SerialName("minor_axis_arcmin") val minorAxisArcmin: Double?,
    /** The direction of the length, from north toward east. */
    @SerialName("position_angle_deg") val positionAngleDeg: Double?,
    /** What the object is, in plain words. Absent when it is not known. */
    val kind: String?,
    val stacks: List<StackTransfer>,
    @SerialName("exposure_s") val exposureS: Double,
    val frames: List<FrameTransfer>,
    /** The kind of sky object this is, read from the target's id. */
    @SerialName("object_type") val objectType: String,
)

/** What the telescope reports now. The values are texts to show. */
@Serializable
data class TelescopeStatus(
    val ra: String,
    val dec: String,
    val altitude: String,
    val azimuth: String,
    val temperature: String? = null,
    val humidity: String? = null,
    @SerialName("tracking_status") val trackingStatus: String,
    @SerialName("connection_status") val connectionStatus: String,
    @SerialName("track_mode") val trackMode: String? = null,
    @SerialName("pier_side") val pierSide: String? = null,
    @SerialName("target_name") val targetName: String? = null,
    @SerialName("camera_status") val cameraStatus: String? = null,
    @SerialName("camera_temperature") val cameraTemperature: String? = null,
    val filter: String? = null,
    @SerialName("focuser_position") val focuserPosition: Long? = null,
    /** How much the temperature changed since the last autofocus. */
    @SerialName("temperature_change_since_focus_c") val temperatureChangeSinceFocusC: Double? = null,
    /** The change after which the telescope focuses again. */
    @SerialName("refocus_limit_c") val refocusLimitC: Double? = null,
    @SerialName("guiding_history") val guidingHistory: List<JsonElement>? = null,
    @SerialName("guiding_state") val guidingState: String? = null,
    /** Why guiding cannot be started now. */
    @SerialName("guiding_start_refusal") val guidingStartRefusal: String? = null,
    @SerialName("guiding_rms_total") val guidingRmsTotal: Double? = null,
    @SerialName("guiding_limit_arcsec") val guidingLimitArcsec: Double? = null,
    @SerialName("guiding_level") val guidingLevel: String? = null,
    @SerialName("alignment_active") val alignmentActive: Boolean? = null,
    @SerialName("alignment_attempts") val alignmentAttempts: List<JsonElement>? = null,
    @SerialName("polar_alignment") val polarAlignment: Map<String, JsonElement>? = null,
    /** The frames being copied and measured now. */
    @SerialName("frame_copy") val frameCopy: Map<String, JsonElement>? = null,
    /** A stop of the tracking that nobody asked for. */
    @SerialName("unasked_stop") val unaskedStop: UnaskedStop? = null,
    /** Words to show in place of "Not connected", such as "Connecting". */
    @SerialName("connection_note") val connectionNote: String? = null,
    /** Words to show where there is no guiding error. */
    @SerialName("guiding_note") val guidingNote: String? = null,
)

/** A stop of the tracking that nobody asked for. */
@Serializable
data class UnaskedStop(
    val kind: String,
    @SerialName("at_unix_ms") val atUnixMs: Long,
)

/** A picture the way the app's viewer reads it. */
@Serializable
data class ViewerImage(
    val id: String,
    val min: Double,
    val max: Double,
    @SerialName("image_data") val imageData: String,
    val headers: List<Map<String, String>>,
    val path: String?,
    @SerialName("stretch_parameters") val stretchParameters: Map<String, Double>?,
    @SerialName("tonight_until") val tonightUntil: String?,
)

/** The weather at one moment, as the equipment reported it. */
@Serializable
data class WeatherSample(
    val time: String,
    @SerialName("ambient_temperature_c") val ambientTemperatureC: Double?,
    @SerialName("humidity_percent") val humidityPercent: Double?,
    @SerialName("dew_point_c") val dewPointC: Double?,
)
