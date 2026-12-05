/**
 * @file test_stackChoice.test.tsx
 * @description Checks the stack chooser in Image Processing. The chooser lists every stack of the target
 * (images and spectra), each keyed by the path of its stacked file, so two filters on one setup never
 * collide. The screen opens on the newest stack of the default configuration, else the newest stack of
 * all. Analyze Target passes the chosen stack's path to the backend. Picking a stack also sets the File
 * Browser's camera and optic filters to that stack's once; the person can change them afterwards, and
 * that does not change the chosen stack.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import type { ListedStack } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/services/targetService', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    fetchTargetFrameHeader: vi.fn(async () => null),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ connected: true, activeJobs: [] }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({
        selectedTarget: 'M 27', pendingTarget: 'M 27', setPendingTarget: () => undefined,
        setSelectedTarget: () => undefined, reloadKey: 0, framesReloadKey: 0, forceReload: () => undefined,
        invalidate: () => undefined, commonName: '', catalogId: '',
    }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: new Set() }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({
        items: [{ id: 'M 27', value: 'M 27', label: 'M 27' }],
        filterPanel: {}, filterText: '', setFilterText: () => undefined, isLoading: false, isLocalTarget: true,
    }),
}));
vi.mock('../../common/radioList/TargetListFilterPanel', () => ({ TargetListFilterPanel: () => null }));
vi.mock('../../common/fitsViewer/FitsViewerManager', () => ({ FitsViewerManager: () => <div /> }));
/** The props the File Browser toolbar was last drawn with, so a test can change its filters. */
interface ToolbarProps {
    selectedCamera: string;
    onCameraChange: (camera: string) => void;
    selectedOptic?: string;
    onOpticChange?: (optic: string) => void;
}
const toolbar: { props: ToolbarProps | null } = { props: null };
vi.mock('../fileBrowser/FileBrowser', () => ({
    FileBrowser: (props: { selectedFile: string | null }) => (
        <span data-testid="selected">{props.selectedFile ?? 'none'}</span>
    ),
    FileBrowserToolbar: (props: ToolbarProps) => {
        toolbar.props = props;
        return (
            <div>
                <span data-testid="camera-filter">{props.selectedCamera}</span>
                <span data-testid="optic-filter">{props.selectedOptic ?? ''}</span>
            </div>
        );
    },
}));
vi.mock('../../common/components/SwitchDisplayButton', () => ({ SwitchDisplayButton: () => <span /> }));
vi.mock('../../common/components/AddTargetModal', () => ({ AddTargetModal: () => null }));
vi.mock('../../common/components/FitsHeaderModal', () => ({ FitsHeaderModal: () => null }));
vi.mock('../components/BrightObjectRow', () => ({ BrightObjectRow: () => <div data-testid="bright-object" /> }));
vi.mock('../components/DepthGoalRow', () => ({ DepthGoalRow: () => <div /> }));
vi.mock('../components/StackSummaryPanel', () => ({
    StackSummaryPanel: (props: { stackPath?: string | null }) => (
        <div data-testid="stack-summary">{props.stackPath}</div>
    ),
}));
vi.mock('../imageDetailsManager/ImageDetailsManager', () => ({
    ImageDetailsManager: (props: {
        analysisSelectionInput?: { stackPath: string | null };
        onAnalyze?: () => void;
        onAnalyzeStage?: (stage: string) => void;
    }) => (
        <div>
            <span data-testid="analysis-stack">{props.analysisSelectionInput?.stackPath ?? 'none'}</span>
            <button onClick={() => props.onAnalyze?.()}>Analyze</button>
            <button onClick={() => props.onAnalyzeStage?.('spectroscopy')}>Spectroscopy</button>
        </div>
    ),
}));
vi.mock('../../common/radioList/RadioListManager', () => ({ RadioListManager: () => <div /> }));

import { ImageProcessingDisplay } from '../ImageProcessingDisplay';
import { StackedImagePanel } from '../components/StackedImagePanel';
import { chooseDefaultStack, matchCameraName, stackChoiceLabel } from '../utils/stackChoices';

const ZWO_L = '/stacks/M 27/ZWO_405/M_27_L_Stacked.fits';
const ZWO_R = '/stacks/M 27/ZWO_405/M_27_R_Stacked.fits';
const ZWO_SPECTRUM = '/stacks/M 27/ZWO_405/M_27_SPEC_Stacked.fits';
const NIKON_300 = '/stacks/M 27/nikon_300/M_27_RGB_Stacked.fits';

/** One ZWO stack of the default configuration. */
const zwoStack = (filter: string, stackedImage: string, createdAt: string, isSpectrum = false): ListedStack => ({
    configurationKey: 'ZWO ASI 533MM Pro@405mm', configurationId: 'zwo-405', camera: 'ZWO ASI 533MM Pro',
    focalLengthMm: 405, filter, framesStacked: 90, stackedImage, isSpectrum, createdAt, isDefaultConfiguration: true,
});

/** The ZWO stacks: a luminance, a red (newer, same setup) and a spectrum. */
const ZWO_STACKS: ListedStack[] = [
    zwoStack('Red', ZWO_R, '2026-12-01T00:00:00+00:00'),
    zwoStack('Luminance', ZWO_L, '2026-11-30T00:00:00+00:00'),
    zwoStack('Star Analyzer 200', ZWO_SPECTRUM, '2026-11-20T00:00:00+00:00', true),
];

/** The Nikon stack, the newest of all, made with a configuration that is not the default. */
const NIKON_STACK: ListedStack = {
    configurationKey: 'Nikon DSLR DSC D5300@300mm', configurationId: 'nikon-300', camera: 'Nikon DSLR DSC D5300',
    focalLengthMm: 300, filter: 'None', framesStacked: 40, stackedImage: NIKON_300, isSpectrum: false,
    createdAt: '2026-12-02T00:00:00+00:00', isDefaultConfiguration: false,
};

/** Every stack of M 27, newest first, as the backend lists them. */
const ALL_STACKS: ListedStack[] = [NIKON_STACK, ...ZWO_STACKS];

/**
 * Makes some frames of one camera and focal length for the file list.
 *
 * @param camera The camera name as the frames spell it.
 * @param focalLengthMm The focal length of the frames.
 * @param count How many frames to make.
 * @returns The frames.
 */
function framesOf(camera: string, focalLengthMm: number, count: number) {
    return Array.from({ length: count }, (_, index) => ({
        path: `/frames/${camera}/${focalLengthMm}/light_${index}.fits`, name: `light_${index}.fits`,
        camera, focalLengthMm,
    }));
}

/** M 27's frames: the ZWO through two optics, and the Nikon (spelled its own way) through two lenses. */
const FRAMES = [
    ...framesOf('ZWO ASI533MM Pro', 405, 6), ...framesOf('ZWO ASI533MM Pro', 300, 2),
    ...framesOf('Nikon D5300', 300, 3), ...framesOf('Nikon D5300', 135, 5),
];

/** Sets what the backend returns for the target's files. */
function answerFiles(stacks: ListedStack[], files: unknown[] = []) {
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'target:get_files') return { files, totalExposure: 70, stacks };
        if (method === 'calibration:query') return { darks: [], biases: [], flats: [] };
        if (method === 'target:get_frames_grouped') return [];
        if (method === 'analysis:analyze_image') return { jobId: 'job-1' };
        return null;
    });
}

/** Renders the display with a fresh query cache. */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ImageProcessingDisplay />
        </QueryClientProvider>
    );
}

describe('stack chooser names', () => {
    it('names a stack by camera, focal length and filter', () => {
        expect(stackChoiceLabel(ZWO_STACKS[1])).toBe('ZWO ASI 533MM Pro 405 mm · Luminance');
        expect(stackChoiceLabel(ZWO_STACKS[2])).toBe('ZWO ASI 533MM Pro 405 mm · Star Analyzer 200');
    });

    it('leaves the filter out for a camera with no filter wheel', () => {
        expect(stackChoiceLabel(NIKON_STACK)).toBe('Nikon DSLR DSC D5300 300 mm');
    });
});

describe('chooseDefaultStack', () => {
    it('takes the newest stack of the default configuration, not the newest of all', () => {
        expect(chooseDefaultStack(ALL_STACKS)?.stackedImage).toBe(ZWO_R);
    });

    it('takes the newest stack of all when the default configuration has none', () => {
        const noDefault = ALL_STACKS.map((stack) => ({ ...stack, isDefaultConfiguration: false }));
        expect(chooseDefaultStack(noDefault)?.stackedImage).toBe(NIKON_300);
    });

    it('treats a stack with no time as the oldest, and gives none for a target with no stack', () => {
        const noTimes = [{ ...ZWO_STACKS[1], createdAt: null }, { ...ZWO_STACKS[0] }];
        expect(chooseDefaultStack(noTimes)?.stackedImage).toBe(ZWO_R);
        expect(chooseDefaultStack([])).toBeNull();
    });
});

describe('StackedImagePanel stack chooser', () => {
    it('is hidden when the target has one stack', () => {
        render(<StackedImagePanel stack={ZWO_STACKS[0]} targetId="M 27" onView={() => {}}
            stacks={[ZWO_STACKS[0]]} onChooseStack={() => {}} />);
        expect(screen.queryByTestId('stack-choice-row')).toBeNull();
    });

    it('lists every stack, two filters of one setup included, and reports the path picked', async () => {
        const onChoose = vi.fn();
        render(<StackedImagePanel stack={ZWO_STACKS[0]} targetId="M 27" onView={() => {}}
            stacks={ALL_STACKS} onChooseStack={onChoose} />);
        await userEvent.click(screen.getByRole('button', { name: /Stack to show/ }));
        const menu = within(screen.getByRole('group', { name: 'Stack to show' }));
        expect(menu.getAllByRole('button').map((option) => option.textContent)).toEqual([
            'Nikon DSLR DSC D5300 300 mm40 frames',
            'ZWO ASI 533MM Pro 405 mm · Red90 frames',
            'ZWO ASI 533MM Pro 405 mm · Luminance90 frames',
            'ZWO ASI 533MM Pro 405 mm · Star Analyzer 20090 frames',
        ]);
        await userEvent.click(menu.getByRole('button', { name: /Luminance/ }));
        expect(onChoose).toHaveBeenCalledWith(ZWO_L);
    });

    it('shows a spectrum as the Spectral Stack and an image as the Final Stack', () => {
        const { rerender } = render(<StackedImagePanel stack={ZWO_STACKS[0]} targetId="M 27" onView={() => {}}
            stacks={ALL_STACKS} onChooseStack={() => {}} />);
        expect(screen.getByText('Final Stack:')).toBeTruthy();
        expect(screen.queryByText('Spectral Stack:')).toBeNull();
        rerender(<StackedImagePanel stack={ZWO_STACKS[2]} targetId="M 27" onView={() => {}}
            stacks={ALL_STACKS} onChooseStack={() => {}} />);
        expect(screen.getByText('Spectral Stack:')).toBeTruthy();
        expect(screen.queryByText('Final Stack:')).toBeNull();
    });
});

describe('Image Processing stack choice', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        localStorage.clear();
    });

    it('opens the only stack and shows no chooser for a target with one stack', async () => {
        answerFiles([ZWO_STACKS[1]]);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_L));
        expect(screen.queryByTestId('stack-choice-row')).toBeNull();
    });

    it('opens on the newest stack of the default configuration, not the newest of all', async () => {
        answerFiles(ALL_STACKS);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        expect(screen.getByTestId('analysis-stack').textContent).toBe(ZWO_R);
        expect(screen.getByRole('button', { name: 'Stack to show: ZWO ASI 533MM Pro 405 mm · Red' })).toBeTruthy();
    });

    it('opens on the newest stack of all when the default configuration has none', async () => {
        answerFiles([NIKON_STACK]);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(NIKON_300));
    });

    it('shows the chosen stack, and the analysis uses it', async () => {
        answerFiles(ALL_STACKS);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        // The Nikon stack is the newest image stack, so the red stack is "another one".
        expect(screen.getByTestId('other-stack-note')).toBeTruthy();

        await pickStack(/Nikon DSLR DSC D5300 300 mm/);
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(NIKON_300));
        expect(screen.getByTestId('analysis-stack').textContent).toBe(NIKON_300);
        expect(screen.getByTestId('stack-summary').textContent).toBe(NIKON_300);

        await pickStack(/Luminance/);
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_L));
        expect(screen.getByTestId('analysis-stack').textContent).toBe(ZWO_L);
        // The summary is the chosen stack's, even when it is not the newest image stack.
        expect(screen.getByTestId('stack-summary').textContent).toBe(ZWO_L);
        expect(screen.getByTestId('other-stack-note')).toBeTruthy();
        // The file list was read once; choosing a stack asks the backend for nothing new.
        expect(callBackendMock.mock.calls.filter(([method]) => method === 'target:get_files')).toHaveLength(1);
    });

    it('passes the chosen stack as stack_path when Analyze Target runs', async () => {
        answerFiles(ALL_STACKS);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        await userEvent.click(screen.getByRole('button', { name: 'Analyze' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'analysis:analyze_image', expect.objectContaining({ target_id: 'M 27', image_files: [ZWO_R], stack_path: ZWO_R }),
        ));

        await pickStack(/Luminance/);
        await waitFor(() => expect(screen.getByTestId('analysis-stack').textContent).toBe(ZWO_L));
        callBackendMock.mockClear();
        await userEvent.click(screen.getByRole('button', { name: 'Analyze' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'analysis:analyze_image', expect.objectContaining({ stack_path: ZWO_L }),
        ));
    });

    it('offers spectroscopy only on a spectrum stack, and names that stack', async () => {
        answerFiles(ALL_STACKS);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        // An image stack is chosen, so the spectroscopy stage sends nothing.
        await userEvent.click(screen.getByRole('button', { name: 'Spectroscopy' }));
        expect(callBackendMock.mock.calls.filter(([method]) => method === 'analysis:analyze_image')).toHaveLength(0);

        await pickStack(/Star Analyzer 200/);
        await waitFor(() => expect(screen.getByTestId('analysis-stack').textContent).toBe(ZWO_SPECTRUM));
        await userEvent.click(screen.getByRole('button', { name: 'Spectroscopy' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'analysis:analyze_image',
            expect.objectContaining({ stack_path: ZWO_SPECTRUM, stages: ['spectroscopy'], filter_name: 'SPEC' }),
        ));
    });
});

/**
 * Picks one stack in the stack chooser.
 *
 * @param name The text of the stack's entry.
 */
async function pickStack(name: RegExp) {
    await userEvent.click(screen.getByRole('button', { name: /Stack to show/ }));
    await userEvent.click(within(screen.getByRole('group', { name: 'Stack to show' })).getByRole('button', { name }));
}

describe('Image Processing stack choice sets the File Browser filters', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
        localStorage.clear();
        toolbar.props = null;
    });

    it('leaves the filters at their defaults when the target opens', async () => {
        answerFiles(ALL_STACKS, FRAMES);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        expect(screen.getByTestId('camera-filter').textContent).toBe('All');
    });

    it('sets the camera and optic filters to the picked stack, matching a differently spelled camera', async () => {
        answerFiles(ALL_STACKS, FRAMES);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));

        await pickStack(/Nikon DSLR DSC D5300 300 mm/);
        await waitFor(() => expect(screen.getByTestId('camera-filter').textContent).toBe('Nikon D5300'));
        // 300 mm is not the Nikon's default optic (135 mm has more frames), so it was set by the pick.
        expect(screen.getByTestId('optic-filter').textContent).toBe('300');

        // Picking a ZWO stack sets the filters to its camera and lens.
        await pickStack(/Luminance/);
        await waitFor(() => expect(screen.getByTestId('camera-filter').textContent).toBe('ZWO ASI533MM Pro'));
        expect(screen.getByTestId('optic-filter').textContent).toBe('405');
    });

    it('lets the person change a filter afterwards, and that does not change the picked stack', async () => {
        answerFiles(ALL_STACKS, FRAMES);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_R));
        await pickStack(/Nikon DSLR DSC D5300 300 mm/);
        await waitFor(() => expect(screen.getByTestId('optic-filter').textContent).toBe('300'));

        act(() => toolbar.props?.onOpticChange?.('135'));
        await waitFor(() => expect(screen.getByTestId('optic-filter').textContent).toBe('135'));
        act(() => toolbar.props?.onCameraChange('ZWO ASI533MM Pro'));
        await waitFor(() => expect(screen.getByTestId('camera-filter').textContent).toBe('ZWO ASI533MM Pro'));

        // The filters stay where the person put them, and the Nikon stack stays picked and shown.
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(screen.getByTestId('camera-filter').textContent).toBe('ZWO ASI533MM Pro');
        expect(screen.getByTestId('selected').textContent).toBe(NIKON_300);
        expect(screen.getByRole('button', { name: 'Stack to show: Nikon DSLR DSC D5300 300 mm' })).toBeTruthy();
    });

    it('leaves the camera filter alone when no File Browser camera matches the stack', async () => {
        const unknownCamera: ListedStack = {
            ...NIKON_STACK, configurationKey: 'Canon EOS Ra@300mm', camera: 'Canon EOS Ra', framesStacked: 12,
        };
        answerFiles([unknownCamera, ZWO_STACKS[1]], FRAMES);
        renderDisplay();
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(ZWO_L));
        act(() => toolbar.props?.onCameraChange('Nikon D5300'));
        await waitFor(() => expect(screen.getByTestId('camera-filter').textContent).toBe('Nikon D5300'));

        await pickStack(/Canon EOS Ra 300 mm/);
        await waitFor(() => expect(screen.getByTestId('selected').textContent).toBe(NIKON_300));
        expect(screen.getByTestId('camera-filter').textContent).toBe('Nikon D5300');
    });
});

describe('matchCameraName', () => {
    it('matches the same camera spelled differently, and gives no match when unsure', () => {
        const names = ['ZWO ASI533MM Pro', 'Nikon D5300', 'ZWO ASI120MC-S'];
        expect(matchCameraName('ZWO ASI 533MM Pro', names)).toBe('ZWO ASI533MM Pro');
        expect(matchCameraName('Nikon DSLR DSC D5300', names)).toBe('Nikon D5300');
        expect(matchCameraName('Canon EOS Ra', names)).toBeNull();
        // "ZWO" fits two cameras, so it matches neither.
        expect(matchCameraName('ZWO', names)).toBeNull();
    });
});
