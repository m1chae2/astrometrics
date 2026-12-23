/**
 * @fileoverview Service module for the preview of a mosaic.
 * Interfaces with backend JSON-RPC methods to preview the panel centers.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';

export interface GridConfig {
    rows: number;
    cols: number;
    overlap: number;
}

/**
 * Previews the calculated coordinate panels for a mosaic grid.
 * @param centerRa Center Right Ascension.
 * @param centerDec Center Declination.
 * @param grid The grid dimensions and overlap configurations.
 * @return Mapped panel coordinate list.
 */
export async function previewMosaic(
    centerRa: number,
    centerDec: number,
    grid: GridConfig
): Promise<any[]> {
    try {
        const data = await callBackend("mosaic:preview", { center_ra: centerRa, center_dec: centerDec, grid });
        return data || [];
    } catch (err: unknown) {
        console.error('Failed to preview mosaic', err);
        throw err;
    }
}
