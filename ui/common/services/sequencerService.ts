/**
 * @fileoverview Starts, pauses and stops the app's own run of tonight's package.
 * Ekos runs the observing sessions for now. These calls are kept so that the app can run a night
 * without Ekos.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';

/**
 * Starts taking tonight's observations.
 */
export async function beginImagingSession(): Promise<void> {
    try {
        await callBackend("sequencer:begin", {});
    } catch (err: unknown) {
        console.error('Failed to begin imaging session', err);
        throw err;
    }
}

/**
 * Pauses the running imaging session after the observation now being taken.
 * Rejects when the backend refuses, so the caller can show the reason.
 */
export async function pauseImagingSession(): Promise<void> {
    try {
        await callBackend("sequencer:pause", {});
    } catch (err: unknown) {
        console.error('Failed to pause imaging session', err);
        throw err;
    }
}

/**
 * Stops the running imaging session. What was not taken stays planned.
 * Rejects when the backend refuses, so the caller can show the reason.
 */
export async function stopImagingSession(): Promise<void> {
    try {
        await callBackend("sequencer:abort", {});
    } catch (err: unknown) {
        console.error('Failed to stop imaging session', err);
        throw err;
    }
}
