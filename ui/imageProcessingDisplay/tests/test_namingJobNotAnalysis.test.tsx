/**
 * @file test_namingJobNotAnalysis.test.tsx
 * @description A stack's star-naming job is recorded as an `analysis` job. Image Processing must
 * not treat it as an Analyze Target run: no busy state and no "Analysis failed" when it ends.
 * A real Analyze Target run that ends without a result still shows its error.
 */
import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAnalysisJob } from '../hooks/useAnalysisJob';

const fetchAnalysisResultsMock = vi.fn();
let mockActiveJobs: unknown[] = [];

vi.mock('../../common/services/imaging/processingService', () => ({
    analyzeTarget: vi.fn(),
    cancelAnalysis: vi.fn(),
    fetchAnalysisResults: (...args: unknown[]) => fetchAnalysisResultsMock(...args),
}));
vi.mock('../../common/services/imaging/stackReviewService', () => ({ fetchJob: vi.fn(async () => null) }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));
vi.mock('../../common/utils/reportError', () => ({ reportError: vi.fn() }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: mockActiveJobs }),
}));

const namingJob = {
    id: 'job-naming', targetId: 'NGC 7331', jobType: 'analysis', status: 'running',
    kind: 'stack_naming',
};
const analysisJob = {
    id: 'job-analysis', targetId: 'NGC 7331', jobType: 'analysis', status: 'running',
    kind: null,
};

describe('analysis jobs in Image Processing', () => {
    beforeEach(() => {
        fetchAnalysisResultsMock.mockReset();
        fetchAnalysisResultsMock.mockResolvedValue(null);
        mockActiveJobs = [];
    });

    /** The naming job neither makes the target busy nor ends as a failed analysis. */
    it('ignores a star-naming job from start to end', async () => {
        const onLog = vi.fn();
        mockActiveJobs = [namingJob];
        const { result, rerender } = renderHook(() => useAnalysisJob('NGC 7331', true, onLog));
        await waitFor(() => expect(fetchAnalysisResultsMock).toHaveBeenCalledTimes(1));
        expect(result.current.isAnalyzing).toBe(false);
        mockActiveJobs = [];
        rerender();
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(fetchAnalysisResultsMock).toHaveBeenCalledTimes(1);
        expect(onLog).not.toHaveBeenCalled();
        expect(result.current.isAnalyzing).toBe(false);
    });

    /** A real analysis run that ends without a result still logs its error. */
    it('still reports an analysis run that ends without a result', async () => {
        const onLog = vi.fn();
        mockActiveJobs = [analysisJob];
        const { result, rerender } = renderHook(() => useAnalysisJob('NGC 7331', true, onLog));
        await waitFor(() => expect(result.current.isAnalyzing).toBe(true));
        mockActiveJobs = [];
        rerender();
        await waitFor(() => expect(onLog).toHaveBeenCalledWith(expect.stringContaining('ERROR: Analysis failed')));
    });
});
