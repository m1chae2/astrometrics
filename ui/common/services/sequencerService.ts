/**
 * @fileoverview The buttons of an observing session: start, pause, next target, stop and park.
 * Each call rejects when the backend refuses it, so the screen can show the reason.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';

/**
 * Starts tonight's observations, or goes on with them after a pause.
 */
export async function beginImagingSession(): Promise<void> {
    await callBackend('sequencer:begin', {});
}

/**
 * Pauses the session after the picture now being taken.
 */
export async function pauseImagingSession(): Promise<void> {
    await callBackend('sequencer:pause', {});
}

/**
 * Ends the current target for good and goes on with the next one.
 * @param targetId The target the user saw. The backend refuses when it is no longer the current one.
 */
export async function skipImagingTarget(targetId?: string | null): Promise<void> {
    await callBackend('sequencer:skip', targetId ? { target_id: targetId } : {});
}

/**
 * Ends the session now. What was not taken stays planned.
 * @param park Whether to stop guiding and park the telescope too.
 */
export async function stopImagingSession(park: boolean): Promise<void> {
    await callBackend('sequencer:stop', { park });
}
