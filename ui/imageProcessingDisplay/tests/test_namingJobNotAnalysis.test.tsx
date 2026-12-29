/**
 * @file test_namingJobNotAnalysis.test.tsx
 * @description A stack's star-naming job is recorded as an `analysis` job. Image Processing must
 * show the busy state, so the button turns into Cancel and cancels it, but must not end as an
 * Analyze Target run: no result fetch and no "Analysis failed" when it ends.
 * A real Analyze Target run that ends without a result still shows its error.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { announceJobEnded } from '../../common/services/imaging/followJob';
import { useAnalysisJob } from '../hooks/useAnalysisJob';
import { cancelAnalysis } from '../../common/services/imaging/processingService';

const fetchAnalysisResultsMock = vi.fn();
let mockActiveJobs: unknown[] = [];

vi.mock('../../common/services/imaging/processingService', () => ({
    analyzeTarget: vi.fn(),
    cancelAnalysis: vi.fn(async () => ({ cancelled: true, reason: null })),
    fetchAnalysisResults: (...args: unknown[]) => fetchAnalysisResultsMock(...args),
}));
vi.mock('../../common/services/imaging/stackReviewService', () => ({ fetchJob: vi.fn(async () => null) }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));
vi.mock('../../common/utils/reportError', () => ({ reportError: vi.fn() }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: mockActiveJobs }),
}));

const namingJob = {
    id: 'job-naming', target_id: 'NGC 7331', job_type: 'analysis', status: 'running',
    kind: 'stack_naming',
};
const analysisJob = {
    id: 'job-analysis', target_id: 'NGC 7331', job_type: 'analysis', status: 'running',
    kind: null,
};

describe('analysis jobs in Image Processing', () => {
    beforeEach(() => {
        fetchAnalysisResultsMock.mockReset();
        fetchAnalysisResultsMock.mockResolvedValue(null);
        mockActiveJobs = [];
    });

    /** The naming job shows the busy state, cancels by target, and does not end as a failed analysis. */
    it('shows a star-naming job as busy, cancels it, and ignores its end', async () => {
        const onLog = vi.fn();
        mockActiveJobs = [namingJob];
        const { result, rerender } = renderHook(() => useAnalysisJob('NGC 7331', true, onLog));
        await waitFor(() => expect(fetchAnalysisResultsMock).toHaveBeenCalledTimes(1));
        expect(result.current.isAnalyzing).toBe(true);
        await result.current.cancelAnalysisJob();
        expect(cancelAnalysis).toHaveBeenCalledWith('NGC 7331');
        mockActiveJobs = [];
        rerender();
        act(() => announceJobEnded({ ...namingJob, status: 'completed' } as never));
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(fetchAnalysisResultsMock).toHaveBeenCalledTimes(1);
        expect(onLog).not.toHaveBeenCalled();
        expect(result.current.isAnalyzing).toBe(false);
    });

    /** A real analysis run that ends without a result still logs its error. */
    it('still reports an analysis run that ends without a result', async () => {
        const onLog = vi.fn();
        mockActiveJobs = [analysisJob];
        const { result } = renderHook(() => useAnalysisJob('NGC 7331', true, onLog));
        await waitFor(() => expect(result.current.isAnalyzing).toBe(true));
        act(() => announceJobEnded({ ...analysisJob, status: 'failed' } as never));
        expect(result.current.isAnalyzing).toBe(false);
        await waitFor(() => expect(onLog).toHaveBeenCalledWith(expect.stringContaining('ERROR: Analysis failed')));
    });
});
