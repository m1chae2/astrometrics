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
            { path: '/newest.fits', is_default_configuration: false },
            { path: '/default-newest.fits', is_default_configuration: true },
            { path: '/default-older.fits', is_default_configuration: true },
        ];
        expect(chooseDefaultPicture(pictures)?.path).toBe('/default-newest.fits');
    });

    it('takes the newest picture of all when none is from the default configuration', () => {
        const pictures = [{ path: '/newest.fits' }, { path: '/older.fits', is_default_configuration: false }];
        expect(chooseDefaultPicture(pictures)?.path).toBe('/newest.fits');
    });

    it('gives null for a target with no picture', () => {
        expect(chooseDefaultPicture([])).toBeNull();
    });
});
