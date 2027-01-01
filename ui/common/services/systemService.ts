/**
 * @fileoverview Service for fetching system configuration.
 * Communicates via JSON-RPC.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend, CallBackendOptions } from './backendApi';
import { reportError } from '../utils/reportError';
export type { TelescopeStatus } from '../types/backendTypes';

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
