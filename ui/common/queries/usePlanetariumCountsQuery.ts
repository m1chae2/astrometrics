/**
 * @module usePlanetariumCountsQuery
 * @fileoverview Query for the numbers on the Planetarium's count chips: measured stars, variable
 * stars, emission-line stars, galaxies and the stars of each measured spectral class.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';
import type { PlanetariumCounts } from '../types/planetariumTypes';

/**
 * Fetches the counts from `planetarium:get_counts`.
 *
 * Sent quietly (no error pop-up): the chip row shows a short note when the counts are missing.
 *
 * @param {string | undefined} target A target id to count inside, or undefined for the whole library.
 * @returns {Promise<PlanetariumCounts>} The counts.
 */
export async function fetchPlanetariumCounts(target: string | undefined): Promise<PlanetariumCounts> {
    return callBackend('planetarium:get_counts', target ? { target } : {}, { silent: true });
}

/**
 * Query for the count chips. App.tsx invalidates this key on `catalog:changed`. A hidden display
 * does not fetch.
 *
 * @param {string | undefined} target A target id to count inside, or undefined for the whole library.
 * @returns {import('@tanstack/react-query').UseQueryResult<PlanetariumCounts>} The query result.
 */
export const usePlanetariumCountsQuery = (target: string | undefined) => {
    const isDisplayActive = useIsDisplayActive();
    return useQuery({
        queryKey: ['planetariumCounts', target ?? ''],
        queryFn: () => fetchPlanetariumCounts(target),
        ...catalogQueryPolicy(isDisplayActive),
    });
};
