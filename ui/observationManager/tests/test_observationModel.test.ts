/**
 * @file test_observationModel.test.ts
 * @description Tests of the set time, name matching and frame count words of the Observation Manager.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { capturedFramesText, setTimeText, targetKey } from '../observationModel';
import { CapturedFrames, ObjectVisibility } from '../../common/types/backendTypes';

/** Formats a moment the way the display does. */
const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

/** What an older backend says about a target: only when it sets. */
const olderText = (setUtc: string, now: Date) =>
    setTimeText({ id: 't', set_utc: setUtc } as ObjectVisibility, now);

describe('setTimeText in a fixed time zone', () => {
    beforeEach(() => { vi.stubEnv('TZ', 'America/Denver'); });
    afterEach(() => { vi.unstubAllEnvs(); });

    it('shows a UTC setting time as local time', () => {
        const text = olderText('05:39:00', new Date('2026-12-24T02:00:00Z'));
        expect(text).toBe(`Sets ${clock('2026-12-24T05:39:00Z')}`);
        expect(text).toMatch(/10:39/);
    });

    it('takes the next such time when it is after midnight UTC', () => {
        // 23:30 UTC now; 01:15 UTC is tomorrow, 6:15 PM local today.
        expect(olderText('01:15:00', new Date('2026-12-23T23:30:00Z'))).toMatch(/06:15|6:15/);
    });

    it('uses the offset of the day it sets, across the change to summer time', () => {
        // Clocks go forward at 09:00 UTC on 8 March 2026: 10:00 UTC that day is 4 AM, not 3 AM.
        expect(olderText('10:00:00', new Date('2026-03-08T08:00:00Z'))).toMatch(/0?4:00/);
    });

    it('says when a target never sets, and nothing for a value it does not know', () => {
        const now = new Date('2026-12-24T02:00:00Z');
        expect(olderText('Circumpolar', now)).toBe('Up all night');
        expect(olderText('Never Rises', now)).toBeNull();
    });
});

describe('setTimeText with the times in the night', () => {
    const now = new Date('2026-12-24T02:00:00Z');

    it('writes them instead of the setting time', () => {
        const target = {
            id: 't', set_utc: '05:39:00', observable_from: '2026-12-24T01:00:00Z',
            observable_until: '2026-12-24T09:50:00Z', observable_kind: 'until',
        } as unknown as ObjectVisibility;
        expect(setTimeText(target, now)).toMatch(/^Until /);
    });

    it('says a target that was not listed is below the horizon', () => {
        expect(setTimeText(undefined, now)).toBe('Below horizon');
    });
});

describe('targetKey and capturedFramesText', () => {
    it('ignores case, spaces and underscores in a name', () => {
        expect(targetKey('NGC_7331')).toBe(targetKey('ngc 7331'));
    });

    it('counts one frame and leaves out an empty set aside count', () => {
        expect(capturedFramesText({ frame_count: 1, frames_excluded: 0 } as CapturedFrames)).toBe('1 frame');
    });
});
