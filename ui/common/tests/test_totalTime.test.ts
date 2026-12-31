/**
 * @file test_totalTime.test.ts
 * @description The words of a total time: run times in minutes, and exposures that keep their seconds
 * while they are short.
 */
import { describe, expect, it } from 'vitest';
import { formatTotalExposure, formatTotalTime } from '../utils/totalTime';

describe('formatTotalExposure', () => {
    it.each([
        [3, '3 s'],
        [59.7, '1 min'],
        [80, '1 min 20 s'],
        [120, '2 min'],
        [599, '9 min 59 s'],
        [600, '10 min'],
        [4800, '1 h 20 min'],
    ])('writes %s seconds of exposure as %s', (seconds, words) => {
        expect(formatTotalExposure(seconds)).toBe(words);
    });
});

describe('formatTotalTime', () => {
    it('writes a run time to whole minutes, as the plan rows do', () => {
        expect(formatTotalTime(80)).toBe('1 min');
        expect(formatTotalTime(4800)).toBe('1 h 20 min');
    });
});
