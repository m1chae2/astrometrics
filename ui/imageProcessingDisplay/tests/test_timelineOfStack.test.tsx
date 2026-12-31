/**
 * @file test_timelineOfStack.test.tsx
 * @description The frame status timeline shows the pictures of the stack chosen at the top, and it and the
 * File Browser's Status column give each picture the same status. The backend names each stack's pictures
 * with the statuses, so choosing another stack reads nothing new. A target with no stack shows every picture.
 */
import React from 'react';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FrameAnalysisPanel } from '../components/FrameAnalysisPanel';
import { useTargetFilesLogic } from '../hooks/useTargetFilesLogic';
import { buildFrameStatusLookup } from '../../common/utils/frameStatus';
import type { FrameStatus, FrameStatusReport, ListedStack, LiveFrameChecks } from '../../common/types/backendTypes';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: async (...args: unknown[]) => callBackendMock(...args),
}));
const filesMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({ fetchTargetFiles: async () => filesMock() }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({ selectedTarget: 'M 1', reloadKey: 0, invalidate: vi.fn() }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => ({ activeJobs: [] }) }));
vi.mock('../context/ImageProcessingContext', () => ({ useImageProcessingContext: () => ({ logLines: [] }) }));
vi.mock('../hooks/useGroupedFrameStats', () => ({ useGroupedFrameStats: () => ({ groups: [], isLoading: false }) }));
vi.mock('../components/StackedImagePanel', () => ({ StackedImagePanel: () => null }));
vi.mock('../components/StackingGainSection', () => ({ StackingGainSection: () => null }));
vi.mock('../../common/components/plotting/BasePlot', () => ({ BasePlot: () => <div data-testid="base-plot" /> }));

/** Makes pictures of one night in one state. */
const pictures = (stem: string, count: number, state: string, hour: number): FrameStatus[] =>
    Array.from({ length: count }, (_, index) => ({
        path: `/lib/${stem}${index}.fits`, name: `${stem}${index}.fits`, state, kind: state === 'set_aside' ? 'clouded' : null,
        date: `2026-11-25 0${hour}:${String(index).padStart(2, '0')}:00`, reason: '',
    }));

/** Says what one stack made of each of some pictures. */
const madeOf = (frames: FrameStatus[]) => Object.fromEntries(
    frames.map((frame) => [frame.path, { state: frame.state, reason: '' }]),
);

const L = pictures('l', 3, 'included', 1);
const CLOUD = pictures('cloud', 1, 'set_aside', 1);
const R = pictures('r', 2, 'included', 2);
const N = pictures('n', 4, 'included', 3);

/** Every picture of the target: two cameras and two filters. The mixed stack left one picture out. */
const REPORT: FrameStatusReport & LiveFrameChecks = {
    stacked_at: 1,
    frames: [...L, ...CLOUD, ...R, ...N],
    stack_pictures: {
        '/s/L.fits': madeOf([...L, ...CLOUD]),
        '/s/R.fits': madeOf(R),
        '/s/N.fits': madeOf(N),
        '/s/mixed.fits': { ...madeOf(L), '/lib/l0.fits': { state: 'left_out', reason: 'it could not be lined up' } },
    },
};

/** Makes one listed stack, made on a day of November. */
const stack = (path: string, camera: string, filter: string, day: number): ListedStack => ({
    configuration_key: camera, configuration_id: camera, camera, focal_length_mm: 405, filter, stacked_image: path,
    created_at: `2026-11-${day}T03:00:00+00:00`,
} as ListedStack);

const STACKS = [
    stack('/s/L.fits', 'ZWO', 'Luminance', 28), stack('/s/R.fits', 'ZWO', 'R', 27),
    stack('/s/N.fits', 'Nikon', 'None', 26), stack('/s/mixed.fits', 'ZWO', 'Luminance', 25),
];

/** Draws the Frame Analysis column with one stack chosen. */
function panel(currentStack: ListedStack | null) {
    const nothing = () => undefined;
    return (
        <FrameAnalysisPanel allFiles={[]} filteredFiles={[]} checkedFiles={new Set()} stacks={STACKS}
            currentStack={currentStack} frameReport={REPORT}
            frameStatuses={buildFrameStatusLookup(REPORT, currentStack?.stacked_image)}
            handleSelectFile={nothing} handleAddImages={nothing} setIsAddModalOpen={nothing} selectedFile={null}
            analysisCollapsed={false} setAnalysisCollapsed={nothing} controlsCollapsed={true}
            setControlsCollapsed={nothing} />
    );
}

/** The count line above the timeline. */
const countLine = () => screen.getByTestId('star-shape-count').textContent;

beforeEach(() => {
    filesMock.mockReset().mockReturnValue({ files: [], stacks: STACKS });
    callBackendMock.mockReset().mockImplementation(async (method: string) => (
        method === 'target:get_frame_statuses' ? REPORT : null
    ));
});

describe('the timeline of the chosen stack', () => {
    it('counts the pictures of that stack and follows a change of stack', () => {
        const { rerender } = render(panel(STACKS[0]), { wrapper: createQueryClientTestWrapper().wrapper });
        expect(countLine()).toBe('4 frames: 3 included, 1 set aside (1 cloud)');

        rerender(panel(STACKS[1]));
        expect(countLine()).toBe('2 frames: 2 included');

        rerender(panel(STACKS[2]));
        expect(countLine()).toBe('4 frames: 4 included');

        rerender(panel(STACKS[3]));
        expect(countLine()).toBe('3 frames: 2 included, 1 left out');
    });

    it('shows every picture for a target with no stack', () => {
        render(panel(null), { wrapper: createQueryClientTestWrapper().wrapper });

        expect(countLine()).toBe('10 frames: 9 included, 1 set aside (1 cloud)');
    });
});

describe('the File Browser statuses', () => {
    it('are those the chosen stack gives its pictures', async () => {
        const { result } = renderHook(() => useTargetFilesLogic('M 1', 0), { wrapper: createQueryClientTestWrapper().wrapper });
        const label = (name: string) => result.current.frameStatuses.get(`/lib/${name}.fits`)?.label;
        await waitFor(() => expect(label('l0')).toBe('Included'));
        await waitFor(() => expect(result.current.stacks).toHaveLength(4));

        act(() => result.current.setChosenStackPath('/s/mixed.fits'));
        expect(label('l0')).toBe('Left out');
        expect(label('n0')).toBe('Included');

        act(() => result.current.setChosenStackPath('/s/L.fits'));
        expect(label('l0')).toBe('Included');
    });
});
