/**
 * @file test_stackOverlayStars.test.tsx
 * @description Checks what Image Processing draws on a stack with the Astrometry switch on: every named star
 * the backend sends (not only the stars with photometry), the ones with photometry flagged, the count line
 * "N named stars, M with photometry" in the button's tooltip, and no call to the star list that used to hit
 * the 500-row cap. A click on a star opens it in the Astronomy Manager.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ connected: true, activeJobs: [] }),
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: () => undefined }));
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
/** The props the viewer was last given. */
let viewerProps: Record<string, unknown> = {};
vi.mock('../../common/fitsViewer/FitsViewerManager', () => ({
    FitsViewerManager: (props: Record<string, unknown>) => { viewerProps = props; return <div />; },
}));
vi.mock('../fileBrowser/FileBrowser', () => ({ FileBrowser: () => <div />, FileBrowserToolbar: () => <div /> }));
vi.mock('../../common/components/SwitchDisplayButton', () => ({ SwitchDisplayButton: () => <span /> }));
vi.mock('../../common/components/AddTargetModal', () => ({ AddTargetModal: () => null }));
vi.mock('../../common/components/FitsHeaderModal', () => ({ FitsHeaderModal: () => null }));
vi.mock('../components/StackedImagePanel', () => ({ StackedImagePanel: () => <div /> }));
vi.mock('../imageDetailsManager/ImageDetailsManager', () => ({ ImageDetailsManager: () => <div /> }));
const navigateMock = vi.fn(async (..._args: unknown[]) => ({ handledRemotely: true }));
vi.mock('../../common/utils/displayCoordinator', () => ({ navigateToElement: (...args: unknown[]) => navigateMock(...args) }));
vi.mock('../../common/radioList/RadioListManager', () => ({ RadioListManager: () => <div /> }));

import { ImageProcessingDisplay } from '../ImageProcessingDisplay';
import { postHandoff } from '../../common/utils/displayHandoffStore';
import type { AstrometryOverlayStar } from '../../common/services/astronomyService';

const STARS = [
    { id: 'd0', name: 'V* XY Peg', libraryId: 'Gaia DR3 1', hasPhotometry: true, matchKind: 'matched', x: 250, y: 100, referenceWidth: 1000, referenceHeight: 500 },
    { id: 'd1', name: 'HD 214181', libraryId: 'Gaia DR3 2', hasPhotometry: false, matchKind: 'matched', x: 300, y: 120, referenceWidth: 1000, referenceHeight: 500 },
];

/** Sets what the backend returns: the target's files and the stack's named stars. */
function answerBackend() {
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'target:get_files') {
            return {
                files: [], totalExposure: 70,
                stacks: [{ configurationKey: 'ZWO@405mm', stackedImage: '/stack/M81.fits', isSpectrum: false }],
            };
        }
        if (method === 'analysis:get_stack_identification') {
            return {
                running: false, jobId: null, progress: null, message: null, error: null,
                identification: { stars: STARS, namedCount: 2, photometryCount: 1, notes: [] },
            };
        }
        if (method === 'target:get_frames_grouped') return [];
        if (method === 'images:convert_fits' || method === 'images:get_fits_file') return new Promise(() => undefined);
        if (method === 'calibration:query') return { darks: [], biases: [], flats: [] };
        return null;
    });
}

describe('Image Processing stack overlay', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        navigateMock.mockClear();
        localStorage.clear();
        viewerProps = {};
        answerBackend();
    });

    it('draws every named star with photometry flagged, and writes the count line', async () => {
        postHandoff('Image Processing', 'targetSelected', { targetId: 'M 81', enableAstrometry: true });
        render(
            <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
                <ImageProcessingDisplay />
            </QueryClientProvider>
        );
        await waitFor(() => expect((viewerProps.overlayStars as AstrometryOverlayStar[] | undefined)?.length).toBe(2));
        const drawn = viewerProps.overlayStars as AstrometryOverlayStar[];
        expect(drawn.map((star) => [star.name, star.hasPhotometry])).toEqual([['V* XY Peg', true], ['HD 214181', false]]);
        const button = await screen.findByRole('button', { name: 'Astrometry' });
        expect(button.getAttribute('title')).toContain('2 named stars, 1 with photometry');
        expect(callBackendMock).not.toHaveBeenCalledWith('astronomy:list', expect.anything());
        // A star without photometry opens its star card in the Astronomy Manager just like the others.
        act(() => (viewerProps.onStarClick as (star: AstrometryOverlayStar) => void)(drawn[1]));
        expect(navigateMock).toHaveBeenCalledWith(expect.objectContaining({
            targetDisplay: 'Astronomy Manager', payload: { starId: 'Gaia DR3 2', targetId: 'M 81' },
        }));
    });
});
