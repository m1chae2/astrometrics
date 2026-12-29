/**
 * @fileoverview Tests that one prefix call refreshes every quality query.
 */
import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';
import {
    isAffectedByMeasurement,
    PLAN_QUERY_KEY_PREFIX,
    QUALITY_QUERY_KEY_PREFIX,
    qualityQueryKeys,
} from '../common/queries/qualityQueryKeys';
import { UI_EVENTS } from '../common/types/backendTypes';

describe('qualityQueryKeys', () => {
    it('starts every key with the shared prefix', () => {
        expect(qualityQueryKeys.frameStatuses('M 13').slice(0, 1)).toEqual([...QUALITY_QUERY_KEY_PREFIX]);
        expect(qualityQueryKeys.nights().slice(0, 1)).toEqual([...QUALITY_QUERY_KEY_PREFIX]);
    });

    it('marks every quality query stale with one prefix call and leaves other queries alone', async () => {
        const client = new QueryClient();
        client.setQueryData(qualityQueryKeys.frameStatuses('M 13'), []);
        client.setQueryData(qualityQueryKeys.nights(), []);
        client.setQueryData(['targetDataAvailability'], {});

        await client.invalidateQueries({ queryKey: QUALITY_QUERY_KEY_PREFIX });

        const staleByKey = client
            .getQueryCache()
            .getAll()
            .map((query) => [query.queryKey[0], query.state.isInvalidated]);
        expect(staleByKey).toContainEqual(['quality', true]);
        expect(staleByKey).toContainEqual(['targetDataAvailability', false]);
        expect(staleByKey.filter(([key, stale]) => key === 'quality' && stale)).toHaveLength(2);
    });

    it('names the event the backend sends when frames were measured', () => {
        expect(UI_EVENTS['quality:measured']).toBe('quality:measured');
    });
});

describe('advisory, performance and plan key builders', () => {
    const payload = { target_id: 'M 13', observing_night_ids: ['2026-10-13'] };

    it('refreshes target keys only for the measured target', () => {
        expect(isAffectedByMeasurement(qualityQueryKeys.frameStatuses('M 13'), payload)).toBe(true);
        expect(isAffectedByMeasurement(qualityQueryKeys.frameStatuses('M 57'), payload)).toBe(false);
    });

    it('refreshes night keys only for the measured nights', () => {
        expect(isAffectedByMeasurement(qualityQueryKeys.nightPerformance('2026-10-13'), payload)).toBe(true);
        expect(isAffectedByMeasurement(qualityQueryKeys.nightPerformance('2026-10-01'), payload)).toBe(false);
        expect(isAffectedByMeasurement(qualityQueryKeys.nights(), payload)).toBe(true);
    });

    it('keeps other reads out of the measurement refresh', () => {
        expect(isAffectedByMeasurement(['targetDataAvailability'], payload)).toBe(false);
        expect(isAffectedByMeasurement([...PLAN_QUERY_KEY_PREFIX, 'list'], payload)).toBe(false);
    });
});
