/**
 * @fileoverview Tests for the shared target list's catalog, camera and sort rules.
 */
import { describe, expect, it } from 'vitest';
import {
    CAMERA_ALL,
    CATALOG_ALL,
    CATALOG_MESSIER,
    CATALOG_NGC_IC,
    CATALOG_NO_IMAGE,
    CATALOG_PLANETS,
    CATALOG_STARS,
    SORT_ALPHABETICAL,
    SORT_NEWEST,
    formatLastImaged,
    hasProcessedImage,
    newestStack,
    matchesCamera,
    matchesCatalog,
    sortTargets,
} from '../common/hooks/targetListFiltering';
import type { TargetCameraIndex } from '../common/services/backendApi';
import { TargetObjectType } from '../common/types/backendTypes';

const processed = { stacks: [{ stacked_image: 'a.fits' }] };

/**
 * Builds a list entry with the kind the library would give its name.
 *
 * @param {string} id - The target id.
 * @param {TargetObjectType} objectType - The library's `objectType` for it.
 * @param {boolean} [withImage=true] - Whether it has a stacked image.
 * @return {object} The entry.
 */
const entry = (id: string, objectType: TargetObjectType, withImage = true) =>
    withImage ? { id, object_type: objectType, ...processed } : { id, object_type: objectType };
const T = TargetObjectType;
const cameraIndex: TargetCameraIndex = {
    cameras: [{ name: 'ZWO', target_count: 2 }],
    targets: {
        'M 2': { last_frame_time: 100, cameras: { ZWO: { frame_count: 3, last_frame_time: 100 } } },
        'M 10': { last_frame_time: 300, cameras: { Nikon: { frame_count: 1, last_frame_time: 300 } } },
        Vega: { last_frame_time: 200, cameras: { ZWO: { frame_count: 2, last_frame_time: 200 } } },
    },
};

describe('matchesCatalog', () => {
    it('separates Messier from NGC and IC objects', () => {
        expect(matchesCatalog(entry('M 31', T.MESSIER), CATALOG_MESSIER)).toBe(true);
        expect(matchesCatalog(entry('NGC 6823', T.NGC), CATALOG_MESSIER)).toBe(false);
        expect(matchesCatalog(entry('IC 434', T.IC), CATALOG_NGC_IC)).toBe(true);
        expect(matchesCatalog(entry('NGC 6823', T.NGC), CATALOG_NGC_IC)).toBe(true);
        expect(matchesCatalog(entry('Vega', T.STAR), CATALOG_NGC_IC)).toBe(false);
    });

    it('lists named targets such as Vega only under All Targets and Stars', () => {
        expect(matchesCatalog(entry('Vega', T.STAR), CATALOG_ALL)).toBe(true);
        expect(matchesCatalog(entry('Vega', T.STAR), CATALOG_MESSIER)).toBe(false);
    });

    it('hides targets without a stacked image except under No Image', () => {
        expect(matchesCatalog(entry('M 1', T.MESSIER, false), CATALOG_ALL)).toBe(false);
        expect(matchesCatalog(entry('M 1', T.MESSIER, false), CATALOG_NO_IMAGE)).toBe(true);
        expect(matchesCatalog(entry('M 31', T.MESSIER), CATALOG_NO_IMAGE)).toBe(false);
    });
});

describe('Stars and Planets catalogs', () => {
    it('lists solar-system bodies under Planets only', () => {
        expect(matchesCatalog(entry('Jupiter', T.SOLAR_SYSTEM), CATALOG_PLANETS)).toBe(true);
        expect(matchesCatalog(entry('Jupiter', T.SOLAR_SYSTEM), CATALOG_STARS)).toBe(false);
        expect(matchesCatalog(entry('Vega', T.STAR), CATALOG_PLANETS)).toBe(false);
    });

    it('lists only the star kind under Stars', () => {
        expect(matchesCatalog(entry('Vega', T.STAR), CATALOG_STARS)).toBe(true);
        for (const kind of [T.MESSIER, T.NGC, T.IC, T.COMET, T.CALIBRATION]) {
            expect(matchesCatalog(entry('x', kind), CATALOG_STARS)).toBe(false);
        }
    });

    it('lists nothing under a kind-based catalog when the kind is missing', () => {
        expect(matchesCatalog({ id: 'Vega', ...processed }, CATALOG_STARS)).toBe(false);
        expect(matchesCatalog({ id: 'Vega', ...processed }, CATALOG_ALL)).toBe(true);
    });

    it('still hides targets without a stacked image', () => {
        expect(matchesCatalog(entry('Sirius', T.STAR, false), CATALOG_STARS)).toBe(false);
        expect(matchesCatalog(entry('Venus', T.SOLAR_SYSTEM, false), CATALOG_PLANETS)).toBe(false);
    });
});

describe('matchesCamera', () => {
    it('keeps everything for All Cameras and only imaged targets for a camera', () => {
        expect(matchesCamera({ id: 'M 10' }, CAMERA_ALL, cameraIndex)).toBe(true);
        expect(matchesCamera({ id: 'M 10' }, 'ZWO', cameraIndex)).toBe(false);
        expect(matchesCamera({ id: 'Vega' }, 'ZWO', cameraIndex)).toBe(true);
        expect(matchesCamera({ id: 'Moon' }, 'ZWO', cameraIndex)).toBe(false);
    });
});

describe('sortTargets', () => {
    const targets = [{ id: 'M 10' }, { id: 'M 2' }, { id: 'Vega' }, { id: 'Moon' }];

    it('sorts names so numbers sort as numbers', () => {
        const ids = sortTargets(targets, SORT_ALPHABETICAL, CAMERA_ALL, cameraIndex).map((t) => t.id);
        expect(ids).toEqual(['M 2', 'M 10', 'Moon', 'Vega']);
    });

    it('puts the most recently imaged first and unknown times last', () => {
        const ids = sortTargets(targets, SORT_NEWEST, CAMERA_ALL, cameraIndex).map((t) => t.id);
        expect(ids).toEqual(['M 10', 'Vega', 'M 2', 'Moon']);
    });

    it('uses the chosen camera\'s time, not the overall time', () => {
        const ids = sortTargets(targets, SORT_NEWEST, 'ZWO', cameraIndex).map((t) => t.id);
        expect(ids.slice(0, 2)).toEqual(['Vega', 'M 2']);
    });
});

describe('formatLastImaged', () => {
    /**
     * Gives the seconds since 1970 for a moment on this computer's clock.
     *
     * @param {...number} parts - Year, month (0 is January), day, hour and minute.
     * @return {number} The seconds since 1970.
     */
    const localSeconds = (...parts: [number, number, number, number, number]) => new Date(...parts).getTime() / 1000;

    /** Late evening and just after midnight both keep the local date, east or west of Greenwich. */
    it('formats a time as the local date', () => {
        expect(formatLastImaged(localSeconds(2026, 11, 29, 23, 30))).toBe('Imaged 2026-12-29');
        expect(formatLastImaged(localSeconds(2027, 0, 1, 0, 30))).toBe('Imaged 2027-01-01');
    });

    /** A target with no known time has no subtitle. */
    it('returns undefined for no time', () => {
        expect(formatLastImaged(null)).toBeUndefined();
    });
});

describe('hasProcessedImage', () => {
    it('is true when any stack names a stacked file, an image or a spectrum', () => {
        expect(hasProcessedImage({ stacks: [{ stacked_image: '' }, { stacked_image: '/s/spectrum.fits' }] })).toBe(true);
    });

    it('is false for no stacks, or stacks with no file', () => {
        expect(hasProcessedImage({})).toBe(false);
        expect(hasProcessedImage({ stacks: [] })).toBe(false);
        expect(hasProcessedImage({ stacks: [{ stacked_image: '  ' }, {}] })).toBe(false);
    });
});

describe('newestStack', () => {
    const made = (stacked_image: string, createdAt?: string) => ({
        stacked_image, created_at: createdAt,
    });

    it('takes the stack whose stacking summary is the latest', () => {
        const stacks = [made('/a.fits', '2026-11-30T00:00:00Z'), made('/b.fits', '2026-12-02T00:00:00Z'), made('/c.fits')];
        expect(newestStack(stacks)?.stacked_image).toBe('/b.fits');
    });

    it('counts a stack with no summary as the oldest, and gives null for no stack', () => {
        expect(newestStack([made('/a.fits'), made('/b.fits', '2026-11-30T00:00:00Z')])?.stacked_image).toBe('/b.fits');
        expect(newestStack([])).toBeNull();
        expect(newestStack(undefined)).toBeNull();
    });
});
