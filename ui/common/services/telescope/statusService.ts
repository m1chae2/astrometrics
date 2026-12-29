/**
 * @fileoverview Service for querying telescope connection and telemetry status.
 * Communicates via JSON-RPC.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from '../backendApi';
import { reportError } from '../../utils/reportError';
import { TelescopeStatus } from '../../types/backendTypes';

const defaultStatus: TelescopeStatus = {
    ra: 'Unknown',
    dec: 'Unknown',
    altitude: 'Unknown',
    azimuth: 'Unknown',
    temperature: 'Unknown',
    humidity: 'Unknown',
    connection_status: 'Disconnected',
    tracking_status: 'Not Tracking',
    focuser_position: 0,
    filter: '',
    guiding_history: [],
};

/**
 * Fetches the current telescope telemetry and connection status.
 * @return Mapped TelescopeStatus payload.
 */
export async function fetchTelescopeStatus(): Promise<TelescopeStatus> {
    try {
        const data = await callBackend("telescope:status", {});
        if (data) {
            return data;
        }
        return defaultStatus;
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        return defaultStatus;
    }
}
