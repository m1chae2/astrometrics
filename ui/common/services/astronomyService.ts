/**
 * @fileoverview Service module for managing astronomical stellar objects and catalog data.
 * Calls backend JSON-RPC methods and integrates with frontend spectrum types.
 * Aligns with the Google TypeScript Style Guide.
 */

import { callBackend } from './backendApi';
import { reportError } from '../utils/reportError';
import { OverlayStar, Spectrum, TargetStarCount } from '../types/backendTypes';

export interface AstronomyListOptions {
    targetId?: string;
    search?: string;
    filterType?: string;
    limit?: number;
    offset?: number;
}

/** Builds the `target_id`/`search`/`filter_type` scoping params shared by the list and count RPCs. */
function buildAstronomyScopeParams(optionsOrTargetId?: string | AstronomyListOptions): Record<string, unknown> {
    const params: Record<string, unknown> = {};
    if (typeof optionsOrTargetId === 'string') {
        if (optionsOrTargetId.trim() !== '') {
            params.target_id = optionsOrTargetId.trim();
        }
    } else if (optionsOrTargetId && typeof optionsOrTargetId === 'object') {
        if (optionsOrTargetId.targetId && optionsOrTargetId.targetId.trim() !== '') {
            params.target_id = optionsOrTargetId.targetId.trim();
        }
        if (optionsOrTargetId.search && optionsOrTargetId.search.trim() !== '') {
            params.search = optionsOrTargetId.search.trim();
        }
        if (optionsOrTargetId.filterType && optionsOrTargetId.filterType.trim() !== '') {
            params.filter_type = optionsOrTargetId.filterType.trim();
        }
    }
    return params;
}

async function getAstronomyList(optionsOrTargetId?: string | AstronomyListOptions): Promise<Spectrum[]> {
    try {
        const params = buildAstronomyScopeParams(optionsOrTargetId);
        if (typeof optionsOrTargetId === 'string' || !optionsOrTargetId || typeof optionsOrTargetId !== 'object') {
            params.limit = 100;
            params.offset = 0;
        } else {
            params.limit = optionsOrTargetId.limit !== undefined ? optionsOrTargetId.limit : 100;
            if (optionsOrTargetId.offset !== undefined) {
                params.offset = optionsOrTargetId.offset;
            }
        }
        const data = await callBackend("astronomy:list", params);
        return Array.isArray(data) ? (data as Spectrum[]) : [];
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/**
 * Fetches how many stars match a scope (target, search, and/or filter), unpaginated.
 * Used to compute how many pages a paginated star listing has.
 * @param optionsOrTargetId Optional target identifier or options object.
 * @return The total matching count. Throws on failure, so callers never cache a failure as 0.
 */
export async function fetchAstronomyCount(optionsOrTargetId?: string | AstronomyListOptions): Promise<number> {
    try {
        const params = buildAstronomyScopeParams(optionsOrTargetId);
        const data = await callBackend("astronomy:count", params);
        return typeof data === 'number' ? data : 0;
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/**
 * Fetches the list of available astronomy objects, optionally filtered by target ID, search, and category.
 * @param optionsOrTargetId Optional target identifier or options object.
 * @return List of Spectrum objects or strings. Throws on failure, so callers never cache a failure as an empty list.
 */
export const fetchAstronomyList = (optionsOrTargetId?: string | AstronomyListOptions): Promise<Spectrum[]> => {
    return getAstronomyList(optionsOrTargetId);
};

/**
 * Whether a target has any star with spectra and/or photometry data, and how many stars it has.
 * The library's `TargetStarCount` model, generated into `backendTypes.ts`.
 */
export type TargetDataAvailability = TargetStarCount;

/**
 * Fetches, per target, whether any of its stars have spectra or photometry data.
 * @return A map from target ID to its data availability. Throws on failure.
 */
export async function fetchTargetDataAvailability(): Promise<Record<string, TargetDataAvailability>> {
    try {
        const data = await callBackend('astronomy:target_data_availability', {});
        return (data as Record<string, TargetDataAvailability>) ?? {};
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/** A catalog spectral class present in the library, with how many stars have it. */
export interface SpectralClassSummary {
    spectralClass: string;
    label: string;
    count: number;
}

/**
 * Fetches the catalog spectral classes present in the library, with counts.
 * @return The spectral classes, sorted alphabetically. Throws on failure.
 */
export async function fetchSpectralClassSummary(): Promise<SpectralClassSummary[]> {
    try {
        const data = await callBackend('astronomy:spectral_class_summary', {});
        return Array.isArray(data) ? (data as SpectralClassSummary[]) : [];
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/** One star in a catalog spectral class listing, ranked by self-determined match quality. */
export interface SpectralClassStar {
    id: string;
    name: string;
    ra: number | null;
    dec: number | null;
    magnitude: number | null;
    /** The library's verdict that `magnitude` is a real catalog magnitude. */
    hasCatalogMagnitude?: boolean;
    spectralType: string;
    hasSpectra: boolean;
    hasPhotometry: boolean;
    /** How likely it is, from 0 to 1, that the star's measured spectral class is right; null when not classified. */
    classProbability: number | null;
}

/**
 * Fetches the stars in one catalog spectral class, most probable measured class first.
 * @param spectralClass The spectral class letter (or a full catalog string such as "G2V").
 * @return The matching stars, most probable class first. Throws on failure.
 */
export async function fetchStarsBySpectralClass(spectralClass: string): Promise<SpectralClassStar[]> {
    try {
        const data = await callBackend('astronomy:stars_by_spectral_class', { spectral_class: spectralClass });
        return Array.isArray(data) ? (data as SpectralClassStar[]) : [];
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/**
 * Fetches detailed astronomy data for a named object (with fuzzy matching).
 * @param name The name or ID of the object.
 * @param signal Optional AbortSignal (ignored in RPC mode).
 * @return The parsed astronomy data or null.
 */
export async function fetchAstronomyData(
    name: string,
    signal?: AbortSignal
): Promise<any> {
    try {
        const data = await callBackend("astronomy:get", { star_id: name.trim() }, { signal });
        return data || null;
    } catch (err: unknown) {
        if ((err as any)?.name === 'AbortError') {
            return null;
        }
        const errorMessage = err instanceof Error ? err.message : String(err);
        reportError(err instanceof Error ? err : new Error(errorMessage), 'backend');
        throw err;
    }
}

/**
 * Runs the period and transit search on a star's light curve and saves the result.
 * @param starId The id of the star to analyze.
 * @return The star with any new analysis attached, or null if it does not exist.
 */
export async function analyzeStarPeriodicity(starId: string): Promise<Spectrum | null> {
    try {
        const data = await callBackend("astronomy:analyze_periodicity", { star_id: starId.trim() });
        return (data as Spectrum | null) || null;
    } catch (err: unknown) {
        reportError(err instanceof Error ? err : new Error(String(err)), 'backend');
        throw err;
    }
}

/** How a star of a stack's own star names was found. */
export type StarMatchKind = 'matched' | 'unmatched' | 'catalog_only';

/**
 * One catalog star placed on a target's image, for the astrometry overlay.
 * The library's `OverlayStar` model, generated into `backendTypes.ts`. A star of a stack's own
 * star names (see {@link fetchStackIdentification}) also says how it was found and where it is on the sky.
 */
export type AstrometryOverlayStar = OverlayStar & {
    /** `matched`: a detection with a catalog star; `unmatched`: a detection with none; `catalog_only`: a missed catalog star. */
    matchKind?: StarMatchKind;
    /** Right ascension, in degrees. */
    raDeg?: number;
    /** Declination, in degrees. */
    decDeg?: number;
    /** Gaia G magnitude, when a Gaia star is matched. */
    gMag?: number | null;
    /** The Gaia DR3 source id (digits only), when a Gaia star is matched. */
    gaiaSourceId?: string | null;
    /** Where the name came from: `simbad`, `gaia` or `none`. */
    nameSource?: string;
    /**
     * The id of the star's library record. A stack's star carries the id the library gave it when it
     * named the stack; a raw frame's star comes from the library, so it is the star's own id.
     */
    libraryId?: string | null;
    /** True when the star has photometry (a light curve), so the overlay marks it. Stack stars only. */
    hasPhotometry?: boolean;
    /** True when the star has a spectrum, so the overlay marks it (over photometry). Stack stars only. */
    hasSpectroscopy?: boolean;
};

/**
 * One galaxy, nebula or group of galaxies seen on a stack, as an ellipse in the picture's pixels.
 * The backend moves it by the picture's crop corner, as it does the stars.
 */
export interface AstrometryOverlayObject {
    /** The text to draw: the object's most familiar catalog name. */
    name: string;
    /** SIMBAD's main identifier of the object. */
    simbadId: string;
    /** `galaxy`, `nebula` or `group` (a group of galaxies). */
    kind: string;
    /** Center x, in 1-based pixels of the processed picture. */
    x: number;
    /** Center y, in 1-based pixels of the processed picture. */
    y: number;
    /** Full length of the ellipse's major axis, in pixels. */
    majorAxisPx: number;
    /** Full length of the ellipse's minor axis, in pixels. */
    minorAxisPx: number;
    /** Angle of the major axis in the picture, in degrees from +x toward +y. */
    angleDeg: number;
    /** Catalog right ascension, in degrees. */
    raDeg: number;
    /** Catalog declination, in degrees. */
    decDeg: number;
    /** The catalog's full major axis on the sky, in arcminutes. */
    majorAxisArcmin: number;
    /** The catalog's full minor axis on the sky, in arcminutes. */
    minorAxisArcmin: number;
    /** True when the catalog gave no minor axis or angle, so the outline is a circle. */
    shapeAssumed: boolean;
    /** For a group, the names of its members seen on the stack; empty for any other object. */
    members: string[];
    /** Width of the picture the pixels refer to. */
    referenceWidth: number;
    /** Height of the picture the pixels refer to. */
    referenceHeight: number;
}

/** The saved star names of a stack. */
export interface StackIdentificationResult {
    /** Only the matched stars (detected and named), in 1-based pixels of the stack's processed picture. */
    stars: AstrometryOverlayStar[];
    /** How many stars are named: the length of `stars`. */
    namedCount: number;
    /** How many of the named stars have photometry. */
    photometryCount: number;
    /** How many of the named stars have a spectrum. */
    spectroscopyCount?: number;
    /** The galaxies, nebulae and groups seen on the stack; absent or empty for a stack made before they were kept. */
    objects?: AstrometryOverlayObject[];
    /** True when the stack has no real plate solution (a pointing read from the header does not count). */
    noPlateSolution?: boolean;
    /** Sentences for the person, such as why SIMBAD names are missing. */
    notes?: string[];
}

/** The star names of a stack, and the job that makes them. */
export interface StackIdentificationState {
    /** True while a job is naming the stars. */
    running: boolean;
    /** The latest naming job, or null. */
    jobId: string | null;
    /** Share done, 0 to 1, while running. */
    progress: number | null;
    /** What the running job is doing. */
    message: string | null;
    /** Why the last job failed, or null. */
    error: string | null;
    /** The saved names, or null when there are none for the stack as it is. */
    identification: StackIdentificationResult | null;
}

/**
 * Starts naming the detected stars of a stack, as a job of the analysis type.
 * @param targetId The target.
 * @param stackPath The stack shown.
 * @param force Run even when the stack's names are current. An unchanged stack is skipped without it.
 * @returns The job id, and whether one was already running.
 */
export async function startStackIdentification(
    targetId: string,
    stackPath: string,
    force = false
): Promise<{ status: string; jobId: string }> {
    return callBackend("analysis:identify_stack", {
        target_id: targetId.trim(),
        stack_path: stackPath,
        ...(force ? { force: true } : {})
    });
}

/**
 * Reads the saved star names of a stack and the state of the job that makes them.
 * @param targetId The target.
 * @param stackPath The stack shown.
 * @param onStack True when the viewer draws the stack file itself: the labels keep the stack's own pixels.
 *   Left false, they are placed on the stack's processed picture (moved by its crop corner).
 * @returns The state.
 */
export async function fetchStackIdentification(
    targetId: string,
    stackPath: string,
    onStack = false
): Promise<StackIdentificationState> {
    return callBackend("analysis:get_stack_identification", {
        target_id: targetId.trim(),
        stack_path: stackPath,
        ...(onStack ? { on_stack: true } : {})
    });
}

/**
 * The stars placed on an image, with the reason when there are none.
 */
export interface AstrometryOverlayResult {
    /** The stars placed on the image. */
    stars: AstrometryOverlayStar[];
    /** Why there are no stars (for example, no sky solution), or null. */
    reason: string | null;
}

/**
 * Fetches identified stars and their pixel coordinates for astrometry overlay.
 * @param targetId The target identifier to fetch stars for.
 * @param limit Maximum number of stars to return. Zero (the default) means
 *   every star the library places on the image.
 * @param imagePath The image being shown. The stars are placed on it. When
 *   omitted, the target's current stack is used.
 * @returns The star overlay items with pixel coordinates and labels, and the
 *   reason when there are none.
 */
export async function fetchAstrometryOverlayStars(
    targetId: string,
    limit = 0,
    imagePath?: string | null
): Promise<AstrometryOverlayResult> {
    if (!targetId || targetId.trim() === '') return { stars: [], reason: null };
    const data = await callBackend("astronomy:get_overlay_stars", {
        target_id: targetId.trim(),
        limit,
        ...(imagePath ? { image_path: imagePath } : {})
    });
    return {
        stars: Array.isArray(data?.stars) ? (data.stars as AstrometryOverlayStar[]) : [],
        reason: typeof data?.reason === 'string' ? data.reason : null
    };
}
