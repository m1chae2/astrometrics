/**
 * @module useDetectedFieldObjectsQuery
 * @fileoverview Query for the galaxies, nebulae and groups of galaxies that astrometry saw on the
 * library's image stacks, for the Planetarium's galaxy outlines and the real shape of galaxy targets.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../context/DisplayActiveContext';
import { catalogQueryPolicy } from './catalogQueryPolicy';
import { callBackend } from '../services/backendApi';
import type { DetectedFieldObjectsAnswer } from '../types/planetariumTypes';

/**
 * Query for `planetarium:get_detected_field_objects`, always asked while the display is shown (the
 * backend keeps each stack's answer). Sent quietly (no error pop-up). The library-changed event
 * marks this key as old when a run saves new objects.
 *
 * @returns {import('@tanstack/react-query').UseQueryResult<DetectedFieldObjectsAnswer>} The query result.
 */
export const useDetectedFieldObjectsQuery = () => {
    const isDisplayActive = useIsDisplayActive();
    const policy = catalogQueryPolicy(isDisplayActive);
    return useQuery({
        queryKey: ['detectedFieldObjects'],
        queryFn: () => callBackend('planetarium:get_detected_field_objects', {}, { silent: true }),
        ...policy,
    });
};
