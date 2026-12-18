/**
 * @file test_foldStatePersists.test.tsx
 * @description Checks that the folded panels on the Image Processing screen stay folded after
 * the window refreshes, and that storage which throws leaves every panel open.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ connected: true, activeJobs: [] }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({
        selectedTarget: 'M 81', pendingTarget: 'M 81', setPendingTarget: () => undefined,
        setSelectedTarget: () => undefined, reloadKey: 0, framesReloadKey: 0, forceReload: () => undefined,
        invalidate: () => undefined, commonName: '', catalogId: '',
    }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: new Set() }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({
        items: [{ id: 'M 81', value: 'M 81', label: 'M 81' }],
        filterPanel: {}, filterText: '', setFilterText: () => undefined, isLoading: false, isLocalTarget: true,
    }),
}));
vi.mock('../../common/radioList/TargetListFilterPanel', () => ({ TargetListFilterPanel: () => null }));
vi.mock('../../common/fitsViewer/FitsViewerManager', () => ({ FitsViewerManager: () => <div /> }));
vi.mock('../fileBrowser/FileBrowser', () => ({ FileBrowser: () => <div />, FileBrowserToolbar: () => <div /> }));
vi.mock('../../common/components/SwitchDisplayButton', () => ({ SwitchDisplayButton: () => <span /> }));
vi.mock('../../common/components/AddTargetModal', () => ({ AddTargetModal: () => null }));
vi.mock('../../common/components/FitsHeaderModal', () => ({ FitsHeaderModal: () => null }));
vi.mock('../components/StackedImagePanel', () => ({ StackedImagePanel: () => <div /> }));
vi.mock('../imageDetailsManager/ImageDetailsManager', () => ({ ImageDetailsManager: () => <div /> }));

vi.mock('../../common/radioList/RadioListManager', () => ({ RadioListManager: () => <div /> }));

import { ImageProcessingDisplay } from '../ImageProcessingDisplay';


/** Renders the screen with a fresh query cache, like a window that just loaded. */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ImageProcessingDisplay />
        </QueryClientProvider>
    );
}

describe('Image Processing fold state', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'target:get_frames_grouped') return [];
            if (method === 'calibration:query') return { darks: [], biases: [], flats: [] };
            return null;
        });
        localStorage.clear();
        vi.restoreAllMocks();
    });

    it('keeps folded panels folded after a refresh', async () => {
        const first = renderDisplay();
        await userEvent.click(await screen.findByRole('button', { name: 'Image Controls', expanded: true }));
        await userEvent.click(screen.getByRole('button', { name: 'Frame Analysis', expanded: true }));
        await userEvent.click(screen.getByRole('button', { name: 'File Browser', expanded: true }));
        first.unmount();

        renderDisplay();
        expect(await screen.findByRole('button', { name: 'Frame Analysis', expanded: false })).toBeTruthy();
        expect(screen.getByRole('button', { name: /^File Browser, \d+ frames$/ })).toBeTruthy();
        // Image Controls was folded too; it stays folded once the column opens again.
        await userEvent.click(screen.getByRole('button', { name: 'Frame Analysis', expanded: false }));
        expect(screen.getByRole('button', { name: 'Image Controls', expanded: false })).toBeTruthy();
    });

    it('opens every panel when storage throws', async () => {
        vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
        renderDisplay();
        expect(await screen.findByRole('button', { name: 'Frame Analysis', expanded: true })).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Image Controls', expanded: true })).toBeTruthy();
        expect(screen.getByRole('button', { name: 'File Browser', expanded: true })).toBeTruthy();
        // Folding still works for this session even though nothing can be saved.
        await userEvent.click(screen.getByRole('button', { name: 'Image Controls', expanded: true }));
        expect(screen.getByRole('button', { name: 'Image Controls', expanded: false })).toBeTruthy();
    });

    it('folds Frame Analysis and Image Controls together and opens both again', async () => {
        renderDisplay();
        const hide = await screen.findByRole('button', { name: 'Frame Analysis', expanded: true });
        expect(hide.getAttribute('aria-expanded')).toBe('true');
        expect(screen.getByRole('button', { name: 'Image Controls', expanded: true })).toBeTruthy();
        await userEvent.click(hide);
        const show = screen.getByRole('button', { name: 'Frame Analysis', expanded: false });
        expect(show.getAttribute('aria-expanded')).toBe('false');
        // Image Controls goes with the column: neither its panel nor a tab for it is left.
        expect(screen.queryByRole('button', { name: 'Image Controls', expanded: true })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Image Controls', expanded: false })).toBeNull();
        await userEvent.click(show);
        expect(screen.getByRole('button', { name: 'Frame Analysis', expanded: true })).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Image Controls', expanded: true })).toBeTruthy();
    });
});
