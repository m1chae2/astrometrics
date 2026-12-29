/**
 * @file test_stackFinishedAnnounce.test.tsx
 * @description A finished stacking job tells the viewers once, with the stack path; a failed job
 * tells nothing; a viewer showing the stack reads it again.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStackingJob } from '../hooks/useStackingJob';
import { useViewerState } from '../hooks/useViewerState';
import { announceJobEnded } from '../../common/services/imaging/followJob';
import { announceFinishedStack } from '../utils/announceFinishedStack';
import type { JobSummary, ProcessingJob } from '../../common/types/backendTypes';
import { on } from '../../common/utils/eventBus';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

const fetchJobMock = vi.fn();
const callBackendMock = vi.fn();
const fetchImageByPathMock = vi.fn();

vi.mock('../../common/services/imaging/stackReviewService', () => ({
    STACK_PICTURE_REMADE_EVENT: 'stackPictureRemade',
    fetchJob: (...args: unknown[]) => fetchJobMock(...args),
}));
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/services/imaging/imageService', () => ({
    fetchLightFrame: vi.fn(),
    fetchImageByPath: (...args: unknown[]) => fetchImageByPathMock(...args),
}));
vi.mock('../../common/services/imaging/processingService', () => ({
    processTarget: vi.fn(async () => ({ job_id: 'job-1' })),
    cancelProcessing: vi.fn(),
    fetchJobs: vi.fn(async () => []),
    fetchJobLogTail: vi.fn(async () => []),
    streamJobLog: vi.fn(async () => vi.fn()),
    openSiril: vi.fn(),
}));
// The announcement reads the target's stacks from its file list.
const fetchTargetFilesMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
    requestFrameStatsGrouped: vi.fn(async () => []),
    fetchTargetFiles: (...args: unknown[]) => fetchTargetFilesMock(...args),
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));
vi.mock('../../common/utils/reportError', () => ({ reportError: vi.fn() }));
const invalidateStable = vi.fn();
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({ framesReloadKey: 0, invalidate: invalidateStable }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [] }),
}));

const jobWith = (status: string, target = 'M 81') =>
    ({ id: 'job-1', target_id: target, job_type: 'stacking', status }) as unknown as JobSummary & ProcessingJob;

describe('a stacking job that ends', () => {
    let remade: unknown[];

    beforeEach(() => {
        remade = [];
        on('stackPictureRemade', (payload) => remade.push(payload));
        callBackendMock.mockReset();
        invalidateStable.mockReset();
        fetchTargetFilesMock.mockReset();
        fetchTargetFilesMock.mockResolvedValue({ stacks: [{ stacked_image: '/s/M_81_Stacked.fits' }] });
    });

    /** Whoever started the job. */
    it('makes the viewers read the stack again when the job completed', async () => {
        renderHook(() => useStackingJob('M 81', true, false), { wrapper: createQueryClientTestWrapper().wrapper });
        act(() => announceJobEnded(jobWith('completed')));
        await waitFor(() => expect(remade).toHaveLength(1));
        expect(remade[0]).toEqual({ targetId: 'M 81', stackPath: '/s/M_81_Stacked.fits' });
        expect(invalidateStable).toHaveBeenCalledWith('frames', ['M 81']);
    });

    /** Neither made a new stack of the target on screen. */
    it('does nothing for a failed job or another target', async () => {
        renderHook(() => useStackingJob('M 81', true, false), { wrapper: createQueryClientTestWrapper().wrapper });
        await act(async () => {
            announceJobEnded(jobWith('failed'));
            announceJobEnded(jobWith('completed', 'M 13'));
        });
        expect(remade).toHaveLength(0);
    });

    /** It can end before the app knows its id, so its record is read once. */
    it('leaves the busy state when the job it started is over already', async () => {
        fetchJobMock.mockResolvedValue({ ...jobWith('failed'), message: 'No frames.' });
        const { result } = renderHook(() => useStackingJob('M 81', true, false), { wrapper: createQueryClientTestWrapper().wrapper });
        await act(async () => { await result.current.startProcessing(); });
        await waitFor(() => expect(result.current.isProcessing).toBe(false));
        expect(result.current.processingError).toBe('No frames.');
    });
});

describe('a viewer showing the restacked file', () => {
    /** The announcement makes the viewer fetch the same path again. */
    it('reads the stack again when the job is announced', async () => {
        fetchTargetFilesMock.mockResolvedValue({ stacks: [{ stacked_image: '/s/M_81_Stacked.fits' }] });
        fetchJobMock.mockResolvedValue(jobWith('completed'));
        fetchImageByPathMock.mockResolvedValue({ image_data: 'data:image/jpeg;base64,AAAA', min: 0, max: 1 });
        const { result } = renderHook(() => useViewerState('M 81', [], '/s/M_81_Stacked.fits'));
        await waitFor(() => expect(result.current.imageUrl).toBe('data:image/jpeg;base64,AAAA'));
        fetchImageByPathMock.mockResolvedValue({ image_data: 'data:image/jpeg;base64,BBBB', min: 0, max: 1 });
        await act(async () => { await announceFinishedStack(jobWith('completed')); });
        await waitFor(() => expect(result.current.imageUrl).toBe('data:image/jpeg;base64,BBBB'));
    });
});
