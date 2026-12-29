/**
 * @fileoverview Tests for the stacking job log: starting a new job must not replay the
 * previous job's log, a late line from a stopped stream is ignored, and picking a job from
 * the history still shows that job's log.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { emitToast } from '../../common/utils/emitToast';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStackingJob } from '../hooks/useStackingJob';
import { cancelProcessing, fetchJobs } from '../../common/services/imaging/processingService';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

type LineHandler = (line: string) => void;
const streams: { job_id: string; push: LineHandler; cancel: ReturnType<typeof vi.fn> }[] = [];
let resolveStart: (value: { job_id: string }) => void = () => undefined;

const oldJob = { id: 'old', job_type: 'stacking', status: 'completed' };
const olderJob = { id: 'older', job_type: 'stacking', status: 'completed' };

vi.mock('../../common/services/imaging/processingService', () => ({
    processTarget: vi.fn(() => new Promise((resolve) => { resolveStart = resolve; })),
    cancelProcessing: vi.fn(),
    fetchAllProcesses: vi.fn(),
    fetchJobs: vi.fn(async () => [oldJob, olderJob]),
    fetchJobLogTail: vi.fn(async (jobId: string) => [`${jobId} line`]),
    streamJobLog: vi.fn(async (jobId: string, onChunk: LineHandler) => {
        // Like the real service, the old job replays its stored lines at once.
        onChunk(`${jobId} replay`);
        const cancel = vi.fn();
        streams.push({ job_id: jobId, push: onChunk, cancel });
        return cancel;
    }),
    openSiril: vi.fn(),
}));
vi.mock('../../common/services/targetService', () => ({ requestFrameStatsGrouped: vi.fn(async () => []) }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));
vi.mock('../../common/utils/reportError', () => ({ reportError: vi.fn() }));
// One shared function, as in the app: a new one per render would rerun the hook's effects.
const invalidateStable = vi.fn();
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({ framesReloadKey: 0, invalidate: invalidateStable }),
}));
const activeJobsRef = { current: [] as unknown[] };
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: activeJobsRef.current }),
}));

describe('useStackingJob log', () => {
    beforeEach(() => {
        streams.length = 0;
        activeJobsRef.current = [];
    });

    /** A new job starts with an empty log; the old job's lines never appear. */
    it('does not replay the previous job when a new job starts', async () => {
        const { result } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(result.current.activeJobId).toBe('old'));
        await waitFor(() => expect(result.current.logLines).toEqual(['old line']));

        const seen: string[][] = [];
        let startPromise: Promise<void> = Promise.resolve();
        act(() => { startPromise = result.current.startProcessing(); });
        seen.push(result.current.logLines);
        expect(result.current.activeJobId).toBeNull();
        expect(streams).toHaveLength(0);

        await act(async () => { resolveStart({ job_id: 'new' }); await startPromise; });
        await waitFor(() => expect(result.current.activeJobId).toBe('new'));
        await waitFor(() => expect(streams.map((s) => s.job_id)).toEqual(['new']));
        seen.push(result.current.logLines);
        for (const lines of seen) expect(lines.join(' ')).not.toContain('old');
        expect(result.current.logLines).toEqual(['new replay']);
    });

    /** A line arriving from a stream that was already stopped is dropped. */
    it('ignores a late line from a cancelled stream', async () => {
        activeJobsRef.current = [{ id: 'old', target_id: 'M 81', job_type: 'stacking' }];
        const { result, rerender } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(streams.length).toBeGreaterThan(0));
        const first = streams[0];
        activeJobsRef.current = [{ id: 'new', target_id: 'M 81', job_type: 'stacking' }];
        rerender();
        await waitFor(() => expect(result.current.activeJobId).toBe('new'));
        await waitFor(() => expect(streams.some((s) => s.job_id === 'new')).toBe(true));
        expect(first.cancel).toHaveBeenCalled();
        act(() => first.push('old late line'));
        expect(result.current.logLines).not.toContain('old late line');
    });

    /** Choosing a job from the history shows that job's stored log. */
    it('shows the log of a job picked from the history', async () => {
        const { result } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(result.current.activeJobId).toBe('old'));
        act(() => result.current.onSelectJob(olderJob as never));
        await waitFor(() => expect(result.current.logLines).toEqual(['older line']));
        expect(result.current.activeJobId).toBe('older');
    });

    /** A job appearing in the app-wide active-jobs feed reloads the history and is exposed for pinning. */
    it('reloads the history when a job starts for the target', async () => {
        const { result, rerender } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(result.current.activeJobId).toBe('old'));
        const callsBefore = vi.mocked(fetchJobs).mock.calls.length;
        activeJobsRef.current = [{ id: 'fresh', target_id: 'M 81', job_type: 'analysis' }];
        rerender();
        await waitFor(() => expect(vi.mocked(fetchJobs).mock.calls.length).toBeGreaterThan(callsBefore));
        expect(result.current.targetActiveJobs.map((job) => job.id)).toEqual(['fresh']);
    });
});

describe('useStackingJob cancel', () => {
    /** A job that runs in another program stays on screen and the user is told why. */
    it('shows the reason when the job runs in another process', async () => {
        const reason = 'This job runs in another process (process 42). Stop it there.';
        vi.mocked(cancelProcessing).mockResolvedValueOnce({ status: 'other_process', message: reason });
        const { result } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(result.current.activeJobId).toBe('old'));
        await act(async () => { await result.current.cancelProcessingJob(); });
        expect(emitToast).toHaveBeenCalledWith(reason, 'warning', 'cancelProcessingJob');
    });

    /** A stacking job started elsewhere (another screen, a script, a tool) makes the button Cancel, and Cancel stops it. */
    it('is busy for a stacking job it did not start, and cancel targets the target', async () => {
        activeJobsRef.current = [{ id: 'external', target_id: 'M 81', job_type: 'stacking', status: 'running' }];
        vi.mocked(cancelProcessing).mockClear();
        vi.mocked(cancelProcessing).mockResolvedValueOnce({ status: 'cancelled', message: null });
        const { result } = renderHook(() => useStackingJob('M 81'), { wrapper: createQueryClientTestWrapper().wrapper });
        await waitFor(() => expect(result.current.isProcessing).toBe(true));
        await act(async () => { await result.current.cancelProcessingJob(); });
        // The backend cancels the target's running stacking job (processing:cancel).
        expect(cancelProcessing).toHaveBeenCalledWith('M 81');
    });
});
