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
    RpcAnswers,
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








// Result of a bulk delegation-state change (observatory:enter_monitoring_mode /
// observatory:enter_controller_mode). Not a pydantic model, so not part of the
// auto-generated backendTypes.ts -- kept in sync by hand with
// wayfindinglib/observatory/control/capability_promotion.py's SafetyModeResult
// and backend/services/observatory/equipment_service.py's _outcome_as_dict.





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
import type { SafetyModeResult, StaticMount } from '../types/backendTypes';
export type { FrameHeaderAnswer, CancelProcessingResult, CancelAnalysisResult, DeepCatalogStatus, EquipmentCameraProfile, EquipmentConfigurationResult, ObservatoryConfigurationChoice, ObservatoryConfigurationChoices, SafetyModeResult, TargetCameraSummary, TargetCameraFrames, TargetCameraIndex, HandoffState, StaticMount } from '../types/backendTypes';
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
    'processing:stacking_gain',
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

/** One read under way, shared by every caller that asked for the same thing. */
interface SharedRead {
    promise: Promise<any>;
    /** Ends the request, once no caller waits for it. */
    abort: AbortController;
    /** How many callers still wait. */
    waiting: number;
}

/** In-flight request map for coalescing identical concurrent idempotent read queries. */
const inFlightRequests = new Map<string, SharedRead>();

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
async function executeRpcAttempt<A extends RpcMethod>(
    action: A,
    params: RpcInputs[A],
    timeoutMs: number,
    signal?: AbortSignal
): Promise<RpcAnswers[A]> {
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
            // A call given up on before it was sent is not sent.
            if (controller.signal.aborted) throw controller.signal.reason;
            // Over the socket, a timeout or cancel stops waiting and tells the backend.
            const sent = rpcSocket.call(action, params);
            const data = await new Promise<RpcAnswers[A]>((resolve, reject) => {
                const onAbort = () => {
                    sent.cancel();
                    reject(controller.signal.reason);
                };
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
                request_id: data?.request_id,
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
async function callBackendInternal<A extends RpcMethod>(
    action: A,
    params: RpcInputs[A],
    options?: CallBackendOptions
): Promise<RpcAnswers[A]> {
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
export async function callBackend<A extends RpcMethod>(
    action: A,
    params: RpcInputs[A],
    options?: CallBackendOptions
): Promise<RpcAnswers[A]> {
    const isIdempotent = IDEMPOTENT_READ_ACTIONS.has(action);

    // If idempotent read, deduplicate in-flight concurrent requests
    if (isIdempotent) {
        if (options?.signal?.aborted) {
            return Promise.reject(options.signal.reason);
        }
        const cacheKey = `${action}:${JSON.stringify(params ?? {})}`;
        let shared = inFlightRequests.get(cacheKey);

        if (!shared) {
            // The shared request must not carry one caller's abort signal: if the
            // first caller cancels (for example a React effect that re-runs),
            // every caller joined to it would be cancelled too and get no data.
            // It has its own, used only when every caller has given up.
            const abort = new AbortController();
            const started: SharedRead = { promise: Promise.resolve(), abort, waiting: 0 };
            started.promise = callBackendInternal(action, params, { ...options, signal: abort.signal })
                .finally(() => {
                    if (inFlightRequests.get(cacheKey) === started) inFlightRequests.delete(cacheKey);
                });
            inFlightRequests.set(cacheKey, started);
            shared = started;
        }
        const read = shared;
        read.waiting += 1;

        // A caller with no signal never gives up, so its read is never ended.
        if (options?.signal) {
            return new Promise((resolve, reject) => {
                const onAbort = () => {
                    reject(options.signal!.reason);
                    read.waiting -= 1;
                    // Looked at one step later, so a caller that asks again at once keeps the request.
                    queueMicrotask(() => {
                        if (read.waiting > 0) return;
                        if (inFlightRequests.get(cacheKey) === read) inFlightRequests.delete(cacheKey);
                        read.abort.abort();
                    });
                };
                options.signal!.addEventListener('abort', onAbort, { once: true });
                read.promise.then(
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

        return read.promise;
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
            best = { root, urlPrefix: mount.url_prefix };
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
