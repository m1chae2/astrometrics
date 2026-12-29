/**
 * @file test_jobSubtitle.test.tsx
 * @description Tests for the Recent Jobs subtitle helper and for the card that shows it.
 */
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { JobHistoryList } from '../components/JobHistoryList';
import { jobStepsSubtitle } from '../utils/jobSubtitle';

vi.mock('../../common/services/imaging/processingService', () => ({ fetchJobs: vi.fn() }));

/** Builds an analysis job with the given recorded steps. */
const analysis = (steps: object, status = 'completed') => ({
    job_type: 'analysis', status, input_metrics: { steps },
});

describe('jobStepsSubtitle', () => {
    /** Stages that ran together join with a plus sign. */
    it('joins the stages that ran', () => {
        expect(jobStepsSubtitle(analysis({
            requested: ['astrometry', 'photometry'], run: ['astrometry', 'photometry'], finished: true,
        }))).toBe('Astrometry + Photometry');
    });

    /** A single stage. */
    it('names a single stage', () => {
        expect(jobStepsSubtitle(analysis({ requested: ['spectroscopy'], run: ['spectroscopy'], finished: true })))
            .toBe('Spectroscopy');
    });

    /** While the job runs, the requested steps show. */
    it('shows the requested steps while running', () => {
        expect(jobStepsSubtitle(analysis({ requested: ['photometry', 'spectroscopy'] }, 'running')))
            .toBe('Photometry + Spectroscopy');
    });

    /** A skipped stage gets a short note only when the reason is short. */
    it('shows a short skip reason and drops a long one', () => {
        expect(jobStepsSubtitle(analysis({
            requested: ['photometry'], run: [], skipped: { photometry: 'needs astrometry: no stack' }, finished: true,
        }))).toBe('Photometry (skipped: needs astrometry)');
        expect(jobStepsSubtitle(analysis({
            requested: ['spectroscopy'], run: [], finished: true,
            skipped: {
                spectroscopy: 'needs astrometry: its result is missing; run processing.astrometry.run(stack) first',
            },
        }))).toBe('Spectroscopy (skipped: needs astrometry)');
        expect(jobStepsSubtitle(analysis({
            requested: ['photometry'], run: [],
            skipped: { photometry: 'the target has no imaging stack to solve at all' }, finished: true,
        }))).toBe('Photometry (skipped)');
    });

    /** Stacking jobs name the stack kind. */
    it('names the stack kind', () => {
        expect(jobStepsSubtitle({ job_type: 'stacking', status: 'completed', input_metrics: { stackKinds: ['imaging'] } }))
            .toBe('Luminance');
        expect(jobStepsSubtitle({ job_type: 'stacking', status: 'running', input_metrics: { stackKinds: ['imaging', 'spectral'] } }))
            .toBe('Luminance + Spectral');
    });

    /** Old jobs and failed jobs keep their message. */
    it('returns null for old jobs and failed jobs', () => {
        expect(jobStepsSubtitle({ job_type: 'analysis', status: 'completed', input_metrics: {} })).toBeNull();
        expect(jobStepsSubtitle({ job_type: 'analysis', status: 'completed', input_metrics: null })).toBeNull();
        expect(jobStepsSubtitle(analysis({ requested: ['photometry'] }, 'failed'))).toBeNull();
    });
});

describe('JobHistoryList subtitle', () => {
    const now = new Date(2026, 10, 5, 22, 0);
    const base = { target_id: 'M 31', created_at: '2026-11-05T20:00:00' };

    /** A running job shows its requested steps; a finished one shows the steps run. */
    it('draws the steps while running and after, and the message for old jobs', () => {
        const running = { ...base, id: 'r', job_type: 'analysis', status: 'running',
            message: 'Working', input_metrics: { steps: { requested: ['astrometry', 'photometry'] } } };
        const done = { ...base, id: 'd', job_type: 'analysis', status: 'completed', message: 'Ran spectroscopy.',
            input_metrics: { steps: { requested: ['spectroscopy'], run: ['spectroscopy'], finished: true } } };
        const old = { ...base, id: 'o', job_type: 'analysis', status: 'completed', message: 'Ran photometry.' };
        const failed = { ...base, id: 'f', job_type: 'analysis', status: 'failed', message: 'Boom',
            input_metrics: { steps: { requested: ['photometry'] } } };
        render(<JobHistoryList targetId="M 31" now={now} jobs={[running, done, old, failed] as never} />);
        expect(screen.getByText('Astrometry + Photometry')).toBeTruthy();
        expect(screen.getByText('Spectroscopy')).toBeTruthy();
        expect(screen.getByText('Ran photometry')).toBeTruthy();
        expect(screen.getByText('Boom')).toBeTruthy();
        expect(screen.queryByText('Working')).toBeNull();
    });
});
