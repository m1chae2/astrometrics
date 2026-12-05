/**
 * @file measurementPath.ts
 * @description Finds the FITS file path of one of a target's light frames, so a viewer can measure that file.
 */
import { callBackend } from '../backendApi';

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
