/**
 * @fileoverview Core service module for communicating with the Astrometrics backend.
 * Handles base URL resolution, HTTP requests, and data mapping to frontend types.
 * Aligns with the Google TypeScript Style Guide.
 */

import { SessionState,
    TargetObject,
    TargetFileList,
    GroupedFrameStat,
    ProcessStatus,
    AnalysisResult,
    Spectrum,
    FitsHeaderEntry,
    TelescopeStatus,
    SystemHealth,
    OfflineCatalogReport,
    LiveGuidingStatus,
    RenderedImage,
    TargetPicture,
    MosaicPanel,
    FrameTransfer,
    Alignment,
    GuidingVerdict,
    NightPerformance,
    EquipmentLimits,
    ObjectVisibility,
    RpcInputs,
    RpcMethod,
    DeleteAnswer,
    BACKEND_ROUTES
} from '../types/backendTypes';

import {
    PlanetariumSource,
    CatalogSourcesResult,
    PlanetariumTarget,
    ObserverLocation,
    ConstellationLineSegment,
    PlanetariumCounts,
    DetectedFieldObjectsAnswer,
    StackSkyPicture
} from '../types/planetariumTypes';
import type { FilteredStarsAnswer } from '../types/starFilterTypes';



/** Answer to a request to stop a stacking job. */
/** The answer of `target:get_frame_header`: the header and the turn that shows the frame like the stack. */
export interface FrameHeaderAnswer {
    /** The FITS header cards. */
    entries: FitsHeaderEntry[];
    /** The quarter turn (0, 90, 180 or 270 degrees, clockwise) the viewer shows the frame with. */
    displayTurn: number;
}

export interface CancelProcessingResult {
    /** `cancelled`, `other_process` (the job runs in another program) or `none`. */
    status: string;
    /** Why the job was not stopped; null when it was. */
    message?: string | null;
}

/** Answer to a request to stop an analysis job. */
export interface CancelAnalysisResult {
    /** True if the job was stopped. */
    cancelled: boolean;
    /** Why the job was not stopped; null when it was. */
    reason?: string | null;
}

/** How much of the downloaded deep-star (Gaia DR3) catalog is installed, from planetarium:get_deep_catalog_status. */
export interface DeepCatalogStatus {
    /** True once any part of the catalog has been downloaded. */
    installed: boolean;
    /** True once every chunk of the sky has been downloaded. */
    complete: boolean;
    star_count: number;
    pixels_downloaded: number;
    pixels_total: number | null;
    healpix_level: number | null;
    magnitude_limit: number | null;
    size_megabytes: number;
    /** The command that downloads the catalog. */
    installCommand: string;
}

/** Camera sensor profile as returned by observatory:list_cameras. */
export interface EquipmentCameraProfile {
    name: string;
    /** Other spellings of the name, such as the one in the camera's image headers. */
    aliases?: string[];
    pixelSizeUm: number;
    sensorWidthPx: number;
    sensorHeightPx: number;
    /** The gain and read noise recorded for each camera setting. Empty when none is recorded. */
    sensorNoise?: import('../types/backendTypes').CameraNoiseSetting[];
}

/** Active equipment configuration with computed imaging geometry, from observatory:get_equipment_configuration. */
export interface EquipmentConfigurationResult {
    telescope: { name: string; focalLengthMm: number; focalRatio: number };
    camera: EquipmentCameraProfile;
    plateScaleArcsecPerPx: number;
    fovWidthDeg: number;
    fovHeightDeg: number;
}

/** One stored observatory configuration, as listed by observatory:list_configurations. */
export interface ObservatoryConfigurationChoice {
    id: string;
    name: string;
    camera: string;
    telescope: string;
    focalLengthMm: number;
}

/** The stored observatory configurations and the id of the default one (null when none is set). */
export interface ObservatoryConfigurationChoices {
    defaultId: string | null;
    configurations: ObservatoryConfigurationChoice[];
}

// Result of a bulk delegation-state change (observatory:enter_monitoring_mode /
// observatory:enter_controller_mode). Not a pydantic model, so not part of the
// auto-generated backendTypes.ts -- kept in sync by hand with
// wayfindinglib/observatory/control/capability_promotion.py's SafetyModeResult
// and backend/services/observatory/equipment_service.py's _outcome_as_dict.
export interface SafetyModeResult {
    applied: Record<string, string>;
    rejected: Record<string, string>;
}

/** One configured camera and how many targets have light frames from it. */
export interface TargetCameraSummary {
    name: string;
    targetCount: number;
}

/** A target's light-frame count and newest frame time for one camera. */
export interface TargetCameraFrames {
    frameCount: number;
    lastFrameTime: number | null;
}

/** Response of target:get_camera_index: what the target list filters and sorts on. */
export interface TargetCameraIndex {
    cameras: TargetCameraSummary[];
    targets: Record<string, {
        lastFrameTime: number | null;
        cameras: Record<string, TargetCameraFrames>;
    }>;
}

/** The shared workspace state that follows the user between devices (handoff:*). */
export interface HandoffState {
    active_mode: string;
    selected_target: string | null;
    /** The moment the planning screens work at (ISO 8601 with a UTC offset), or null for Now. */
    planning_time: string | null;
    coordinates: Record<string, any>;
    telemetry: Record<string, any>;
    origin_device: string;
    updated_at: number;
}

/**
 * The response of every RPC method the backend serves. What a method takes is
 * generated from the backend (`RpcInputs`).
 *
 * The keys must be exactly the generated `RpcMethod` names from
 * backend/public_interface.py; `ActionRegistryMatchesBackend` below fails to
 * compile when they differ.
 */
export interface ActionRegistry {
    // Targets
    "target:list": { response: TargetObject[] };
    "target:get": { response: TargetObject[] | TargetObject | null };
    "target:create": { response: TargetObject | null };
    "target:lookup": { response: import('../types/backendTypes').TargetLookup };
    "target:update": { response: TargetObject | null };
    "target:delete": { response: DeleteAnswer | null };
    "target:get_files": { response: TargetFileList };
    "target:get_frame_statuses": { response: import('../types/backendTypes').FrameStatusReport };
    "target:put_back_frames": { response: { restored: string[] } };
    "target:get_camera_index": { response: TargetCameraIndex };
    "target:get_frames_grouped": { response: GroupedFrameStat[] };
    "target:add_data": { response: boolean };
    "target:send_to_phone": { response: { path: string; method: string; device?: string } };
    "target:refresh": { response: void };
    "target:get_frame_header": { response: FrameHeaderAnswer };

    // Astronomy & Stellar Library
    "astronomy:visible": { response: ObjectVisibility[] };
    "astronomy:list": { response: Spectrum[] };
    "astronomy:count": { response: number };
    "astronomy:get": { response: Spectrum | null };
    "astronomy:analyze_periodicity": { response: Spectrum | null };
    "astronomy:delete": { response: DeleteAnswer | null };
    "astronomy:get_overlay_stars": { response: { stars: any[]; reason: string | null } };
    "astronomy:target_data_availability": { response: Record<string, { hasSpectra: boolean; hasPhotometry: boolean; starCount: number }> };
    "planetarium:get_sources": { response: PlanetariumSource[] };
    "planetarium:get_targets": { response: PlanetariumTarget[] };
    "planetarium:get_visibility": { response: ObjectVisibility[] };
    "planetarium:get_observer_location": { response: ObserverLocation | null };
    "planetarium:get_catalog_sources": { response: CatalogSourcesResult };
    "planetarium:get_deep_catalog_status": { response: DeepCatalogStatus };
    "planetarium:get_constellation_lines": { response: ConstellationLineSegment[] };
    "planetarium:get_counts": { response: PlanetariumCounts };
    "planetarium:get_galaxy_targets": { response: string[] };
    "planetarium:get_detected_field_objects": { response: DetectedFieldObjectsAnswer };
    "stars:query_filtered": { response: FilteredStarsAnswer };
    "planetarium:get_stack_pictures": { response: StackSkyPicture[] };

    // Equipment Configuration
    "observatory:list_cameras": { response: EquipmentCameraProfile[] };
    "observatory:get_equipment_configuration": { response: EquipmentConfigurationResult | null };
    "telescope:slew_target": { response: boolean };
    "observatory:list_configurations": { response: ObservatoryConfigurationChoices };
    "observatory:set_default_configuration": { response: boolean };
    "observatory:set_active_camera": { response: boolean };
    "observatory:get_active_telescope": { response: import('../types/backendTypes').Telescope | null };
    "observatory:set_active_telescope": { response: boolean };
    "observatory:get_source": { response: import('./observatoryService').ObservatorySourceState };
    "observatory:set_source": { response: { restarting: boolean; source: string };
    };
    "observatory:enter_monitoring_mode": { response: SafetyModeResult;
    };
    "observatory:enter_controller_mode": { response: SafetyModeResult;
    };

    // System
    "system:save": { response: void };
    "system:catalog_status": { response: OfflineCatalogReport };
    "system:health": { response: SystemHealth };
    "system:static_mounts": { response: StaticMount[] };
    "system:can_locate": { response: { available: boolean; reason: 'offline' | 'no_service' | null } };
    "system:locate": { response: { found: boolean; latitude?: number; longitude?: number; elevation?: number } };
    "system:get_config": { response: Record<string, Record<string, any>> };
    "system:save_config": { response: boolean };
    "system:cameras": { response: string[] };
    "system:filters": { response: string[] };
    "system:notifications": { response: Record<string, any>[] };
    "system:frontend_log": { response: void };


    // Telescope
    "telescope:status": { response: TelescopeStatus };
    "telescope:slew_coordinates": { response: boolean };
    "telescope:park": { response: boolean };
    "telescope:unpark": { response: boolean };
    "telescope:set_tracking": { response: boolean };
    "telescope:manual_move": { response: boolean };
    "telescope:set_slew_rate": { response: boolean };
    "telescope:abort_motion": { response: boolean };
    "telescope:focus_move": { response: boolean };
    "telescope:get_focuser_position": { response: number };
    "telescope:refocus": { response: boolean };
    "telescope:set_filter": { response: boolean };
    "telescope:indi_devices": { response: string[] };
    "telescope:indi_properties": { response: Record<string, any> };
    "telescope:set_indi_property": { response: boolean };
    "telescope:sync": { response: boolean };
    "telescope:is_syncing": { response: boolean };
    "telescope:alignment_start": { response: boolean };
    "telescope:alignment_stop": { response: boolean };
    "telescope:sync_logs": { response: { status: string; guideLogsDownloaded: number; guidingSamplesIngested: number; fitsSolvesRecorded: number; message: string } };

    // A phone's access
    "phone:get_access": { response: import('./phoneAccessService').PhoneAccess };
    "phone:create_key": { response: import('./phoneAccessService').PhoneAccess };
    "phone:remove_key": { response: import('./phoneAccessService').PhoneAccess };

    // Guiding
    "guiding:status": { response: LiveGuidingStatus };
    "guiding:start": { response: boolean };
    "guiding:stop": { response: boolean };
    "guiding:capture_frame": { response: boolean };

    // Observation Execution (wayfindinglib). Covers the operations whose
    // inputs are plain data; session advancement, meridian flips, and fault
    // recovery take injected callables and are driven in-process, not here.

    // The plan of a night. `plan:current_schedule` is tonight's schedule or null (a read never makes one).
    // A write to the package sends the `plan:changed` event, a write to an observation
    // `observations:changed`. A write answers with the `conflict` error (current revision in its
    // details) when `expected_revision` is out of date.
    "plan:current_schedule": { response: import('../types/backendTypes').ObservationSchedule | null };
    "plan:edit_schedule": { response: import('../types/backendTypes').ObservationSchedule };
    "plan:arrange_schedule": { response: import('../types/backendTypes').ObservationSchedule };
    "plan:get_clouds": { response: import('../types/backendTypes').CloudForecast };
    "plan:add_to_tonight": { response: import('../types/backendTypes').ObservationSchedule };
    "plan:list_observations": { response: import('../types/backendTypes').Observation[] };
    "plan:create_observation": { response: import('../types/backendTypes').Observation };
    "plan:plan_again": { response: import('../types/backendTypes').Observation };
    "plan:edit_observation": { response: import('../types/backendTypes').Observation };

    // Ingestion
    "ingestion:start": { response: { jobId: string } };
    "ingestion:status": { response: { status: string; progress: string; logs: string[] } };
    "ingestion:scan": { response: { folders: string[]; reachable?: boolean } };
    "ingestion:stats": { response: { fileCount: number; resolvedFolder?: string } };
    "ingestion:list_files": { response: { files: string[]; resolvedFolder?: string } };
    "ingestion:reindex": { response: string };

    // Processing
    "processing:stack": { response: ProcessStatus;
    };
    "processing:siril_open": { response: boolean };
    "processing:cancel": { response: CancelProcessingResult };
    "processing:status": { response: { processing: boolean } };
    // Stack some of a target's frames apart from its library stack and measure the noise of each result.
    "processing:stack_summary": { response: import('../types/backendTypes').StackSummary };
    // Makes a stack's preview picture again (a background job): the answer is the result, or the job to follow.
    "processing:remake_preview": { response: import('../types/backendTypes').StackReviewStart };
    // What a stack would do with its frames (a background job that stacks nothing): the answer is the
    // prediction, or the job to follow. `image_files` are the frames the Stack Frames click would send.
    "processing:check_stack": { response: import('../types/backendTypes').StackReviewStart };
    // Compares a stack with the previous one (a background job): the answer is the report, or the job to follow.
    "quality:measure_stack": { response: import('../types/backendTypes').StackReviewStart };
    // The frames the stacker set aside for a target, each with the reason it has on record.
    "quality:set_aside_frames": { response: import('../types/backendTypes').SetAsideFrameTransfer[] };
    // A typical frame of a frame's night and one reference star in both, for the Blink button (a read; nothing is stored).
    "quality:choose_blink_pair": { response: import('../types/backendTypes').BlinkPair };

    // The stored measurements of a target.
    "quality:query": { response: import('../types/backendTypes').QualityMeasurement[] };
    // The job history, read-only, the app's one job read. detail 'full' adds each job's stored input and
    // output numbers; 'warnings' lists the warnings one job detected (job_id required). `limit` is 1 to 500,
    // `lines` 1 to 100000; `before` pages back by creation time; `max_line_chars: null` keeps log lines whole.
    "jobs:query": { response: import('../types/backendTypes').JobQueryResult };

    // Analysis
    "analysis:analyze_image": { response: AnalysisResult };
    "analysis:get_results": { response: AnalysisResult | null };
    "analysis:cancel": { response: CancelAnalysisResult };
    // Runs astrometry on a stack, which names its detected stars (a job of the analysis type), and reads the saved names.
    "analysis:identify_stack": { response: { status: string; jobId: string } };
    "analysis:get_stack_identification": { response: import('./astronomyService').StackIdentificationState };

    // Imaging
    "imaging:capture": { response: string };
    "imaging:stop_capture": { response: boolean };

    // Images
    "images:list_pictures": { response: TargetPicture[] };
    "images:get_target_frame": { response: string };
    "images:get_light_frame_data": { response: RenderedImage };
    "images:convert_fits": { response: RenderedImage };
    "images:measure_star_profile": { response: import('../types/backendTypes').StarProfileMeasurement };
    "images:map_position": { response: { x: number | null; y: number | null; method: string; note: string } };
    "images:measure_detections": { response: import('../types/backendTypes').FoundStars };
    "images:delete": { response: DeleteAnswer };
    "images:last": { response: { id: string; min: number; max: number; image_data: string; path: string } | null };
    "images:last_quality": { response: import('../types/backendTypes').ImageQuality | null };

    // Calibration
    "calibration:measure_sensor_noise": { response: import('../types/backendTypes').SensorNoiseMeasurement };



    // Mosaic
    "mosaic:preview": { response: MosaicPanel[] };

    // The observing session, the run of tonight's package
    "sequencer:begin": { response: SessionState };
    "sequencer:pause": { response: SessionState };
    "sequencer:skip": { response: SessionState };
    "sequencer:stop": { response: SessionState };
    "sequencer:status": { response: SessionState };

    // A script's call of a public library method, run in the backend (the app's window never sends it).
    "library:call": { response: unknown };

    // Documentation
    "docs:get_topic": { response: { id: string; title: string; content: string } };
    /** Opens a screen and selects a target (and, in Image Processing or the Astronomy Manager, a star by its library record id) there. */
    "ui:show": { response: void };
    /** The names of the app's displays, in screen order. */
    "ui:get_displays": { response: string[] };
    /** What the user has selected now: the open screen, the target and the star. */
    "ui:get_selection": { response: {
            view: string | null;
            target: { id: string; name: string } | null;
            star: { id: string | null; name: string | null; library_id: string | null; ra: number | null; dec: number | null } | null;
        };
    };
    /** Saves a picture of the desktop app's main window and gives its path. With `path`, the picture is also copied there. */
    "ui:save_screenshot": { response: { path: string; width: number; height: number } };
    /** Saves a picture of the desktop app's main window as `<name>.png`, in the user guides' picture folder (`docs`) or the scratch folder. */
    "ui:capture_window": { response: { path: string; width: number; height: number } };
    /** Image Processing tells the backend what is picked now, for scripts and the AI (`ui:get_selection`). The star's `x` and `y` count pixels from 1, on the picture shown. */
    "ui:set_selection": { response: {
            target: string | null;
            path: string | null;
            kind: 'stack' | 'frame' | null;
            star: { id: string | null; name: string | null; library_id: string | null; ra: number | null; dec: number | null; x: number | null; y: number | null } | null;
            set_at: string | null;
        };
    };

    // How the equipment did on past nights, and what it normally manages (reads).
    // The list of nights leaves out the measured points (`timeSeries`) of each alignment.
    "performance:query": { response: (NightPerformance & GuidingVerdict)[] };
    "performance:get": { response: (NightPerformance & GuidingVerdict) | null };
    "performance:query_newest_alignments": { response: Alignment[] };
    "performance:get_limits": { response: EquipmentLimits | null };

    // Quality advice (reads)
    "observatory:safety_status": { response: import('../types/backendTypes').SafetyStatus };
    "calibration:query": { response: import('../types/backendTypes').CalibrationQueryResult };

    // Hand-off of the workspace to a paired phone
    "handoff:get_state": { response: HandoffState };
    "handoff:update_state": { response: HandoffState };
}

/** `true` when the two key unions are exactly the same. */
type SameKeys<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;

/** Accepts only `true`, so a `false` check fails to compile. */
type MustBeTrue<T extends true> = T;

/**
 * Fails to compile when `ActionRegistry` names a method the backend does not
 * serve, or misses one it does. Regenerate backendTypes.ts with
 * build/codegen/generate-types.sh after changing backend/public_interface.py.
 */
export type ActionRegistryMatchesBackend = MustBeTrue<SameKeys<keyof ActionRegistry, RpcMethod>>;

/**
 * Resolves the backend base URL according to defined priority rules.
 *
 * Priority: the address Electron's main process gave the preload bridge (it knows the real port),
 * then the `backendUrl` override in local storage, then the `BACKEND_URL` and `VITE_BACKEND_URL`
 * variables, then the default port.
 * @return The base URL without a trailing slash.
 */
export function getBackendBase(): string {
    // The address Electron's main process gave the preload script (from ASTROMETRICS_PORT).
    try {
        const electronBase = typeof window !== 'undefined' ? window.astrometrics?.backend?.baseUrl : '';
        if (electronBase) return electronBase.replace(/\/$/, '');
    } catch {
        // Ignore errors reading the bridge.
    }

    try {
        const stored =
            typeof window !== 'undefined'
                ? window.localStorage.getItem('backendUrl')
                : null;
        if (stored) {
            const storedUrl = stored.replace(/\/$/, '');
            if (/^https?:\/\//i.test(storedUrl)) return storedUrl;
            if (/^[^/]+(:\d+)?$/i.test(storedUrl)) {
                return `http://${storedUrl}`;
            }
            return storedUrl;
        }
    } catch {
        // Ignore errors reading from localStorage.
    }

    // Check runtime env var (for Electron)
    if (typeof process !== 'undefined' && process.env.BACKEND_URL) {
        return String(process.env.BACKEND_URL).replace(/\/$/, '');
    }

    if (
        typeof import.meta !== 'undefined' &&
        import.meta.env &&
        import.meta.env.VITE_BACKEND_URL
    ) {
        return String(import.meta.env.VITE_BACKEND_URL).replace(/\/$/, '');
    }

    // Plain browser or dev server with no Electron bridge: the backend's default port.
    return 'http://127.0.0.1:5000';
}

/**
 * Builds a full absolute backend URL from a relative path.
 * @param path The route's path, such as `BACKEND_ROUTES.rpc`.
 * @return The full absolute URL.
 */
export function getBackendUrl(path: string): string {
    const base = getBackendBase();
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    return `${base}${normalizedPath}`;
}

/**
 * Sets or clears the runtime backend base URL override in localStorage.
 * @param url The new backend URL, or null to clear the override.
 */
export function setBackendBase(url: string | null): void {
    if (typeof window === 'undefined') return;
    if (!url) {
        window.localStorage.removeItem('backendUrl');
    } else {
        window.localStorage.setItem('backendUrl', url.replace(/\/$/, ''));
    }
    try {
        const resolved = getBackendBase();
        window.dispatchEvent(
            new CustomEvent('astrometrics:backendChange', { detail: resolved })
        );
    } catch {
        // Ignore notification failures.
    }
}

/**
 * Parses a failed fetch Response into a human-readable string.
 *
 * The backend answers every well-formed JSON-RPC call with HTTP 200, even when
 * the call failed. A response that is not OK therefore comes from below the RPC
 * layer: a request that was not valid JSON-RPC, or a missing or wrong session
 * token.
 * @param response The Response object from a failed fetch.
 * @return A descriptive error message.
 */
export async function parseResponseError(response: Response): Promise<string> {
    const body: any = await response.json().catch(() => null);
    if (body && typeof body === 'object' && body.error) {
        return `[RPC Error ${body.error.code}] ${body.error.message}`;
    }
    return `${response.status} ${response.statusText}`;
}

import { emitToast } from '../utils/emitToast';
import { BackendError, presentBackendError } from './backendError';
import { rpcSocket } from '../utils/socketClient';
export { BackendError } from './backendError';

/** Default timeout in milliseconds for standard RPC requests (45 seconds). */
export const DEFAULT_RPC_TIMEOUT_MS = 45000;

/** Extended timeout in milliseconds for heavy analytics or batch processing requests (90 seconds). */
export const EXTENDED_RPC_TIMEOUT_MS = 90000;

/** Actions that perform heavy database aggregations, plate solving, or frame analysis. */
const HEAVY_ACTIONS: ReadonlySet<RpcMethod> = new Set<RpcMethod>([
    'performance:query',
    'performance:get',
    'performance:query_newest_alignments',
    'performance:get_limits',
    'telescope:sync_logs',
    'processing:stack',
    'processing:status',
    'astronomy:visible',
    'astronomy:target_data_availability',
    'images:last',
    'images:last_quality',
    'telescope:slew_target',
]);

/**
 * Idempotent read actions that are safe to deduplicate (in-flight request coalescing)
 * and safe to automatically retry on transient network or timeout failures.
 */
const IDEMPOTENT_READ_ACTIONS: ReadonlySet<RpcMethod> = new Set<RpcMethod>([
    'performance:query',
    'performance:get',
    'performance:query_newest_alignments',
    'performance:get_limits',
    'plan:current_schedule',
    'plan:get_clouds',
    'plan:list_observations',
    'target:get_frame_statuses',
    'processing:stack_summary',
    'quality:set_aside_frames',
    'quality:choose_blink_pair',
    'observatory:safety_status',
    'calibration:query',
    'planetarium:get_constellation_lines',
    'planetarium:get_sources',
    'planetarium:get_stack_pictures',
    'planetarium:get_deep_catalog_status',
    'target:list',
    'target:get',
    'target:get_camera_index',
    'target:get_frames_grouped',
    'target:get_frame_header',
    'astronomy:list',
    'astronomy:count',
    'astronomy:get',
    'astronomy:visible',
    'astronomy:target_data_availability',
    'planetarium:get_counts',
    'planetarium:get_galaxy_targets',
    'planetarium:get_detected_field_objects',
    'stars:query_filtered',
    'observatory:get_equipment_configuration',
    'observatory:get_active_telescope',
    'observatory:list_cameras',
]);

/** In-flight request map for coalescing identical concurrent idempotent read queries. */
const inFlightRequests = new Map<string, Promise<any>>();

/**
 * Optional settings for a single callBackend request.
 */
export interface CallBackendOptions {
    /**
     * Cancels the request when signalled. A cancelled call rejects with an
     * `AbortError` and shows no error toast, since cancelling is deliberate.
     */
    signal?: AbortSignal;
    /**
     * Milliseconds to wait before aborting the request. Defaults to 45000ms
     * (or 90000ms for heavy processing/session aggregations).
     */
    timeoutMs?: number;
    /**
     * When true, does not emit a toast notification on timeout or error (useful for background polling).
     */
    silent?: boolean;
    /** Says which refusals the caller handles itself, by asking the user: they get no toast. */
    silentWhen?: (error: BackendError) => boolean;
    /**
     * Maximum number of automatic retries on transient network/timeout failure.
     * Defaults to 1 for idempotent read actions, 0 for mutating commands.
     */
    maxRetries?: number;
}

/**
 * Dispatches a single RPC attempt with individual timeout handling.
 *
 * @param {string} action - RPC action name.
 * @param {unknown} params - Action parameters payload.
 * @param {number} timeoutMs - Timeout duration in milliseconds.
 * @param {AbortSignal} [signal] - Optional parent cancellation signal.
 * @returns {Promise<unknown>} Result data on success.
 */
async function executeRpcAttempt<A extends keyof ActionRegistry>(
    action: A,
    params: RpcInputs[A],
    timeoutMs: number,
    signal?: AbortSignal
): Promise<ActionRegistry[A]["response"]> {
    const controller = new AbortController();
    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    let didTimeout = false;

    if (timeoutMs > 0) {
        timeoutId = setTimeout(() => {
            didTimeout = true;
            controller.abort(new Error(`Request timed out after ${timeoutMs}ms`));
        }, timeoutMs);
    }

    if (signal) {
        if (signal.aborted) {
            controller.abort(signal.reason);
        } else {
            signal.addEventListener('abort', () => {
                controller.abort(signal.reason);
            }, { once: true });
        }
    }

    try {
        if (rpcSocket.isOpen()) {
            // Over the socket, a timeout or cancel stops waiting for the reply.
            const sent = rpcSocket.call(action, params);
            const data = await new Promise<ActionRegistry[A]["response"]>((resolve, reject) => {
                const onAbort = () => {
                    sent.cancel();
                    reject(controller.signal.reason);
                };
                if (controller.signal.aborted) return onAbort();
                controller.signal.addEventListener('abort', onAbort, { once: true });
                sent.promise.then(resolve as (value: unknown) => void, reject).finally(() => {
                    controller.signal.removeEventListener('abort', onAbort);
                });
            });
            backendReadySeen = true;
            return data;
        }

        const url = getBackendUrl(BACKEND_ROUTES.rpc);
        const requestId = Math.floor(Math.random() * 1000000).toString();

        const requestBody = JSON.stringify({
            jsonrpc: '2.0',
            method: action,
            params: params,
            id: requestId
        });
        // The route needs the session token. A 401 means the backend started
        // again with a new one, so ask for it once more and repeat the call.
        let response = await postRpc(url, requestBody, controller.signal);
        if (response.status === 401) {
            resetSessionToken();
            response = await postRpc(url, requestBody, controller.signal);
        }

        if (!response.ok) {
            const errorText = await parseResponseError(response);
            throw new Error(errorText);
        }

        const body = await response.json();
        if (body.error) {
            const data = body.error.data;
            throw new BackendError({
                code: data?.code ?? 'internal',
                message: data?.message ?? body.error.message ?? `RPC Error: ${JSON.stringify(body.error)}`,
                details: data?.details,
                retryable: data?.retryable,
                requestId: data?.requestId,
                report: data?.report,
            });
        }

        backendReadySeen = true;
        if (body.result && body.result.status === 'success') {
            return body.result.data;
        }

        throw new Error('Malformed RPC response envelope');
    } catch (error: any) {
        if (didTimeout) {
            const timeoutError = new Error(`Request timed out for ${action}`);
            (timeoutError as any).didTimeout = true;
            throw timeoutError;
        }
        throw error;
    } finally {
        if (timeoutId) {
            clearTimeout(timeoutId);
        }
    }
}

/** True while the backend is restarting on purpose (an observatory source switch). */
let backendRestarting = false;

/**
 * Tells the client the backend is restarting on purpose, so failed calls show no toasts.
 * It stays set until the page reloads, or until a caller clears it after a failed restart.
 *
 * @param {boolean} restarting - True when a restart starts, false to clear it.
 */
export function setBackendRestarting(restarting: boolean): void {
    backendRestarting = restarting;
}

/**
 * Says whether the backend is restarting on purpose, so callers can treat a lost connection as expected.
 *
 * @return {boolean} True between {@link setBackendRestarting}(true) and the page reload or a clear.
 */
export function isBackendRestarting(): boolean {
    return backendRestarting;
}

/** Longest the readiness gate waits for the backend to finish starting, in milliseconds. */
export const BACKEND_READY_TIMEOUT_MS = 60000;

/** Pause between readiness checks while the backend is still starting, in milliseconds. */
const BACKEND_READY_POLL_MS = 500;

/** The one readiness wait that every call made during start-up shares. */
let backendReadyPromise: Promise<void> | null = null;

/** True once the backend has answered `/api/ready` with success during this page load. */
let backendReadySeen = false;

/**
 * Forgets that the backend was ready, so the next call waits again.
 * Used by tests and after a deliberate backend restart.
 */
export function resetBackendReadiness(): void {
    backendReadyPromise = null;
    backendReadySeen = false;
}

/**
 * Waits until the backend says it is ready (`/api/ready`), or until a timeout.
 *
 * Every call made while the app starts shares one wait, so nothing is sent
 * before the backend can answer. It never rejects: after the timeout the call
 * goes ahead and fails (or succeeds) on its own. Only the Electron app uses the
 * gate, because only there does the window open before the backend is up.
 *
 * @returns {Promise<void>} Resolves when the backend is ready or the wait times out.
 */
export function waitForBackendReady(): Promise<void> {
    if (backendReadySeen || typeof window === 'undefined' || !window.astrometrics?.backend?.baseUrl) {
        return Promise.resolve();
    }
    if (!backendReadyPromise) {
        backendReadyPromise = (async () => {
            const deadline = Date.now() + BACKEND_READY_TIMEOUT_MS;
            while (Date.now() < deadline) {
                try {
                    const response = await fetch(getBackendUrl(BACKEND_ROUTES.ready));
                    if (response.ok) {
                        backendReadySeen = true;
                        return;
                    }
                } catch {
                    // The backend is not listening yet; try again below.
                }
                await new Promise((resolve) => setTimeout(resolve, BACKEND_READY_POLL_MS));
            }
        })();
    }
    return backendReadyPromise;
}

/**
 * Handles retries with backoff for idempotent RPC calls.
 *
 * @param {string} action - RPC action name.
 * @param {unknown} params - Action parameters payload.
 * @param {CallBackendOptions} [options] - Call options.
 * @returns {Promise<unknown>} Result data.
 */
async function callBackendInternal<A extends keyof ActionRegistry>(
    action: A,
    params: RpcInputs[A],
    options?: CallBackendOptions
): Promise<ActionRegistry[A]["response"]> {
    const isIdempotent = IDEMPOTENT_READ_ACTIONS.has(action);
    const defaultTimeout = HEAVY_ACTIONS.has(action) ? EXTENDED_RPC_TIMEOUT_MS : DEFAULT_RPC_TIMEOUT_MS;
    const timeoutMs = options?.timeoutMs ?? defaultTimeout;
    const maxRetries = options?.maxRetries ?? (isIdempotent ? 1 : 0);

    await waitForBackendReady();

    let attempt = 0;
    while (true) {
        try {
            return await executeRpcAttempt(action, params, timeoutMs, options?.signal);
        } catch (error: any) {
            attempt++;
            const isAbortedByUser = options?.signal?.aborted;
            const isTransient = error?.didTimeout || error?.name === 'TypeError' || error?.message?.includes('fetch');

            if (!isAbortedByUser && isIdempotent && attempt <= maxRetries && isTransient) {
                // Linear backoff before retry (1000ms * attempt)
                await new Promise((resolve) => setTimeout(resolve, 1000 * attempt));
                continue;
            }

            // While the backend restarts on purpose, every failed call is expected. A background
            // read that times out or cannot connect is a status (the connection chip shows it),
            // not an error. Only the throw below tells the caller.
            const isNetworkFailure = error?.name === 'TypeError' || /failed to fetch|networkerror|network request failed/i.test(String(error?.message ?? ''));
            // A read that cannot connect is quiet (above). A user-requested action that fails still shows its error,
            // even before the backend has first answered.
            const quiet = options?.silent || backendRestarting || (isIdempotent && (error?.didTimeout || isNetworkFailure));

            if (error?.didTimeout) {
                const msg = `Request timed out for ${action}`;
                if (!quiet) {
                    emitToast(msg, 'error', `API:${action}`);
                }
                throw new Error(msg, { cause: error });
            }

            if (error?.name === 'AbortError') {
                throw error;
            }

            if (error instanceof BackendError) {
                // A background read that fails because a device or remote computer is
                // unreachable is a status (the status chips show it), not an error.
                // So is any error the backend marks as a status (`report: 'status'`).
                const isUnavailableRead = isIdempotent && error.code === 'external_service';
                const isStatus = error.report === 'status';
                if (!quiet && !isUnavailableRead && !isStatus && !options?.silentWhen?.(error)) {
                    const presentation = presentBackendError(error);
                    emitToast(presentation.text, presentation.kind, `API:${action}`);
                }
                throw error;
            }

            const msg = error?.message || String(error);
            if (!quiet) {
                emitToast(msg, 'error', `API:${action}`);
            }
            throw error;
        }
    }
}

/**
 * Sends one JSON-RPC request over HTTP with the session token.
 *
 * @param url The RPC route's address.
 * @param body The JSON-RPC request, as text.
 * @param signal Cancels the request.
 * @return The HTTP response.
 */
async function postRpc(url: string, body: string, signal: AbortSignal): Promise<Response> {
    // The token lookup is not cancelled by the signal itself, so stop waiting
    // for it when the request is cancelled or times out.
    const token = await new Promise<string>((resolve) => {
        if (signal.aborted) return resolve('');
        signal.addEventListener('abort', () => resolve(''), { once: true });
        void getSessionToken().then(resolve, () => resolve(''));
    });
    return fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body,
        signal,
    });
}

/**
 * Unified type-safe JSON-RPC 2.0 network client.
 * Dispatches a POST request to '/api/rpc'.
 * Coalesces in-flight duplicate idempotent reads and auto-retries transient timeouts.
 *
 * @param {string} action - RPC method identifier.
 * @param {unknown} params - Action payload.
 * @param {CallBackendOptions} [options] - Request options.
 * @returns {Promise<unknown>} Response payload.
 */
export async function callBackend<A extends keyof ActionRegistry>(
    action: A,
    params: RpcInputs[A],
    options?: CallBackendOptions
): Promise<ActionRegistry[A]["response"]> {
    const isIdempotent = IDEMPOTENT_READ_ACTIONS.has(action);

    // If idempotent read, deduplicate in-flight concurrent requests
    if (isIdempotent) {
        const cacheKey = `${action}:${JSON.stringify(params ?? {})}`;
        let existingPromise = inFlightRequests.get(cacheKey);

        if (!existingPromise) {
            // The shared fetch must not carry one caller's abort signal: if the
            // first caller cancels (for example a React effect that re-runs),
            // every caller joined to it would be cancelled too and get no data.
            // Each caller's own signal is honoured below, for that caller only.
            const sharedOptions = options ? { ...options, signal: undefined } : options;
            existingPromise = callBackendInternal(action, params, sharedOptions)
                .finally(() => {
                    inFlightRequests.delete(cacheKey);
                });
            inFlightRequests.set(cacheKey, existingPromise);
        }

        // If caller passed a custom abort signal, attach listener to caller's signal
        // without cancelling the shared underlying fetch
        if (options?.signal) {
            if (options.signal.aborted) {
                return Promise.reject(options.signal.reason);
            }
            return new Promise((resolve, reject) => {
                const onAbort = () => reject(options.signal!.reason);
                options.signal!.addEventListener('abort', onAbort, { once: true });
                existingPromise!.then(
                    (res) => {
                        options.signal!.removeEventListener('abort', onAbort);
                        resolve(res);
                    },
                    (err) => {
                        options.signal!.removeEventListener('abort', onAbort);
                        reject(err);
                    }
                );
            });
        }

        return existingPromise;
    }

    return callBackendInternal(action, params, options);
}

/**
 * Session token cache. Resolved once per page load and reused, so every
 * socket reconnect does not re-request it.
 */
let cachedSessionToken: string | null = null;

/** The token lookup in progress, shared so a burst of callers makes one request. */
let sessionTokenRequest: Promise<string> | null = null;

/**
 * Resolves the session token required by the backend's WebSocket endpoints.
 *
 * CORS does not protect WebSocket handshakes, so `/ws/events` and
 * `/ws/rpc` require this token in addition to an
 * origin check.
 *
 * The backend is asked first, because whichever token it actually holds is the
 * only one that will be accepted. The Electron main process is consulted only
 * as a fallback, for a `file://` renderer whose opaque origin cannot read the
 * CORS-protected endpoint. Preferring the main process would break every setup
 * where it did not start the backend itself — notably `SKIP_BACKEND=1` during
 * development, where the backend is launched separately and mints its own
 * token that the main process has never seen.
 *
 * @return The session token, or an empty string if it could not be resolved.
 */
export async function getSessionToken(): Promise<string> {
    if (cachedSessionToken) return cachedSessionToken;
    if (!sessionTokenRequest) {
        sessionTokenRequest = resolveSessionToken().finally(() => {
            sessionTokenRequest = null;
        });
    }
    return sessionTokenRequest;
}

/**
 * Looks the session token up from the backend, then the Electron bridge.
 *
 * @return The session token, or an empty string if it could not be resolved.
 */
async function resolveSessionToken(): Promise<string> {

    try {
        const response = await fetch(getBackendUrl(BACKEND_ROUTES.sessionToken));
        if (response.ok) {
            const body = await response.json();
            const token = String(body.token ?? '');
            if (token) {
                cachedSessionToken = token;
                return cachedSessionToken;
            }
        }
    } catch {
        // Unreachable over HTTP (opaque file:// origin, or backend not up yet);
        // fall through to the Electron bridge.
    }

    try {
        const electronBridge = typeof window !== 'undefined' ? (window as any).astrometrics : null;
        if (electronBridge?.backend?.sessionToken) {
            const bridgeToken = await electronBridge.backend.sessionToken();
            if (bridgeToken) {
                cachedSessionToken = String(bridgeToken);
                return cachedSessionToken;
            }
        }
    } catch {
        // No bridge available; the socket layer will retry on reconnect.
    }

    return '';
}

/**
 * Forgets the cached session token so the next `getSessionToken()` asks the
 * backend again.
 *
 * A backend restart mints a new token, so a page that was already open keeps
 * presenting the old one and is refused on every reconnect. Browsers do not
 * report why a WebSocket handshake failed, so callers use this when a socket
 * closes without ever opening.
 */
export function resetSessionToken(): void {
    cachedSessionToken = null;
    sessionTokenRequest = null;
}

/**
 * Appends the session token to a WebSocket URL.
 *
 * @param wsUrl Fully-formed `ws://` or `wss://` endpoint URL.
 * @return The URL with a `token` query parameter attached.
 */
export async function withSessionToken(wsUrl: string): Promise<string> {
    const token = await getSessionToken();
    if (!token) return wsUrl;
    const separator = wsUrl.includes('?') ? '&' : '?';
    return `${wsUrl}${separator}token=${encodeURIComponent(token)}`;
}

/** One folder the backend serves and the URL prefix it serves it under. */
export interface StaticMount {
    root: string;
    urlPrefix: string;
}

let staticMounts: StaticMount[] | null = null;
let staticMountsRequest: Promise<void> | null = null;

/**
 * Asks the backend once which folders it serves and under which URL prefix.
 *
 * `resolveImageSrc` needs this table to turn a file path into a URL when the
 * app runs in a browser or on a phone. Call it (and wait) before resolving.
 * A failed request is not an error screen: the table stays empty and the next
 * call asks again, so a backend that is still starting does no harm.
 */
export async function loadStaticMounts(): Promise<void> {
    if (staticMounts) return;
    staticMountsRequest ??= callBackend('system:static_mounts', {}, { silent: true })
        .then((mounts) => {
            staticMounts = Array.isArray(mounts) ? mounts : null;
        })
        .catch(() => {
            staticMounts = null;
        })
        .finally(() => {
            staticMountsRequest = null;
        });
    await staticMountsRequest;
}

/**
 * Replaces the served-folder table. Only tests need this.
 *
 * @param mounts The table, or null to forget it.
 */
export function setStaticMountsForTesting(mounts: StaticMount[] | null): void {
    staticMounts = mounts;
}

/**
 * Turns a file path on the backend's computer into a URL a client can load.
 *
 * Inside Electron under `file://` the path is opened directly. Otherwise the
 * backend's own table of served folders (`loadStaticMounts`) decides the URL:
 * the longest folder that starts the path is swapped for its URL prefix. The
 * app never guesses from folder names.
 *
 * @param absolutePath Absolute path of the file on the backend's computer.
 * @return The URL, or an empty string when no served folder holds the file
 *     (or the table has not been loaded yet).
 */
export function resolveImageSrc(absolutePath: string | null | undefined): string {
    if (!absolutePath) return '';

    // Check if running in Electron (window.astrometrics is defined)
    // under the file:// protocol, and path is already an absolute system path
    if (typeof window !== 'undefined' && ((window as any).astrometrics || (window as any).astrometricsIPC) && window.location.protocol === 'file:' && /^[/\\]/.test(absolutePath)) {
        return `file://${absolutePath.replace(/\\/g, '/')}`;
    }

    // If it's already a URL or base64, return it
    if (/^(https?|file|data):/i.test(absolutePath)) {
        return absolutePath;
    }

    const path = absolutePath.replace(/\\/g, '/');
    let best: { root: string; urlPrefix: string } | null = null;
    for (const mount of staticMounts ?? []) {
        const root = mount.root.replace(/\\/g, '/').replace(/\/+$/, '');
        if (path.startsWith(`${root}/`) && (!best || root.length > best.root.length)) {
            best = { root, urlPrefix: mount.urlPrefix };
        }
    }
    if (!best) return '';
    const relativePath = path.slice(best.root.length + 1);
    return encodeURI(decodeURI(`${getBackendBase()}${best.urlPrefix}/${relativePath}`));
}

/**
 * Downloads an image or FITS file the backend serves under `/static`, or a
 * local `file://` path in the desktop app.
 *
 * This file and socketClient.ts are the only places the app may call `fetch`
 * or open a WebSocket, so every other module downloads files through here.
 * @param url The file's address, from `resolveImageSrc`.
 * @param signal Cancels the download when signalled.
 * @param revalidate Asks the server whether the file changed before the browser reuses
 *     its saved copy. Use it for a picture the backend can rewrite at the same path.
 * @return The HTTP response.
 */
export async function fetchImageFile(
    url: string,
    signal?: AbortSignal,
    revalidate: boolean = false
): Promise<Response> {
    return fetch(url, { method: 'GET', signal, cache: revalidate ? 'no-cache' : 'default' });
}
