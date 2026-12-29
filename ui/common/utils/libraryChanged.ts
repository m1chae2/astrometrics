/**
 * @fileoverview What the app does when the backend sends `library:changed`.
 *
 * The backend sends it after a write through its RPC methods (a target or star edit, a setting), so the
 * screens showing that data read it again. A job that ended counts as a change of any data.
 * The payload names the kind of data (`domain`). This module lists which cached reads each kind
 * makes old; `App.tsx` calls `handleLibraryChanged` for the event.
 */

import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../queries/observationQueryKeys';
import type { QueryClient } from '@tanstack/react-query';
import { QUALITY_QUERY_KEY_PREFIX } from '../queries/qualityQueryKeys';
import { invalidateTargetReads } from '../queries/targetReadQueryKeys';
import { bumpCatalogVersion } from './catalogVersionStore';

/** The payload of the `library:changed` event. */
export interface LibraryChangedPayload {
    /** The kind of data: `targets`, `stars`, `settings` or `jobs` (any data may be new). */
    domain?: string;
    /** The RPC method of the write, or a short name such as `library:claimed`. */
    reason?: string;
}

/** The query keys (first item) of the reads about targets, their frames and their stacks. */
export const TARGET_QUERY_KEY_NAMES = [
    'targetList',
    'targetCameraIndex',
    'targetDataAvailability',
    'stackSummary',
    'stackPictures',
    'stackWarnings',
    'stackIdentification',
    'setAsideFrames',
    'mosaicPreview',
    'calibrationHealth',
    'calibrationLibrary',
] as const;

/** The query keys (first item) of the star lists and counts. */
export const STAR_QUERY_KEY_NAMES = [
    'astronomyList',
    'astronomyCount',
    'targetDataAvailability',
    'planetariumCounts',
    'filteredStars',
    'galaxyTargets',
    'detectedFieldObjects',
    'astrometryOverlayStars',
] as const;

/** The query keys (first item) of the settings reads. */
export const SETTING_QUERY_KEY_NAMES = [
    'observatory', 'observatorySource',
    // What depends on the observatory's location, which a save can change.
    OBSERVATIONS_QUERY_KEY[0], TONIGHT_PACKAGE_QUERY_KEY[0], 'clouds',
] as const;

/**
 * Marks the cached reads of a changed kind of data as old, so the screens that show them read again.
 *
 * @param queryClient The app's query client.
 * @param payload The event payload. A missing or unknown domain is treated like `jobs`: everything
 *     except settings is read again, because it is not known what changed.
 * @return Nothing.
 */
export function handleLibraryChanged(queryClient: QueryClient, payload: LibraryChangedPayload | undefined): void {
    const domain = payload?.domain;
    const names: string[] = [];
    let readsTargets = false;
    let readsStars = false;
    if (domain === 'settings') {
        names.push(...SETTING_QUERY_KEY_NAMES);
    } else {
        if (domain === 'targets' || domain !== 'stars') {
            names.push(...TARGET_QUERY_KEY_NAMES);
            readsTargets = true;
        }
        if (domain === 'stars' || domain !== 'targets') {
            names.push(...STAR_QUERY_KEY_NAMES);
            readsStars = true;
        }
        if (domain !== 'targets' && domain !== 'stars') {
            names.push(QUALITY_QUERY_KEY_PREFIX[0]);
        }
    }
    const wanted = new Set<unknown>(names);
    void queryClient.invalidateQueries({
        predicate: (query) => wanted.has(query.queryKey[0]),
    });
    if (readsTargets) void invalidateTargetReads(queryClient);
    // The Planetarium keeps its sky sources outside the query cache.
    if (readsStars) bumpCatalogVersion();
}
