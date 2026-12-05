/**
 * @file test_pictureChoice.test.ts
 * @description Tests the choice of the picture the Image Viewer opens on: the newest picture of the
 * default configuration, else the newest picture of all.
 */
import { describe, expect, it } from 'vitest';
import { chooseDefaultPicture } from '../utils/pictureChoice';

describe('chooseDefaultPicture', () => {
    it('takes the first picture made from the default configuration', () => {
        const pictures = [
            { path: '/newest.fits', isDefaultConfiguration: false },
            { path: '/default-newest.fits', isDefaultConfiguration: true },
            { path: '/default-older.fits', isDefaultConfiguration: true },
        ];
        expect(chooseDefaultPicture(pictures)?.path).toBe('/default-newest.fits');
    });

    it('takes the newest picture of all when none is from the default configuration', () => {
        const pictures = [{ path: '/newest.fits' }, { path: '/older.fits', isDefaultConfiguration: false }];
        expect(chooseDefaultPicture(pictures)?.path).toBe('/newest.fits');
    });

    it('gives null for a target with no picture', () => {
        expect(chooseDefaultPicture([])).toBeNull();
    });
});
