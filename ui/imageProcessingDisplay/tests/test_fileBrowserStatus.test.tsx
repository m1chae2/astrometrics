/**
 * @file test_fileBrowserStatus.test.tsx
 * @description Tests of the File Browser's Status column: a chip for each status with the reason on hover,
 * set-aside frames listed after the target's own frames and out of reach of the checkboxes, the `status:`
 * filter, and the Put back flow with its confirm dialog.
 */
import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { FileBrowser, type FileItem } from '../fileBrowser/FileBrowser';
import { buildFrameStatusLookup } from '../../common/utils/frameStatus';
import type { FrameStatusReport } from '../../common/types/backendTypes';

const item = (name: string, date = '2026-11-01 21:00:00'): FileItem => ({
    path: `/lib/${name}`, name, camera: 'ZWO', gain: null, exposure_s: 60, filter: 'L', date,
});

const report: FrameStatusReport = {
    stacked_at: 100,
    frames: [
        { path: '/lib/a.fits', name: 'a.fits', state: 'included' },
        { path: '/lib/b.fits', name: 'b.fits', state: 'included', elongation: 1.25 },
        { path: '/lib/c.fits', name: 'c.fits', state: 'not_stacked' },
        { path: '/lib/_excluded/d.fits', name: 'd.fits', state: 'set_aside', kind: 'clouded', reason: '203 stars against a typical 3348', restorable: true },
    ],
};
function renderBrowser(overrides: Partial<React.ComponentProps<typeof FileBrowser>> = {}) {
    const onPutBackFrame = vi.fn();
    const onSelectFile = vi.fn();
    render(
        <FileBrowser
            files={[item('a.fits'), item('b.fits'), item('c.fits')]}
            rejectedFiles={[]}
            onSelectFile={onSelectFile}
            selectedFile={null}
            searchTerm=""
            onSearchChange={() => {}}
            checkedFiles={new Set()}
            onToggleFile={() => {}}
            onToggleAll={() => {}}
            selectedCamera="All"
            frameStatuses={buildFrameStatusLookup(report)}
            setAsideFiles={[{ ...item('d.fits'), path: '/lib/_excluded/d.fits', camera: '' }]}
            onPutBackFrame={onPutBackFrame}
            {...overrides}
        />,
    );
    return { onPutBackFrame, onSelectFile };
}

describe('File Browser Offset column', () => {
    const offsets = () => screen.getAllByRole('row').slice(1).map((row) => within(row).getAllByRole('cell')[6].textContent);

    it('shows the camera offset, also zero, and nothing when it is not known', () => {
        renderBrowser({
            files: [{ ...item('a.fits'), offset: 0 }, { ...item('b.fits'), offset: 10 }, item('c.fits')],
            setAsideFiles: [],
        });
        expect(offsets().sort()).toEqual(['', '0', '10']);
    });

    it('sorts by it', () => {
        renderBrowser({ files: [{ ...item('a.fits'), offset: 10 }, { ...item('b.fits'), offset: 0 }], setAsideFiles: [] });
        fireEvent.click(screen.getByText(/^Offset/));
        const first = offsets();
        fireEvent.click(screen.getByText(/^Offset/));
        expect(offsets()).toEqual([...first].reverse());
    });
});

describe('File Browser Status column', () => {
    it('shows a chip for each status', () => {
        renderBrowser();
        expect(screen.getAllByText('Included')).toHaveLength(2);
        expect(screen.getByText('Not stacked yet')).toBeTruthy();
        expect(screen.getByText('Set aside: cloud')).toBeTruthy();
    });

    it('lists a set-aside frame, and its checkbox cannot be ticked', () => {
        renderBrowser();
        expect(screen.getByText('d.fits')).toBeTruthy();
        expect((screen.getByLabelText('Select d.fits') as HTMLInputElement).disabled).toBe(true);
        expect((screen.getByLabelText('Select a.fits') as HTMLInputElement).disabled).toBe(false);
    });

    it('shows "Select all" as ticked when every frame but the set-aside one is', () => {
        renderBrowser({ checkedFiles: new Set(['/lib/a.fits', '/lib/b.fits', '/lib/c.fits']) });
        expect((screen.getByLabelText('Select all files') as HTMLInputElement).checked).toBe(true);
        expect((screen.getByLabelText('Select d.fits') as HTMLInputElement).checked).toBe(false);
    });

    it('selects a set-aside frame like any other row', () => {
        const { onSelectFile } = renderBrowser();
        fireEvent.click(screen.getByText('d.fits'));
        expect(onSelectFile).toHaveBeenCalledWith('/lib/_excluded/d.fits');
    });

    it('filters with status:set-aside', () => {
        renderBrowser({ searchTerm: 'status:set-aside' });
        expect(screen.getByText('d.fits')).toBeTruthy();
        expect(screen.queryByText('a.fits')).toBeNull();
    });

    it('filters with status:included', () => {
        renderBrowser({ searchTerm: 'status:included' });
        expect(screen.getByText('b.fits')).toBeTruthy();
        expect(screen.queryByText('d.fits')).toBeNull();
        expect(screen.queryByText('c.fits')).toBeNull();
    });
});

describe('Put back', () => {
    it('asks first, then puts the frame back', () => {
        const { onPutBackFrame, onSelectFile } = renderBrowser();
        fireEvent.click(screen.getByRole('button', { name: 'Put back' }));
        expect(onPutBackFrame).not.toHaveBeenCalled();
        expect(onSelectFile).not.toHaveBeenCalled();
        expect(screen.getByRole('dialog')).toBeTruthy();
        fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Put back' }));
        expect(onPutBackFrame).toHaveBeenCalledWith('/lib/_excluded/d.fits');
        expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('does nothing when the person cancels', () => {
        const { onPutBackFrame } = renderBrowser();
        fireEvent.click(screen.getByRole('button', { name: 'Put back' }));
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(onPutBackFrame).not.toHaveBeenCalled();
        expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('offers no button for a frame that cannot be put back', () => {
        const limited: FrameStatusReport = {
            frames: [{ path: '/lib/_excluded/d.fits', name: 'd.fits', state: 'set_aside', kind: 'trailed', restorable: false, restore_note: 'No record of where it came from.' }],
        };
        renderBrowser({ frameStatuses: buildFrameStatusLookup(limited) });
        expect(screen.queryByRole('button', { name: 'Put back' })).toBeNull();
        expect(screen.getByText('Set aside: trailed')).toBeTruthy();
    });
});
