/**
 * @fileoverview Tests for the stack details: the list with the day and the caller's buttons, the
 * caller's rows and the total exposure, the table of exposure groups with their calibration, the backend's names of what is wrong
 * (only when there are any), a stack with no saved summary, and the loading and error states.
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { StackSummaryPanel } from '../components/StackSummaryPanel';
import { Button } from '../../common/components/Button';
import { BackendError } from '../../common/services/backendError';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));

/** One calibration cell as the backend sends it. */
const fits = (count: number, near = false) => ({ count, near });

const summary = {
    target_id: 'Aldebaran', kind: 'spectral', stack_path: '/stacks/A.fits',
    made_at: '2026-11-24T19:17:44+00:00', frames_submitted: 82, frames_stacked: 40, job_id: 'job-stack-1',
    group_rows: [
        { exposure_s: 0.20000000000000004, frames_used: 0, frames_given: 21, darks: fits(60), flats: fits(30), bias: fits(60) },
        { exposure_s: 2, frames_used: 0, frames_given: 20, darks: fits(0), flats: fits(30, true), bias: fits(60) },
        { exposure_s: 2, frames_used: 40, frames_given: 40, darks: fits(30), flats: fits(30), bias: fits(60) },
    ],
};

/**
 * Answers the summary read.
 * @param answer The summary, or an error to throw.
 */
function answerWith(answer: unknown) {
    callBackendMock.mockImplementation(async () => {
        if (answer instanceof Error) throw answer;
        return answer;
    });
}

/** Renders the panel inside a fresh query client, with a button, a chooser row and a row of its own. */
function renderPanel(exposureS: number | null = 4800) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <StackSummaryPanel targetId="Aldebaran" stackPath="/stacks/A.fits" kind="spectral" exposureS={exposureS}
                actions={<Button size="small">View</Button>}>
                <dt>Rotation</dt>
                <dd>12.0 deg</dd>
            </StackSummaryPanel>
        </QueryClientProvider>
    );
}

/** The grid's rows, each as "label: value". */
const grid = (container: HTMLElement) => Array.from(container.querySelectorAll('dt'))
    .map((term) => `${term.textContent}: ${term.nextElementSibling?.textContent}`);

/** The table's rows, each as its cells joined by " | ". */
const rows = (container: HTMLElement) => Array.from(container.querySelectorAll('tbody tr'))
    .map((row) => Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent).join(' | '));

describe('StackSummaryPanel', () => {
    beforeEach(() => {
        callBackendMock.mockReset();
    });

    it('lists the day first, then the caller\'s rows and the exposure, then a row for each group', async () => {
        answerWith(summary);
        const { container } = renderPanel();
        await screen.findByText('Nov 24, 2026');
        expect(grid(container)).toEqual(['Stacked: Nov 24, 2026View', 'Rotation: 12.0 deg', 'Exposure: 1 h 20 min']);
        expect(Array.from(container.querySelectorAll('thead th')).map((cell) => cell.textContent))
            .toEqual(['Exposure', 'Frames used', 'Darks', 'Flats', 'Bias']);
        expect(rows(container)).toEqual([
            '0.2 s | 0 of 21 | 60 | 30 | 60',
            '2 s | 0 of 20 | None | 30 | 60',
            '2 s | 40 of 40 | 30 | 30 | 60',
        ]);
        expect(screen.queryByText('Frames')).toBeNull();
        expect(callBackendMock).toHaveBeenCalledTimes(1);
    });

    it('mutes a group with nothing in the stack, and marks calibration that is missing or only near', async () => {
        answerWith(summary);
        const { container } = renderPanel();
        await screen.findByText('Nov 24, 2026');
        const texts = (selector: string) => Array.from(container.querySelectorAll(selector)).map((cell) => cell.textContent);
        expect(texts('td.data-table__muted')).toEqual(['0 of 21', '0 of 20']);
        expect(texts('td.data-table__warning')).toEqual(['None', '30']);
    });

    it('shows one group too, and writes what is not known as a dash', async () => {
        answerWith({ ...summary, group_rows: [{ exposure_s: null, frames_used: 21, frames_given: null, darks: null, flats: null, bias: null }] });
        const { container } = renderPanel(null);
        await screen.findByText('Nov 24, 2026');
        expect(rows(container)).toEqual(['— | 21 | — | — | —']);
    });

    it('names each thing that is wrong under Warnings, with the symbol apart from the words', async () => {
        answerWith({ ...summary, warnings: ['Flats too dim', 'Edges cut off'] });
        const { container } = renderPanel();
        await screen.findByText('Warnings');
        const items = Array.from(container.querySelectorAll('.warning-list li'));
        expect(items.map((item) => item.textContent)).toEqual(['⚠︎Flats too dim', '⚠︎Edges cut off']);
        const symbols = container.querySelectorAll('.warning-list__symbol');
        expect(symbols).toHaveLength(2);
        expect(symbols[0].getAttribute('aria-hidden')).toBe('true');
    });

    it.each([[[]], [undefined]])('has no Warnings heading when the warnings are %j', async (warnings) => {
        answerWith({ ...summary, warnings });
        renderPanel();
        await screen.findByText('Nov 24, 2026');
        expect(screen.queryByText('Warnings')).toBeNull();
    });

    it('shows the buttons, the exposure and no day or table for a stack with no saved summary', async () => {
        answerWith(new BackendError({ code: 'not_found', message: 'no summary' }));
        const { container } = renderPanel(2820);
        await screen.findByText('47 min');
        expect(grid(container)).toEqual(['Stacked: —View', 'Rotation: 12.0 deg', 'Exposure: 47 min']);
        expect(container.querySelector('table')).toBeNull();
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('shows loading, then an error for other failures', async () => {
        answerWith(new Error('down'));
        renderPanel();
        expect(screen.getByRole('button', { name: 'View' })).toBeTruthy();
        expect(screen.getByText('Loading the spectral stack summary')).toBeTruthy();
        const alert = await screen.findByRole('alert');
        expect(alert.textContent).toContain('Could not load');
    });
});
