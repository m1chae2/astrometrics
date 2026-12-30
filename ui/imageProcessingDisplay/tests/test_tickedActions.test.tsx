/**
 * @file test_tickedActions.test.tsx
 * @description Checks that the Delete button and Stack Frames get only the ticked frames the File Browser
 * still lists.
 */
import React, { useEffect } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../../common/services/targetService', () => ({
    fetchTargetFiles: async () => ({
        files: [
            { path: '/lib/a.fits', name: 'a.fits', camera: 'ZWO', focal_length_mm: 400, filter: 'L', date: '' },
            { path: '/lib/b.fits', name: 'b.fits', camera: 'ZWO', focal_length_mm: 800, filter: 'L', date: '' },
        ],
    }),
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: async () => null }));
vi.mock('../../common/context/TargetContext', () => ({ useTargetContext: () => ({ selectedTarget: 'M 31' }) }));
const startProcessingMock = vi.fn();
vi.mock('../context/ImageProcessingContext', () => ({
    useImageProcessingContext: () => ({ startProcessing: startProcessingMock, logLines: [] }),
}));
vi.mock('../hooks/useGroupedFrameStats', () => ({ useGroupedFrameStats: () => ({ groups: [] }) }));
vi.mock('../components/StackedImagePanel', () => ({ StackedImagePanel: () => null }));
vi.mock('../components/StarShapesSummary', () => ({ StarShapesSummary: () => null }));
vi.mock('../components/CalibrationLine', () => ({ CalibrationLine: () => null }));
vi.mock('../imageDetailsManager/ImageDetailsManager', () => ({
    ImageDetailsManager: (props: { onProcess?: () => void }) => <button onClick={props.onProcess}>Stack Frames</button>,
}));

import { FrameAnalysisPanel } from '../components/FrameAnalysisPanel';
import { FileBrowserToolbar } from '../fileBrowser/FileBrowser';
import { useTargetFilesLogic } from '../hooks/useTargetFilesLogic';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

/** The hook's latest answer, so a test can tick frames and change the optic. */
let files: ReturnType<typeof useTargetFilesLogic>;
const deleteMock = vi.fn();
const nothing = () => undefined;

/** The File Browser's toolbar and the Frame Analysis column, fed by the real hook. */
function Screen() {
    const shown = useTargetFilesLogic('M 31', 0);
    useEffect(() => { files = shown; });
    return (
        <>
            <FileBrowserToolbar files={shown.allFiles} searchTerm="" onSearchChange={nothing} selectedCamera="All"
                onCameraChange={nothing} checkedFiles={shown.checkedFiles} onDeleteFiles={deleteMock} />
            <FrameAnalysisPanel allFiles={shown.allFiles} filteredFiles={shown.filteredFiles}
                checkedFiles={shown.checkedFiles} handleSelectFile={nothing} handleAddImages={nothing}
                setIsAddModalOpen={nothing} selectedFile={null} onShowHeader={nothing} analysisCollapsed={false}
                setAnalysisCollapsed={nothing} controlsCollapsed={false} setControlsCollapsed={nothing} />
        </>
    );
}

describe('Delete and Stack Frames with a hidden ticked frame', () => {
    it('get only the frames still listed', async () => {
        render(<Screen />, { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(files.allFiles).toHaveLength(2));
        act(() => files.setSelectedOptic(''));
        act(() => files.toggleAllFiles());

        act(() => files.setSelectedOptic('800'));
        fireEvent.click(document.querySelector('.file-browser__delete-btn') as HTMLElement);
        fireEvent.click(screen.getByRole('button', { name: 'Stack Frames' }));

        expect(deleteMock).toHaveBeenCalledWith(['/lib/b.fits']);
        expect(startProcessingMock).toHaveBeenCalledWith(['/lib/b.fits']);
    });
});
