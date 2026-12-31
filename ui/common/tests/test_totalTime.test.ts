/**
 * @file test_totalTime.test.ts
 * @description The words of a time: run times in minutes, total exposures that keep their seconds
 * while they are short, and the length of one picture.
 */
import { describe, expect, it } from 'vitest';
import { formatExposureSeconds, formatTotalExposure, formatTotalTime } from '../utils/totalTime';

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

describe('formatExposureSeconds', () => {
    it.each([
        [300, '300 s'],
        [0.5, '0.5 s'],
        [0.20000000000000004, '0.2 s'],
        [2.478260869565, '2.48 s'],
        [1.999999, '2 s'],
        [0.01, '0.01 s'],
        [0.00025, '0.00025 s'],
    ])('writes a picture of %s seconds as %s', (seconds, words) => {
        expect(formatExposureSeconds(seconds)).toBe(words);
    });
});
