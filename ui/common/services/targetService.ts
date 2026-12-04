/**
 * @fileoverview Service module for managing targets and astronomical objects.
 * Wraps JSON-RPC backend calls into simple, frontend-usable asynchronous APIs.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend, FrameHeaderAnswer, TargetCameraIndex } from './backendApi';
import { reportError } from '../utils/reportError';
import { emitToast } from '../utils/emitToast';
import {
    TargetObject,
    TargetFilesResponse,
    GroupedFrameStat,
    FitsHeaderEntry,
    ObjectVisibility
} from '../types/backendTypes';

/**
 * Fetches the pre-shaped file list for a target.
 * @param targetId The identifier of the target.
 * @return The target files response.
 */
export async function fetchTargetFiles(targetId: string): Promise<TargetFilesResponse> {
    try {
        const data = await callBackend("target:get_files", { target_id: targetId });
        if (data) {
            return data as TargetFilesResponse;
        }
        return { files: [], stackedImage: null, stackedSpectralTarget: null, totalExposure: 0 };
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return { files: [], stackedImage: null, stackedSpectralTarget: null, totalExposure: 0 };
    }
}

/** The grouped-frame requests running right now, so a second ask for the same data shares the first. */
const frameStatsInFlight = new Map<string, Promise<GroupedFrameStat[]>>();

/**
 * Fetches frame statistics grouped by filter and exposure.
 * @param targetId The identifier of the target.
 * @param camera Optional camera filter.
 * @return List of grouped frame statistics (empty after a failure, which is reported).
 */
export function fetchFrameStatsGrouped(targetId: string, camera?: string): Promise<GroupedFrameStat[]> {
    return requestFrameStatsGrouped(targetId, camera).catch(() => []);
}

/**
 * Asks for frame statistics grouped by filter and exposure, and rejects when the call fails.
 * A cache uses this so it never keeps an empty answer that only came from a failure.
 * Two panels ask for the same summary when a target opens. While one request is
 * running, the second gets its answer instead of sending the same call again.
 * @param targetId The identifier of the target.
 * @param camera Optional camera filter.
 * @return List of grouped frame statistics. A failure is reported once and then rejects.
 */
export function requestFrameStatsGrouped(targetId: string, camera?: string): Promise<GroupedFrameStat[]> {
    const requestKey = `${targetId}\u0000${camera ?? ''}`;
    const running = frameStatsInFlight.get(requestKey);
    if (running) return running;
    const request = loadFrameStatsGrouped(targetId, camera).finally(() => {
        frameStatsInFlight.delete(requestKey);
    });
    frameStatsInFlight.set(requestKey, request);
    return request;
}

/**
 * Sends the grouped-frame request itself. Use `requestFrameStatsGrouped` or `fetchFrameStatsGrouped`.
 * @param targetId The target identifier name.
 * @param camera Optional camera filter.
 * @return List of grouped frame statistics. A failure is reported and then thrown again.
 */
async function loadFrameStatsGrouped(targetId: string, camera?: string): Promise<GroupedFrameStat[]> {
    try {
        const data = await callBackend("target:get_frames_grouped", { target_id: targetId, camera });
        if (data) {
            return data as GroupedFrameStat[];
        }
        return [];
    } catch (err: unknown) {
        const error = err instanceof Error ? err : new Error(String(err));
        reportError(error, 'backend');
        throw error;
    }
}

/**
 * Fetches target summaries or target details by unique identifier.
 * The list is the light "summary" kind (every target, with an empty `frames`
 * list); one named target is always the full record.
 * @param targetId The target identifier name.
 * @return List of target summary objects, or specific TargetObject, or null.
 */
export async function getTargets(targetId?: string): Promise<any> {
    try {
        if (targetId) {
            const data = await callBackend("target:get", { target_id: targetId });
            return data as TargetObject | null;
        } else {
            const data = await callBackend("target:get", { detail: "summary" });
            return Array.isArray(data) ? data : [];
        }
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return targetId ? null : [];
    }
}

// All six top-level mode displays mount at once at app boot and each calls
// fetchTargetList() independently via useTargetListLogic; without coalescing,
// that's N simultaneous, identical "target:get" requests contending
// for the same backend round trip instead of one shared result.
let inFlightTargetListRequest: ReturnType<typeof getTargets> | null = null;

/**
 * Fetches the full list of target summary objects.
 *
 * All six top-level mode displays mount at once at app boot and each calls this
 * independently via useTargetListLogic; concurrent calls are coalesced into a
 * single shared in-flight request so N simultaneous callers issue only one
 * "target:get" backend round trip instead of N identical ones.
 *
 * @return List of target summary objects.
 */
export const fetchTargetList = () => {
    if (!inFlightTargetListRequest) {
        inFlightTargetListRequest = getTargets().finally(() => {
            inFlightTargetListRequest = null;
        });
    }
    return inFlightTargetListRequest;
};

export const fetchTargetObject = (name: string) => getTargets(name);

/**
 * Updates TargetObject properties on the backend.
 * @param targetId The identifier of the target to update.
 * @param objectInfo The property updates to apply.
 * @return The result of the update operation.
 */
export async function updateTarget(
    targetId: string,
    objectInfo: Record<string, unknown>
): Promise<unknown | null> {
    try {
        const data = await callBackend("target:update", { target_id: targetId, updates: objectInfo });
        return data;
    } catch (err: unknown) {
        const message =
            err instanceof Error
                ? err.message
                : `Error updating target ${targetId}: ${String(err)}`;
        reportError(err instanceof Error ? err : new Error(message), 'backend');
        throw err;
    }
}

export const updateTargetById = updateTarget;

/**
 * Creates a new target on the backend.
 * @param targetId The identifier for the new target.
 * @param ra Optional Right Ascension.
 * @param dec Optional Declination.
 * @return The created TargetObject or null.
 */
export async function createTarget(
    targetId: string,
    ra?: string,
    dec?: string
): Promise<TargetObject | null> {
    try {
        const data = await callBackend("target:create", { target_id: targetId, ra, dec });
        return data as TargetObject | null;
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/**
 * Deletes a target or stellar object from the backend.
 * @param objectId The unique identifier of the target or stellar object.
 * @return The result of the deletion.
 */
export async function deleteTarget(objectId: string): Promise<unknown | null> {
    try {
        // Try Delete Target
        try {
            const deletedTarget = await callBackend("target:delete", { target_id: objectId });
            if (deletedTarget) {
                emitToast(`Deleted target ${objectId}`, 'success', 'backend');
                return { deleted: true };
            }
        } catch (err: any) {
            // If it's a method/not found error or 404 behavior, proceed to try stellar object
            if (err.message && !err.message.includes("not found")) {
                throw err;
            }
        }

        // Try Delete Stellar Object from Library
        const deletedStellar = await callBackend("astronomy:delete", { star_id: objectId });
        if (deletedStellar) {
            emitToast(`Deleted stellar object ${objectId}`, 'success', 'backend');
            return { deleted: true };
        } else {
            throw new Error(`Failed to delete ${objectId}: not found or execution failed.`);
        }
    } catch (err: unknown) {
        const message =
            err instanceof Error
                ? err.message
                : `Error deleting ${objectId}: ${String(err)}`;
        reportError(new Error(message), 'backend');
        throw new Error(message, { cause: err });
    }
}

export const deleteObject = deleteTarget;


/**
 * Links processed image files to a target object.
 * @param imageFiles Path or array of paths to image files.
 * @param targetId Unique identifier of the target.
 * @param camera Optional camera identifier.
 * @return The backend operation result.
 */
export async function addTargetData(
    imageFiles: string | string[],
    targetId: string,
    camera?: string
): Promise<Record<string, unknown>> {
    try {
        const filesString = Array.isArray(imageFiles) ? imageFiles[0] : imageFiles;
        const data = await callBackend("target:add_data", { target_id: targetId, image_file: filesString });
        emitToast(`Added processed image(s) to ${targetId}`, 'success', 'backend');
        return (data || {}) as Record<string, unknown>;
    } catch (error: unknown) {
        const message =
            error instanceof Error
                ? error.message
                : `Error adding images to ${targetId}: ${String(error)}`;
        reportError(
            error instanceof Error ? error : new Error(message),
            'backend'
        );
        throw error;
    }
}

/**
 * Sends the JPEG of the picture the user is looking at to the user's phone: the JPEG beside the
 * chosen FITS picture (`<stack>_preview.jpg` or `<stack>_color_preview.jpg`). The backend uses
 * GSConnect to send it straight to a connected phone. The backend reports a
 * missing picture or no connected phone as an error toast.
 *
 * @param targetId Unique identifier of the target.
 * @param picturePath FITS path of the picture on screen, from the Image Viewer's picture list. The target's newest picture when null.
 * @return How it was sent, with the phone's name.
 */
export async function sendTargetToPhone(
    targetId: string,
    picturePath: string | null = null
): Promise<{ method: string; device?: string }> {
    const result = await callBackend("target:send_to_phone", {
        target_id: targetId,
        ...(picturePath ? { picture_path: picturePath } : {}),
    });
    if (result.method === 'gsconnect') {
        emitToast(`Sent the picture of ${targetId} to ${result.device}`, 'success', 'backend');
    }
    return result;
}

export interface FrameStat {
    telescope: string;
    camera: string;
    gain: number | null;
    exposure_s: number;
    filter: string;
    count: number;
}

/**
 * Fetches aggregated frame statistics for a target.
 * @param targetId The identifier of the target.
 * @return List of frame statistics.
 */
export async function getFrameStats(targetId: string): Promise<FrameStat[]> {
    try {
        const data = await callBackend("target:get_frames", { target_id: targetId });
        return (data as unknown as FrameStat[]) || [];
    } catch (err) {
        console.error(`Failed to fetch frames for ${targetId}`, err);
        return [];
    }
}


/**
 * Fetches the library targets above the horizon now, highest first.
 * @return Where each visible target is.
 */
export async function fetchVisibleTargets(): Promise<ObjectVisibility[]> {
    try {
        const data = await callBackend("astronomy:visible", {}, { timeoutMs: 30000 });
        return data || [];
    } catch (err) {
        console.error('Failed to fetch visible targets', err);
        return [];
    }
}



/**
 * Asks the backend for a frame's header and the turn that shows it the same way round as the stack.
 * @param targetId The identifier of the target.
 * @param framePath The system file path to the FITS frame.
 * @param options Set `silent` for an optional lookup: a failure is thrown without a toast or an error report.
 * @return The backend's answer.
 */
async function fetchFrameHeaderAnswer(
    targetId: string,
    framePath: string,
    options?: { silent?: boolean }
): Promise<FrameHeaderAnswer> {
    try {
        const data = await callBackend(
            "target:get_frame_header",
            { target_id: targetId, frame_path: framePath },
            options?.silent ? { silent: true } : undefined
        );
        return data ?? { entries: [], displayTurn: 0 };
    } catch (err: unknown) {
        if (!options?.silent) {
            reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        }
        throw err;
    }
}

/**
 * Fetches the FITS header info for a specific frame of a target.
 * @param targetId The identifier of the target.
 * @param framePath The system file path to the FITS frame.
 * @param options Set `silent` for an optional lookup: a failure (for example a file that is
 *   missing from disk) is thrown to the caller without a toast or an error report.
 * @return List of FITS header entry objects.
 */
export async function fetchTargetFrameHeader(
    targetId: string,
    framePath: string,
    options?: { silent?: boolean }
): Promise<FitsHeaderEntry[]> {
    const answer = await fetchFrameHeaderAnswer(targetId, framePath, options);
    return answer.entries ?? [];
}

/**
 * Fetches the quarter turn that shows a frame the same way round as the target's stack. The backend
 * (the library) decides it from the frame's and the stack's headers; frames from the two sides of a
 * meridian flip are upside down from each other.
 * @param targetId The identifier of the target.
 * @param framePath The system file path to the FITS frame.
 * @return 0, 90, 180 or 270 degrees, clockwise. A failure is thrown without a toast.
 */
export async function fetchFrameDisplayTurn(targetId: string, framePath: string): Promise<number> {
    const answer = await fetchFrameHeaderAnswer(targetId, framePath, { silent: true });
    return answer.displayTurn ?? 0;
}

/**
 * Refreshes/reindexes a specific target.
 * @param targetId The identifier of the target.
 * @param pruneMissing Whether to prune missing files.
 */
export async function refreshTarget(targetId: string, pruneMissing: boolean = false): Promise<void> {
    try {
        await callBackend("target:refresh", { target_id: targetId, prune_missing: pruneMissing });
        emitToast(`Reindexed target ${targetId}`, 'success', 'backend');
    } catch (err: unknown) {
        const txt = `Error reindexing target ${targetId}`;
        reportError(err instanceof Error ? err : new Error(txt), 'backend');
        throw err;
    }
}

/**
 * Fetches which configured camera took each target's light frames, and when.
 * @return The camera index, or an empty one if the request fails.
 */
export async function fetchTargetCameraIndex(): Promise<TargetCameraIndex> {
    try {
        return await callBackend("target:get_camera_index", {});
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return { cameras: [], targets: {} };
    }
}
