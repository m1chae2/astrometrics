/**
 * @file test_observableText.test.ts
 * @description Tests of the phrase that says when an object can be observed in the night.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { observableText } from '../utils/observableText';

describe('observableText', () => {
    beforeEach(() => { vi.stubEnv('TZ', 'America/Denver'); });
    afterEach(() => { vi.unstubAllEnvs(); });

    const from = '2026-12-25T03:11:00Z';
    const until = '2026-12-25T09:10:00Z';

    it.each([
        ['all_night', /^All night$/],
        ['until', /^Until 2:10\sAM$/],
        ['from', /^From 8:11\sPM$/],
        ['between', /^8:11\sPM – 2:10\sAM$/],
    ] as const)('says %s', (kind, expected) => {
        expect(observableText({ observable_from: from, observable_until: until, observable_kind: kind })).toMatch(expected);
    });

    it('says not tonight', () => {
        expect(observableText({ observable_from: null, observable_until: null, observable_kind: 'not_tonight' }))
            .toBe('Not tonight');
    });

    it('says nothing for an older backend', () => {
        expect(observableText({ observable_from: null, observable_until: null })).toBeNull();
    });
});
