import { callBackend, fetchImageFile, loadStaticMounts, resolveImageSrc } from '../backendApi';
import { reportError } from '../../utils/reportError';
import type { TargetPicture } from '../../types/backendTypes';
import { chooseDefaultPicture } from '../../utils/pictureChoice';

/**
 * @fileoverview Service for managing, retrieving, and converting FITS files and target images.
 * Aligns with the Google TypeScript Style Guide.
 */

/** MIME type given to a stretched FITS picture so the viewer parses it as FITS. */
export const FITS_BLOB_TYPE = 'application/fits';

/**
 * Tells whether a path names the stretched FITS picture the stacking pipeline
 * saves next to a stack (`<stack>_processed.fits`). That file is already
 * stretched, so it is shown as it is and never stretched again.
 */
export function isProcessedFitsPath(path: string): boolean {
    return /_processed\.fits?$/i.test(path);
}

/**
 * Names the small JPEG preview that the stacking pipeline saves next to a
 * stretched FITS picture (`<stack>_processed.fits` and `<stack>_preview.jpg`).
 *
 * @param processedFitsPath Path of the stretched FITS picture.
 * @returns The preview's path, or null when the path does not follow that naming.
 */
export function previewPathForProcessedFits(processedFitsPath: string): string | null {
    if (!isProcessedFitsPath(processedFitsPath)) return null;
    return processedFitsPath.replace(/_processed\.fits?$/i, '_preview.jpg');
}

/**
 * Fetches a stretched FITS picture's small JPEG preview, if the file exists.
 *
 * @param processedFitsPath Path of the stretched FITS picture.
 * @param signal Aborts the request.
 * @returns The preview picture, or null when there is none or it cannot be read.
 */
async function fetchPreviewPicture(processedFitsPath: string, signal?: AbortSignal): Promise<Blob | null> {
    const previewPath = previewPathForProcessedFits(processedFitsPath);
    await loadStaticMounts();
    const src = previewPath ? resolveImageSrc(previewPath) : null;
    if (!src) return null;
    try {
        const response = await fetchImageFile(src, signal);
        if (!response.ok || response.status === 204) return null;
        const blob = await response.blob();
        return blob.size > 0 ? new Blob([blob], { type: 'image/jpeg' }) : null;
    } catch {
        // The preview is optional; a missing or unreadable one is not an error.
        return null;
    }
}

/**
 * Lists every stretched FITS picture of a target, newest first: each stack's black and white
 * (or a color camera's own color) picture and any color picture made from another setup.
 *
 * @param targetId The target.
 * @param signal Cancels the request.
 * @returns The pictures that exist on disk; empty when the target has none.
 */
export async function fetchTargetPictures(targetId: string, signal?: AbortSignal): Promise<TargetPicture[]> {
    return callBackend('images:list_pictures', { target_id: targetId }, { silent: true, signal });
}

/**
 * Finds the path of the picture the Image Viewer opens on: the newest of the default configuration, else the newest of all.
 *
 * @param targetId The target.
 * @param signal Cancels the request.
 * @returns That picture's FITS path, or null when the target has no picture.
 */
export async function fetchNewestPicturePath(targetId: string, signal?: AbortSignal): Promise<string | null> {
    const pictures = await fetchTargetPictures(targetId, signal);
    return chooseDefaultPicture(pictures)?.path ?? null;
}

/**
 * Fetches one stretched FITS picture (`<stack>_processed.fits` or `<stack>_color_preview.fits`). For a
 * processed picture it hands over the small JPEG preview through `onPreview`, usually well before the
 * FITS file arrives. The preview is only a placeholder while the FITS loads. The viewer never shows
 * another kind of file.
 *
 * @param picturePath Path of the FITS picture, from `fetchTargetPictures`.
 * @param signal Cancels the requests.
 * @param onPreview Called with the small preview picture when it arrives.
 * @returns The FITS file typed as FITS, or null when the file is missing or empty.
 */
export async function fetchPicture(
    picturePath: string,
    signal?: AbortSignal,
    onPreview?: (preview: Blob) => void
): Promise<Blob | null> {
    try {
        await loadStaticMounts();
        const src = resolveImageSrc(picturePath);
        if (!src) {
            return null;
        }
        // Start the small preview alongside the big file, so it can be drawn first.
        if (onPreview) {
            void fetchPreviewPicture(picturePath, signal).then((preview) => {
                if (preview && !signal?.aborted) onPreview(preview);
            });
        }
        const response = await fetchImageFile(src, signal, true);
        if (response.status === 404 || response.status === 204) {
            return null;
        }
        if (!response.ok) {
            throw new Error(
                `Failed to fetch the FITS picture from static path ${src}: ${response.status} ${response.statusText}`
            );
        }
        // Retyped because a static server may label FITS as an image type,
        // which the viewer would try to decode as a picture.
        const bytes = await response.arrayBuffer();
        return bytes.byteLength > 0 ? new Blob([bytes], { type: FITS_BLOB_TYPE }) : null;
    } catch (err: unknown) {
        if (err instanceof Error && err.name === 'AbortError') throw err;
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/**
 * Reads a FITS file from the folders the backend serves, as a blob the viewer decodes as FITS.
 *
 * @param path Path of the FITS file on the backend's computer.
 * @param signal Cancels the download when signalled.
 * @returns The file's bytes, typed as FITS (a static server may label them as a picture, which the viewer would try to draw).
 */
export async function fetchFitsFileByPath(path: string, signal?: AbortSignal): Promise<Blob> {
    await loadStaticMounts();
    const src = resolveImageSrc(path);
    if (!src) {
        throw new Error(`The backend serves no folder that holds ${path}`);
    }
    const response = await fetchImageFile(src, signal, true);
    if (!response.ok) {
        throw new Error(`Failed to read ${path}: ${response.status} ${response.statusText}`);
    }
    return new Blob([await response.arrayBuffer()], { type: FITS_BLOB_TYPE });
}

/**
 * Reads one of a target's FITS frames, chosen by gain, exposure and order, as FITS data.
 *
 * @param objectId The target.
 * @param gain Gain or ISO of the frame.
 * @param exposureS Exposure length of the frame, in seconds.
 * @param index Which matching frame, by order.
 * @param signal Cancels the download when signalled.
 * @returns The file's bytes, typed as FITS.
 */
export async function fetchTargetFrameAsFits(
    objectId: string,
    gain: number | null,
    exposureS: number,
    index = 0,
    signal?: AbortSignal
): Promise<Blob> {
    const path = await callBackend("images:get_target_frame", {
        target_id: objectId,
        gain,
        exposure_s: exposureS,
        index
    });
    return fetchFitsFileByPath(path, signal);
}

/**
 * Fetches a raw target FITS frame path via RPC and retrieves it as a binary blob.
 */
export async function fetchTargetFrame(
    objectId: string,
    gain: number | null,
    exposureS: number,
    index = 0,
    signal?: AbortSignal
): Promise<Blob> {
    const path = await callBackend("images:get_target_frame", {
        target_id: objectId,
        gain,
        exposure_s: exposureS,
        index
    });
    await loadStaticMounts();
    const src = resolveImageSrc(path);
    if (!src) {
        throw new Error(`The backend serves no folder that holds the target frame ${path}`);
    }
    const response = await fetchImageFile(src, signal);
    if (!response.ok) {
        throw new Error(`Failed to fetch target frame blob from path ${src}: ${response.status} ${response.statusText}`);
    }
    return response.blob();
}

/**
 * Fetches proper visual representation and statistics for a specific light frame.
 */
export async function fetchLightFrame(
    objectId: string,
    gain: number | null,
    exposureS: number,
    index = 0,
    maxdim = 2000,
    center?: number,
    width?: number,
    cmap = 'gray',
    stretch = true
): Promise<{ id: string; min: number; max: number; imageData: string } | null> {
    try {
        const result = await callBackend("images:get_light_frame_data", {
            target_id: objectId,
            gain,
            exposure_s: exposureS,
            index,
            stretch
        });
        if (result) {
            return {
                id: result.id ?? '',
                min: result.min ?? 0,
                max: result.max ?? 0,
                imageData: result.imageData,
            };
        }
        return null;
    } catch (error) {
        reportError(error instanceof Error ? error : new Error(String(error)), 'backend');
        return null;
    }
}

/**
 * Fetches proper visual representation of an arbitrary FITS file by its system path.
 */
export async function fetchImageByPath(path: string, stretch: boolean = true): Promise<import('../../types/backendTypes').RenderedImage | null> {
    try {
        const result = await callBackend("images:convert_fits", { path, stretch });
        if (result) {
            return {
                id: result.id ?? '',
                min: result.min ?? 0,
                max: result.max ?? 0,
                imageData: result.imageData ?? (result as any).image_data,
            };
        }
        return null;
    } catch (err) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return null;
    }
}

/**
 * Lists the frame files a delete would remove, or deletes them with the token of that list.
 * @param paths The frames, by their paths.
 * @param targetId The target they belong to.
 * @param token The token of the list the person agreed to.
 * @returns The list or the outcome, or null when the backend refused (the error is shown).
 */
export async function deleteFiles(
    paths: string[], targetId: string, token?: string,
): Promise<import('../../types/backendTypes').DeleteAnswer | null> {
    try {
        return await callBackend("images:delete", { paths, target_id: targetId, token });
    } catch (err) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return null;
    }
}

/**
 * Fetches the last captured image metadata and data.
 */
export async function fetchLastImage(stretch: boolean = true): Promise<{
    id: string; min: number; max: number; image_data: string; path: string; headers?: { key: string; value: string }[];
} | null> {
    try {
        const result = await callBackend("images:last", { stretch }, { timeoutMs: 30000 });
        return result;
    } catch (err) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return null;
    }
}
