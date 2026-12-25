/**
 * @file test_observableText.test.ts
 * @description Tests of the phrase that says when an object is within the altitude limits.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { altitudeLimitsOf, observableText } from '../utils/observableText';
import type { Telescope } from '../types/backendTypes';

const limits = { min: 30, max: 80 };
const neither = { observable_from: null, observable_until: null, clear: true, altitude_deg: 50 };

describe('observableText', () => {
    beforeEach(() => { vi.stubEnv('TZ', 'America/Denver'); });
    afterEach(() => { vi.unstubAllEnvs(); });

    it('writes the local time it leaves the limits or comes within them', () => {
        expect(observableText({ ...neither, observable_until: '2026-12-24T09:50:00Z' }, limits))
            .toBe('Until 2:50 AM');
        // The coming in is written even when the leaving is known too.
        expect(observableText(
            { observable_from: '2026-12-24T04:15:00+00:00', observable_until: '2026-12-24T09:50:00Z' }, limits
        )).toBe('From 9:15 PM');
    });

    it.each([
        ['within them', {}, 'Up all night'],
        ['under the minimum', { altitude_deg: 12 }, 'Too low all night'],
        ['behind the horizon', { clear: false }, 'Too low all night'],
        ['over the maximum', { altitude_deg: 85 }, 'Too high all night'],
    ])('tells the cases with no time apart: %s', (_, changes, expected) => {
        expect(observableText({ ...neither, ...changes }, limits)).toBe(expected);
    });

    it('says nothing for an older backend or for unknown limits', () => {
        expect(observableText({ clear: true, altitude_deg: 50 }, limits)).toBeNull();
        expect(observableText(neither, null)).toBeNull();
    });
});

describe('altitudeLimitsOf', () => {
    const telescope = { altitude_limits_enabled: true, min_altitude_deg: -90, max_altitude_deg: 80 } as Telescope;

    it('never goes below the horizon and ignores limits that are off', () => {
        expect(altitudeLimitsOf(telescope)).toEqual({ min: 0, max: 80 });
        expect(altitudeLimitsOf({ ...telescope, altitude_limits_enabled: false })).toEqual({ min: 0, max: 90 });
        expect(altitudeLimitsOf(null)).toEqual({ min: 0, max: 90 });
        expect(altitudeLimitsOf(undefined)).toBeNull();
    });
});
