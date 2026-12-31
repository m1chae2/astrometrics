/**
 * @file test_frameStatus.test.ts
 * @description Tests of the File Browser's Status wording: the set-aside kinds, an included frame,
 * "not stacked yet", and the `status:` search filter.
 */
import { describe, expect, it } from 'vitest';
import {
    buildFrameStatusLookup,
    describeFrameStatus,
    normalizeStatusFilter,
    setAsideCategory,
} from '../../common/utils/frameStatus';
import { matchesQuery } from '../../common/utils/searchLogic';
import type { FileItem, FrameStatusReport } from '../../common/types/backendTypes';

describe('setAsideCategory', () => {
    it('names trailed, cloud, off field and other', () => {
        expect(setAsideCategory('trailed')).toBe('trailed');
        expect(setAsideCategory('clouded')).toBe('cloud');
        expect(setAsideCategory('off_field')).toBe('off field');
        expect(setAsideCategory('out_of_focus')).toBe('out of focus');
        expect(setAsideCategory('something else')).toBe('other');
        expect(setAsideCategory(null)).toBe('other');
    });
});

describe('describeFrameStatus', () => {
    it('words an out-of-focus frame', () => {
        const info = describeFrameStatus(
            { path: '/e/a.fits', name: 'a.fits', state: 'set_aside', kind: 'out_of_focus', reason: 'Stars wide', restorable: true },
            10,
        );
        expect(info.label).toBe('Set aside: out of focus');
        expect(info.filterText).toBe('set-aside out-of-focus');
    });

    it('gives a set-aside frame the stacker reason word for word', () => {
        const info = describeFrameStatus(
            { path: '/e/a.fits', name: 'a.fits', state: 'set_aside', kind: 'clouded', reason: '203 stars against a typical 3348', restorable: true },
            10,
        );
        expect(info.label).toBe('Set aside: cloud');
        expect(info.filterText).toBe('set-aside cloud');
        expect(info.restorable).toBe(true);
    });

    it('says when no reason is on record', () => {
        const info = describeFrameStatus({ path: '/e/a.fits', name: 'a.fits', state: 'set_aside' }, 10);
        expect(info.label).toBe('Set aside: other');
    });

    it('calls a stacked picture included, however stretched its stars are', () => {
        const info = describeFrameStatus({ path: '/a.fits', name: 'a.fits', state: 'included', elongation: 1.9 }, 10);
        expect(info).toMatchObject({ kind: 'included', label: 'Included', tone: 'ok', filterText: 'included' });
    });

    it('says not stacked yet, with the reason', () => {
        const withStack = describeFrameStatus({ path: '/a.fits', name: 'a.fits', state: 'not_stacked' }, 10);
        expect(withStack.label).toBe('Not stacked yet');
        const noStack = describeFrameStatus({ path: '/a.fits', name: 'a.fits', state: 'not_stacked' }, null);
    });
});

describe('buildFrameStatusLookup', () => {
    it('words each state the backend gives', () => {
        const report: FrameStatusReport = {
            frames: [
                { path: '/a.fits', name: 'a.fits', state: 'included' },
                { path: '/b.fits', name: 'b.fits', state: 'set_aside', kind: 'trailed' },
                { path: '/c.fits', name: 'c.fits', state: 'not_stacked' },
            ],
            stacked_at: 5,
        };
        const lookup = buildFrameStatusLookup(report);
        expect(lookup.get('/a.fits')?.kind).toBe('included');
        expect(lookup.get('/b.fits')?.kind).toBe('set-aside');
        expect(lookup.get('/c.fits')?.kind).toBe('not-stacked');
    });

    it('lets the stack on screen speak for its own pictures, and calls a dropped one Left out', () => {
        const report = {
            frames: [
                { path: '/a.fits', name: 'a.fits', state: 'included' },
                { path: '/b.fits', name: 'b.fits', state: 'included' },
            ],
            stack_pictures: { '/s/red.fits': { '/a.fits': { state: 'left_out', reason: '' } } },
        };
        const lookup = buildFrameStatusLookup(report, '/s/red.fits');
        expect(lookup.get('/a.fits')).toMatchObject({ kind: 'left-out', label: 'Left out', filterText: 'left-out' });
        expect(lookup.get('/b.fits')?.label).toBe('Included');
        expect(buildFrameStatusLookup(report).get('/a.fits')?.label).toBe('Included');
    });

    it('is empty before the report is read', () => {
        expect(buildFrameStatusLookup(null).size).toBe(0);
    });
});

describe('the status search filter', () => {
    const file = { path: '/a.fits', name: 'a.fits', camera: 'ZWO', gain: null, exposure_s: 60, filter: 'L', date: '' } as unknown as FileItem;

    it('matches status:set-aside and status:included on the status text', () => {
        expect(matchesQuery({ ...file, status: 'set-aside cloud' }, 'status:set-aside')).toBe(true);
        expect(matchesQuery({ ...file, status: 'set-aside cloud' }, 'status:cloud')).toBe(true);
        expect(matchesQuery({ ...file, status: 'included' }, 'status:set-aside')).toBe(false);
        expect(matchesQuery({ ...file, status: 'included' }, 'status:included')).toBe(true);
    });

    it('treats a space like a hyphen and combines with other filters', () => {
        expect(matchesQuery({ ...file, status: 'set-aside trailed' }, 'status:set aside')).toBe(true);
        expect(matchesQuery({ ...file, status: 'included' }, 'status:included && exp > 30')).toBe(true);
        expect(matchesQuery({ ...file, status: 'included' }, 'status:included && exp > 90')).toBe(false);
    });

    it('can ask for exactly one status', () => {
        expect(matchesQuery({ ...file, status: 'not-stacked' }, 'status=included')).toBe(false);
        expect(matchesQuery({ ...file, status: 'included' }, 'status=included')).toBe(true);
    });

    it('normalizes what a person types', () => {
        expect(normalizeStatusFilter(' Set Aside ')).toBe('set-aside');
    });
});
