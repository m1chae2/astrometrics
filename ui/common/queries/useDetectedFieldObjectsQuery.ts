/**
 * @module useDetectedFieldObjectsQuery
 * @fileoverview Query for the galaxies, nebulae and groups of galaxies that astrometry saw on the
 * library's image stacks, for the Planetarium's Galaxies chip and its galaxy outlines.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';
import type { DetectedFieldObjectsAnswer } from '../types/planetariumTypes';

/**
 * Query for `planetarium:get_detected_field_objects`, asked only while `enabled` is true (the
 * Galaxies chip is on). Sent quietly (no error pop-up). The library-changed event marks this key
 * as old when a run saves new objects.
 *
 * @param {boolean} enabled Whether the Galaxies chip is on.
 * @returns {import('@tanstack/react-query').UseQueryResult<DetectedFieldObjectsAnswer>} The query result.
 */
export const useDetectedFieldObjectsQuery = (enabled: boolean) => {
    const isDisplayActive = useIsDisplayActive();
    const policy = catalogQueryPolicy(isDisplayActive);
    return useQuery({
        queryKey: ['detectedFieldObjects'],
        queryFn: () => callBackend('planetarium:get_detected_field_objects', {}, { silent: true }),
        ...policy,
        enabled: enabled && policy.enabled,
    });
};
