/**
 * @module useGalaxyTargetsQuery
 * @fileoverview Query for the ids of the library targets that are galaxies, for the Galaxies chip.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';

/**
 * Query for the galaxy target ids from `planetarium:get_galaxy_targets`, asked only while `enabled`
 * is true (the Galaxies chip is on). App.tsx invalidates this key on `catalog:changed`.
 *
 * @param {boolean} enabled Whether the Galaxies chip is on.
 * @returns {import('@tanstack/react-query').UseQueryResult<string[]>} The query result.
 */
export const useGalaxyTargetsQuery = (enabled: boolean) => {
    const isDisplayActive = useIsDisplayActive();
    const policy = catalogQueryPolicy(isDisplayActive);
    return useQuery({
        queryKey: ['galaxyTargets'],
        queryFn: async () => {
            const data = await callBackend('planetarium:get_galaxy_targets', {}, { silent: true });
            return Array.isArray(data) ? data : [];
        },
        ...policy,
        enabled: enabled && policy.enabled,
    });
};
