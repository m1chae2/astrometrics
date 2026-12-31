/**
 * @file test_luminanceFirst.test.tsx
 * @description Luminance comes before spectra: Stack Frames sends the chosen frames as they are, the
 * job list names both jobs in order, and the busy state lasts until the spectra job ends.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStackingJob } from '../hooks/useStackingJob';
import { jobStepsSubtitle } from '../utils/jobSubtitle';
import { announceJobEnded } from '../../common/services/imaging/followJob';
import type { JobSummary, ProcessingJob } from '../../common/types/backendTypes';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
const emitToastMock = vi.fn();
vi.mock('../../common/utils/emitToast', () => ({ emitToast: (...args: unknown[]) => emitToastMock(...args) }));
vi.mock('../../common/utils/reportError', () => ({ reportError: vi.fn() }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({ selectedTarget: 'M 42', reloadKey: 0, invalidate: vi.fn() }),
}));
// One array, as the app keeps it: a new one on each render would count as news.
const running = vi.hoisted(() => ({ activeJobs: [] as unknown[] }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => running,
}));
vi.mock('../../common/services/targetService', () => ({
    fetchTargetFiles: vi.fn(async () => ({ stacks: [] })),
}));

beforeEach(() => {
    callBackendMock.mockReset();
    emitToastMock.mockReset();
});

describe('the job list', () => {
    it('names both jobs and their order, and what went wrong', () => {
        const job = (input_metrics: Record<string, unknown>) =>
            jobStepsSubtitle({ job_type: 'stacking', status: 'completed', input_metrics });

        expect(job({ stack_kinds: ['imaging'], order_note: 'before the spectra' }))
            .toBe('Luminance, before the spectra');
        expect(job({ stack_kinds: ['spectral'], order_note: 'after the Luminance stack' }))
            .toBe('Spectral, after the Luminance stack');
        expect(job({
            stack_kinds: ['spectral'], order_note: 'after the Luminance stack',
            outcome_note: 'The Luminance could not be solved.',
        })).toBe('Spectral, after the Luminance stack. The Luminance could not be solved.');
    });
});

describe('two stacking jobs in order', () => {
    const ended = (id: string, extra: Record<string, unknown> = {}) =>
        ({ id, target_id: 'M 42', job_type: 'stacking', status: 'completed', ...extra }) as unknown as
            JobSummary & ProcessingJob;

    it('stays busy until the spectra job ends, and says what the user must know', async () => {
        callBackendMock.mockImplementation(async (method: string) => {
            if (method === 'processing:stack') return { status: 'started', job_id: 'lum', spectra_job_id: 'spec' };
            return { jobs: [] };
        });
        const { result } = renderHook(() => useStackingJob('M 42', false, false),
            { wrapper: createQueryClientTestWrapper().wrapper });
        await act(async () => { await result.current.startProcessing(['/l/a.fits']); });

        await act(async () => { announceJobEnded(ended('lum')); });
        expect(result.current.isProcessing).toBe(true);

        const warning = 'The Luminance could not be solved. The spectra used their own star positions.';
        await act(async () => { announceJobEnded(ended('spec', { output_metrics: { user_warning: warning } })); });

        await waitFor(() => expect(result.current.isProcessing).toBe(false));
        expect(emitToastMock).toHaveBeenCalledWith(warning, 'warning', 'stackingJob');
    });
});
