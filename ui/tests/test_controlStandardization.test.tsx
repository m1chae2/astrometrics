/**
 * @fileoverview Tests for the shared controls that replaced one-off ones: the camera filter of the
 * file browser (a PopoverSelect), the sort order of the target list (compact Tabs).
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen } from '@testing-library/react';
import { FileBrowserToolbar } from '../imageProcessingDisplay/fileBrowser/FileBrowser';
import { TargetListFilterPanel } from '../common/radioList/TargetListFilterPanel';

vi.mock('../common/services/backendApi', () => ({ callBackend: vi.fn().mockResolvedValue([]) }));


const frame = (camera: string) => ({
    path: `/lib/${camera}.fits`, name: `${camera}.fits`, camera, gain: null, exposure_s: 60.0, filter: 'L', date: '2026-11-04',
});

describe('FileBrowser camera filter', () => {
    /** Choosing a camera reports its name; choosing "All Cameras" reports "All", as the old select did. */
    it('reports the chosen camera, and All for the empty choice', async () => {
        const user = userEvent.setup();
        const onCameraChange = vi.fn();
        render(
            <FileBrowserToolbar
                files={[frame('ASI533'), frame('Nikon')]}
                searchTerm=""
                onSearchChange={() => {}}
                selectedCamera="All"
                onCameraChange={onCameraChange}
                checkedFiles={new Set()}
            />,
        );
        await user.click(screen.getByRole('button', { name: 'Camera: All Cameras' }));
        await user.click(screen.getByRole('button', { name: 'Nikon' }));
        expect(onCameraChange).toHaveBeenCalledWith('Nikon');
        await user.click(screen.getByRole('button', { name: 'Camera: All Cameras' }));
        await user.click(screen.getByRole('button', { name: 'All Cameras' }));
        expect(onCameraChange).toHaveBeenLastCalledWith('All');
    });
});

describe('TargetListFilterPanel sort order', () => {
    /** The two sort choices are tabs, and picking Newest calls the same handler as before. */
    it('offers A-Z and Newest as tabs', async () => {
        const user = userEvent.setup();
        const onSortChange = vi.fn();
        render(
            <TargetListFilterPanel
                catalogOptions={['All Targets']}
                selectedCatalog="All Targets"
                onCatalogChange={() => {}}
                cameras={[]}
                selectedCamera="All"
                onCameraChange={() => {}}
                sort="A–Z"
                onSortChange={onSortChange}
            />,
        );
        const sortTabs = screen.getByRole('tablist', { name: 'Sort order' });
        expect(sortTabs.classList.contains('tabs--compact')).toBe(true);
        expect(screen.getByRole('tab', { name: 'A–Z' }).getAttribute('aria-selected')).toBe('true');
        await user.click(screen.getByRole('tab', { name: 'Newest' }));
        expect(onSortChange).toHaveBeenCalledWith('Newest');
    });
});
