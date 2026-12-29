/**
 * @fileoverview Service for managing library ingestion and re-indexing background tasks.
 * Calls backend JSON-RPC methods and maps jobs.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';

/**
 * Starts a full library re-indexing background job.
 * @return The job ID.
 */
export async function startReindex(): Promise<string> {
    const data = await callBackend("ingestion:reindex", {});
    if (data) {
        return data;
    }
    throw new Error('Failed to start re-indexing');
}
