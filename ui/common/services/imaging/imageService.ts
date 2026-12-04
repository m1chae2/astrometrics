import { callBackend, fetchImageFile, loadStaticMounts, resolveImageSrc } from '../backendApi';
import { reportError } from '../../utils/reportError';
import { dataUrlToBlob } from '../../utils/dataUrl';
import { isColorPreviewFitsPath } from './colorPicturePath';
import { pickProcessedImagePath } from './measurementPath';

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
 * Looks up a target's color picture: the one made for a black-and-white stack
 * from the colors of another stack of the same target. The target record names
 * it, so no file is asked for that may not exist.
 *
 * @param objectId The target.
 * @param signal Cancels the request.
 * @returns The picture's path, or null when the target has none.
 */
export async function fetchColorPreviewPath(objectId: string, signal?: AbortSignal): Promise<string | null> {
    const target = await callBackend('target:get', { target_id: objectId }, { silent: true, signal });
    // A named target is one record; only a call with no target lists them.
    return (Array.isArray(target) ? null : target?.stacking?.colorPreviewImage) || null;
}

/**
 * Reads a target's color picture from the folders the backend serves.
 *
 * @param path Path of the color picture, as the target record names it.
 * @param signal Cancels the download.
 * @returns The picture (FITS or JPEG), or null when the backend serves no folder that holds it or it is empty.
 */
export async function fetchColorPreviewPicture(path: string, signal?: AbortSignal): Promise<Blob | null> {
    await loadStaticMounts();
    const src = resolveImageSrc(path);
    if (!src) return null;
    const response = await fetchImageFile(src, signal, true);
    if (!response.ok || response.status === 204) {
        throw new Error(`Failed to read the color picture ${path}: ${response.status} ${response.statusText}`);
    }
    if (isColorPreviewFitsPath(path)) {
        // Retyped because a static server may label FITS as an image type, which the viewer would draw as a picture.
        const bytes = await response.arrayBuffer();
        return bytes.byteLength > 0 ? new Blob([bytes], { type: FITS_BLOB_TYPE }) : null;
    }
    const blob = await response.blob();
    return blob.size > 0 ? new Blob([blob], { type: 'image/jpeg' }) : null;
}

/**
 * Fetches the processed image blob for a target object using its registered target details.
 * Retrieves target metadata through the JSON-RPC backend call, resolves the static path,
 * and fetches the image blob directly. For a stretched FITS picture it can also
 * hand over its small JPEG preview through `onPreview`, usually well before the
 * FITS file arrives.
 */
export async function fetchProcessedImage(
    objectId: string,
    signal?: AbortSignal,
    onPreview?: (preview: Blob) => void
): Promise<Blob | null> {
    try {
        const target = await callBackend("target:get", { target_id: objectId });
        if (!target || Array.isArray(target)) {
            return null;
        }

        const imagePath = pickProcessedImagePath(target);

        if (!imagePath) {
            return null;
        }

        const ext = imagePath.split('.').pop()?.toLowerCase();
        await loadStaticMounts();
        if (isProcessedFitsPath(imagePath)) {
            const src = resolveImageSrc(imagePath);
            if (!src) {
                return null;
            }
            // Start the small preview alongside the big file, so it can be drawn first.
            if (onPreview) {
                void fetchPreviewPicture(imagePath, signal).then((preview) => {
                    if (preview && !signal?.aborted) onPreview(preview);
                });
            }
            const response = await fetchImageFile(src, signal, true);
            if (response.status === 404 || response.status === 204) {
                return null;
            }
            if (!response.ok) {
                throw new Error(
                    `Failed to fetch processed FITS from static path ${src}: ${response.status} ${response.statusText}`
                );
            }
            // Retyped because a static server may label FITS as an image type,
            // which the viewer would try to decode as a picture.
            return new Blob([await response.arrayBuffer()], { type: FITS_BLOB_TYPE });
        }
        if (ext === 'fits' || ext === 'fit') {
            const result = await callBackend("images:convert_fits", { path: imagePath, stretch: true });
            // Some backend paths return the snake_case name; the generated
            // `RenderedImage` type only knows `imageData`.
            const dataUrl = result?.imageData || (result as { image_data?: string } | null)?.image_data;
            if (dataUrl) {
                // Decoded directly: the Content Security Policy blocks fetch() on data: URLs.
                return dataUrlToBlob(dataUrl);
            }
            return null;
        }

        const src = resolveImageSrc(imagePath);
        if (!src) {
            return null;
        }
        const response = await fetchImageFile(src, signal, true);
        if (response.status === 404 || response.status === 204) {
            return null;
        }
        if (!response.ok) {
            throw new Error(
                `Failed to fetch processed image from static path ${src}: ${response.status} ${response.statusText}`
            );
        }
        return response.blob();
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
 * Deletes multiple files from disk and updates target association.
 */
export async function deleteFiles(paths: string[], targetId?: string): Promise<{ deleted: string[], failed: { path: string, reason: string }[] } | null> {
    try {
        const result = await callBackend("images:delete", { paths, target_id: targetId });
        return result;
    } catch (err) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return null;
    }
}

/**
 * Fetches the last captured image metadata and data.
 */
export async function fetchLastImage(stretch: boolean = true): Promise<{ id: string; min: number; max: number; image_data: string; path: string } | null> {
    try {
        const result = await callBackend("images:last", { stretch }, { timeoutMs: 30000 });
        return result;
    } catch (err) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return null;
    }
}
