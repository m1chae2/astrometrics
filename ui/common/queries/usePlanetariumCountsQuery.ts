/**
 * @module usePlanetariumCountsQuery
 * @fileoverview Query for the numbers on the Planetarium's count chips: measured stars, variable
 * stars, emission-line stars, galaxies and the stars of each measured spectral class.
 */

import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';
import type { PlanetariumCounts } from '../types/planetariumTypes';

/** How long the set of targets must stay the same before the counts are asked for again, in milliseconds. */
export const COUNTS_SETTLE_MS = 400;

/**
 * Fetches the counts from `planetarium:get_counts`.
 *
 * Sent quietly (no error pop-up): the chip row shows a short note when the counts are missing.
 *
 * @param {string | undefined} target A target id to count inside, or undefined for the whole library.
 * @param {readonly string[] | undefined} targetIds The targets to count inside (the ones the filtered target
 *     list shows), or undefined for no such limit. An empty list counts nothing. A `target` wins over it.
 * @returns {Promise<PlanetariumCounts>} The counts.
 */
export async function fetchPlanetariumCounts(
    target: string | undefined,
    targetIds?: readonly string[]
): Promise<PlanetariumCounts> {
    if (target) return callBackend('planetarium:get_counts', { target }, { silent: true });
    if (targetIds) return callBackend('planetarium:get_counts', { target_ids: [...targetIds] }, { silent: true });
    return callBackend('planetarium:get_counts', {}, { silent: true });
}

/**
 * Query for the count chips. App.tsx invalidates this key on `catalog:changed`. A hidden display
 * does not fetch.
 *
 * The set of targets is part of the key, so a new filter asks again. The key follows the set only after
 * it has stayed the same for `COUNTS_SETTLE_MS`, so typing in the search box asks once, not per letter;
 * the counts already shown stay until the new ones arrive.
 *
 * @param {string | undefined} target A target id to count inside, or undefined for the whole library.
 * @param {readonly string[] | undefined} targetIds The targets the filtered list shows, or undefined for no limit.
 * @returns {import('@tanstack/react-query').UseQueryResult<PlanetariumCounts>} The query result.
 */
export const usePlanetariumCountsQuery = (target: string | undefined, targetIds?: readonly string[]) => {
    const isDisplayActive = useIsDisplayActive();
    const wantedKey = targetIds ? [...targetIds].sort().join('\n') : null;
    const [settledKey, setSettledKey] = useState<string | null>(wantedKey);
    useEffect(() => {
        if (wantedKey === settledKey) return undefined;
        const timer = setTimeout(() => setSettledKey(wantedKey), COUNTS_SETTLE_MS);
        return () => clearTimeout(timer);
    }, [wantedKey, settledKey]);
    const settledIds = useMemo(
        () => (settledKey === null ? undefined : (settledKey === '' ? [] : settledKey.split('\n'))),
        [settledKey]
    );
    return useQuery({
        queryKey: ['planetariumCounts', target ?? '', target ? null : settledKey],
        queryFn: () => fetchPlanetariumCounts(target, settledIds),
        // While a new filter's counts load, the last ones for the same scope stay on screen.
        placeholderData: (previousData, previousQuery) =>
            previousQuery?.queryKey[1] === (target ?? '') ? previousData : undefined,
        ...catalogQueryPolicy(isDisplayActive),
    });
};
