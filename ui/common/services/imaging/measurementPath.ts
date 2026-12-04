/**
 * @file measurementPath.ts
 * @description Finds the FITS file path behind the picture a viewer shows, so the star profile
 * panel can ask the backend to measure that same file.
 */
import { callBackend } from '../backendApi';

/** The parts of a target record that name its picture files. */
interface TargetPictureFiles {
    stacking?: {
        processedImage?: string | null;
        stackedImage?: string | null;
        colorPreviewImage?: string | null;
    } | null;
    spectralStacking?: { stackedImage?: string | null } | null;
}

/** Swaps a path's extension (`.fits`, `.fit`, `.jpg`, `.jpeg`) for the given ending. */
function withEnding(path: string, ending: string): string {
    return path.replace(/\.(fits?|jpe?g)$/i, '') + ending;
}

/**
 * Names the FITS file a target's Image Viewer shows: the stack's stretched picture
 * (`<stack>_processed.fits`). The record's processed image may name a JPEG, so the name is worked out
 * from the stack when it does not name that FITS file. The file may not exist.
 *
 * @param target The target record.
 * @returns The file's path, or null when the target has no stack.
 */
export function pickProcessedImagePath(target: TargetPictureFiles): string | null {
    const recorded = target.stacking?.processedImage;
    if (recorded && /_processed\.fits?$/i.test(recorded)) return recorded;
    const stack = target.stacking?.stackedImage || target.spectralStacking?.stackedImage;
    return stack ? withEnding(stack, '_processed.fits') : null;
}

/**
 * Names the FITS file of a target's color picture (`<stack>_color_preview.fits`). The record may name
 * the color JPEG, so the FITS name is worked out from it. The file may not exist.
 *
 * @param target The target record.
 * @returns The file's path, or null when the target has no color picture.
 */
export function pickColorPicturePath(target: TargetPictureFiles): string | null {
    const recorded = target.stacking?.colorPreviewImage;
    return recorded ? withEnding(recorded, '.fits') : null;
}

/**
 * Looks up the path of the picture the Image Viewer shows for a target.
 *
 * @param targetId The target.
 * @returns The path, or null when the target has no picture.
 */
export async function resolveProcessedImagePath(targetId: string): Promise<string | null> {
    const target = await callBackend('target:get', { target_id: targetId }, { silent: true });
    // A named target is one record; only a call with no target lists them.
    return target && !Array.isArray(target) ? pickProcessedImagePath(target) : null;
}

/**
 * Looks up the path of one of a target's light frames.
 *
 * @param targetId The target.
 * @param gain Gain or ISO of the frame.
 * @param exposureS Exposure length of the frame, in seconds.
 * @param index Which matching frame, by order.
 * @returns The path of the frame's FITS file.
 */
export async function resolveTargetFramePath(targetId: string, gain: number | null, exposureS: number, index = 0): Promise<string> {
    return callBackend('images:get_target_frame', { target_id: targetId, gain, exposure_s: exposureS, index }, { silent: true });
}
