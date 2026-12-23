/**
 * @file observationQueryKeys.ts
 * @description React Query keys of the observations and of tonight's package, shared by the
 * Observation Manager's data hooks and the socket handler in App.tsx that refreshes them.
 */

/** Key of the observation lists (suggested, planned, complete). */
export const OBSERVATIONS_QUERY_KEY = ['observations'] as const;

/**
 * Builds the key of the observations of one night.
 * @param observingNightId The night.
 * @return The key. It starts with the key of the lists, so a changed observation refreshes it too.
 */
export const nightObservationsQueryKey = (observingNightId: string) =>
    [...OBSERVATIONS_QUERY_KEY, 'night', observingNightId] as const;

/** Key of tonight's package with its observations (`plan:current_package`). */
export const TONIGHT_PACKAGE_QUERY_KEY = ['tonightPackage'] as const;

/**
 * Key that holds the newest suggestion refresh result. App.tsx writes it when an `observations:changed`
 * event of kind `refreshed` arrives; the library panel reads it to show "Suggestions updated: ...".
 */
export const SUGGESTION_REFRESH_NOTICE_QUERY_KEY = ['suggestionRefreshNotice'] as const;

/** What an `observations:changed` event of kind `refreshed` reports: how many observations changed. */
export interface SuggestionRefreshCounts {
    added?: number;
    updated?: number;
    deleted?: number;
    /** Observations that new frames gave a night or created. */
    recorded?: number;
    /** Ids of the suggestions the refresh removed. */
    deletedObservationIds?: string[];
}
