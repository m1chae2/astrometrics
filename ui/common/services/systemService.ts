/**
 * @fileoverview Service for fetching system configuration, and status pulse.
 * Communicates via JSON-RPC.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend, CallBackendOptions } from './backendApi';
import { reportError } from '../utils/reportError';

export interface TelescopePulse {
    ra: string;
    dec: string;
    altitude: string;
    azimuth: string;
    trackingStatus: string;
    connectionStatus: string;
    temperature: string;
    humidity: string;
    filter: string;
    focuserPosition: number;
    cameraTemperature?: string;
    cameraStatus?: string;
    targetName?: string;
    alignmentAttempts?: any[];
    alignmentActive?: boolean;
    guidingHistory?: Record<string, any>[];
}

export interface SystemPulse {
    telescope: TelescopePulse;
    processing: Array<{ target_id: string; job_id: string; status: string }>;
}

/**
 * Fetches the entire application configuration from the backend.
 * @param options Optional CallBackendOptions such as timeoutMs or abort signal.
 * @return Configuration dictionary mapped by sections.
 */
export async function getSystemConfig(options?: CallBackendOptions): Promise<Record<string, Record<string, unknown>>> {
    try {
        const data = await callBackend("system:get_config", {}, options);
        return data || {};
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return {};
    }
}

/**
 * Persists the updated application configuration dictionary.
 * @param config Updated configuration dictionary.
 * @return Success state.
 */
export async function saveSystemConfig(config: Record<string, Record<string, unknown>>): Promise<boolean> {
    try {
        return await callBackend("system:save_config", { config });
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return false;
    }
}

/**
 * Saves and persists target/stellar library updates to disk.
 * @return Success payload details.
 */
export async function saveAstrometrics(): Promise<Record<string, unknown>> {
    try {
        await callBackend("system:save", {});
        return { status: 'success' };
    } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : String(err);
        reportError(new Error(`Failed to persist library: ${msg}`), 'backend');
        throw new Error(`Failed to persist library: ${msg}`, { cause: err });
    }
}

/**
 * Fetches configured and discovered camera hardware devices.
 * @return List of camera names.
 */
export async function fetchAvailableCameras(): Promise<string[]> {
    try {
        const data = await callBackend("system:cameras", {});
        return Array.isArray(data) ? data : [];
    } catch (err: unknown) {
        console.error('Failed to fetch available cameras', err);
        return [];
    }
}

/**
 * Fetches the filters this observatory's filter wheel is loaded with.
 * @return List of filter names.
 */
export async function fetchAvailableFilters(): Promise<string[]> {
    try {
        const data = await callBackend("system:filters", {});
        return Array.isArray(data) ? data : [];
    } catch (err: unknown) {
        console.error('Failed to fetch available filters', err);
        return [];
    }
}

/**
 * Fetches a lightweight status pulse of telescope and active background tasks.
 * @return Mapped SystemPulse.
 */
export async function getSystemPulse(): Promise<SystemPulse | null> {
    try {
        const data = await callBackend("system:pulse", {});
        return data as SystemPulse | null;
    } catch (err: unknown) {
        console.error('Failed to fetch system status pulse', err);
        return null;
    }
}
