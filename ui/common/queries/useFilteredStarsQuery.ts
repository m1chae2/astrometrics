/**
 * @module useFilteredStarsQuery
 * @fileoverview Query for the stars that match the star filter chips (`stars:query_filtered`), for the
 * Planetarium's star list and sky and the Astronomy Manager's star list.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';
import type { FilteredStarsAnswer, StarFilters } from '../types/starFilterTypes';

/** What the query asks for besides the chips. */
export interface FilteredStarsScope {
    /** A target id to list inside, or undefined for the whole library. */
    target?: string;
    /** Target ids to list inside (the targets the Planetarium's target list shows), so the list covers the stars the
     * chip counts cover. An empty array lists no star. The backend uses it instead of `target` when given. */
    targetIds?: string[];
    /** Text to find in a star's id or name. */
    text?: string;
    /** Most stars to return; leave it out for every match. */
    limit?: number;
    /** How many matching stars to skip. */
    offset?: number;
}

/**
 * Fetches the matching stars from `stars:query_filtered`. Only the chips that are on are sent.
 *
 * Throws on failure, so a failed request is retried and never kept as an empty answer.
 *
 * @param {StarFilters} filters The chips.
 * @param {FilteredStarsScope} scope The target, the name search and the page.
 * @returns {Promise<FilteredStarsAnswer>} The page of stars and the total number of matches.
 */
export async function fetchFilteredStars(filters: StarFilters, scope: FilteredStarsScope): Promise<FilteredStarsAnswer> {
    const payload: Record<string, unknown> = {};
    if (scope.target) payload.target = scope.target;
    if (scope.targetIds) payload.target_ids = scope.targetIds;
    if (filters.spectralClass) payload.spectral_class = filters.spectralClass;
    if (filters.variable) payload.variable = true;
    if (filters.emission) payload.emission = true;
    if (filters.measured) payload.measured = true;
    if (filters.line) payload.feature = filters.line;
    if (scope.text) payload.text = scope.text;
    if (scope.limit) payload.limit = scope.limit;
    if (scope.offset) payload.offset = scope.offset;
    const data = await callBackend('stars:query_filtered', payload, { silent: true });
    return { stars: Array.isArray(data?.stars) ? data.stars : [], total: typeof data?.total === 'number' ? data.total : 0 };
}

/**
 * Query for the stars that match the chips, asked only while `enabled` is true. App.tsx invalidates
 * this key on `catalog:changed`. A hidden display does not fetch.
 *
 * @param {StarFilters} filters The chips.
 * @param {FilteredStarsScope} scope The target, the name search and the page.
 * @param {boolean} enabled Whether any star chip is on.
 * @returns {import('@tanstack/react-query').UseQueryResult<FilteredStarsAnswer>} The query result.
 */
export const useFilteredStarsQuery = (filters: StarFilters, scope: FilteredStarsScope, enabled: boolean) => {
    const isDisplayActive = useIsDisplayActive();
    const policy = catalogQueryPolicy(isDisplayActive);
    return useQuery({
        queryKey: [
            'filteredStars', scope.target ?? '', scope.targetIds ?? null, filters.spectralClass, filters.variable, filters.emission,
            filters.measured, filters.line, scope.text ?? '', scope.limit ?? 0, scope.offset ?? 0,
        ],
        queryFn: () => fetchFilteredStars(filters, scope),
        ...policy,
        enabled: enabled && policy.enabled,
    });
};
