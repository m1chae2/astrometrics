/**
 * @file test_stackingGain.test.tsx
 * @description Tests of "Do more frames help?": the sentence and chart of a stack, a stack with a reason
 * or with nothing to show, the Measure button's job from start to end, cancel and failure, and what the
 * chart draws.
 */
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { StackingGainSection } from '../components/StackingGainSection';
import { buildGainLayout, buildGainTraces } from '../components/StackingGainPlot';
import { announceJobEnded } from '../../common/services/imaging/followJob';
import type { StackingGain, StackingGainChart } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();
// A plain function throws the failure, because vitest 5 fails a test whose mock returns a rejected promise.
const failure = { error: null as Error | null };
vi.mock('../../common/services/backendApi', () => ({
    callBackend: async (method: string, ...args: unknown[]) => {
        if (method === 'processing:measure_stacking_gain' && failure.error) throw failure.error;
        return callBackendMock(method, ...args);
    },
}));
vi.mock('../../common/components/plotting/BasePlot', () => ({
    BasePlot: (props: { data: Array<{ name?: string }> }) => (
        <div data-testid="base-plot">{props.data.map((trace) => trace.name).join('|')}</div>
    ),
}));

const PATH = '/stacks/M31_stack.fits';

/** A chart with every line: today at 94 frames, worth it at 146. */
const chart: StackingGainChart = {
    x_label: 'Frames stacked (120 s each)',
    y_label: 'Signal/noise (today = 1)',
    x_max: 235,
    ideal_label: 'Ideal: all noise averages away',
    forecast_label: 'Forecast',
    measured_label: 'Measured',
    now_label: 'Now',
    worth_it_label: 'Worth it',
    now: { frames: 94, signal_to_noise: 1 },
    worth_it: { frames: 146, signal_to_noise: 1.14 },
    ideal: [{ frames: 0, signal_to_noise: 0 }, { frames: 235, signal_to_noise: 1.98 }],
    forecast: [{ frames: 94, signal_to_noise: 1 }, { frames: 235, signal_to_noise: 1.27 }],
    measured: [{ frames: 47, signal_to_noise: 0.76 }, { frames: 94, signal_to_noise: 1, error: 0.03 }],
};

/** An answer of the backend. */
const answer = (changes: Partial<StackingGain> = {}): StackingGain => ({
    target_id: 'M 31',
    stack_path: PATH,
    sentence: 'One more hour makes faint stars 9% clearer. About 1.5 h more is worth it.',
    chart: { ...chart, measured: [] },
    can_measure: true,
    running_job_id: null,
    notes: [],
    ...changes,
});

/** A job's record, as the job history read gives it. */
const jobRecord = (status: string, message: string | null = null) => ({
    id: 'j1', target_id: 'M 31', job_type: 'diagnostics', status, message, progress_done: 0, progress_total: 100,
});

/** Answers the gain read with `gains` in turn, the last one again and again, and the job read as running. */
function answerWith(...gains: StackingGain[]) {
    let read = 0;
    callBackendMock.mockImplementation(async (method: string) => {
        if (method === 'processing:stacking_gain') return gains[Math.min(read++, gains.length - 1)];
        if (method === 'processing:measure_stacking_gain') return { status: 'running', job_id: 'j1', result: null };
        if (method === 'jobs:query') return { detail: 'full', job: jobRecord('running') };
        return { status: 'cancelled', message: null };
    });
}

/** Renders the block in a fresh client. */
const renderSection = (stackPath: string = PATH) => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <StackingGainSection targetId="M 31" stackPath={stackPath} />
    </QueryClientProvider>
);

/** How many times a method was called. */
const count = (method: string) => callBackendMock.mock.calls.filter((call) => call[0] === method).length;

beforeEach(() => {
    callBackendMock.mockReset();
    failure.error = null;
});

describe('StackingGainSection', () => {
    it('shows the sentence above the chart of the stack on screen', async () => {
        answerWith(answer());
        renderSection();
        expect(await screen.findByText(/About 1.5 h more is worth it/)).toBeInTheDocument();
        expect(screen.getByTestId('base-plot')).toBeInTheDocument();
        expect(callBackendMock).toHaveBeenCalledWith(
            'processing:stacking_gain', { target_id: 'M 31', stack_path: PATH }, { silent: true });
        expect(screen.getByRole('button', { name: 'Measure' })).toBeInTheDocument();
    });

    it('says below the chart when the measurement shows less than the forecast', async () => {
        const less = 'The measurement shows less gain from more frames than the forecast.';
        answerWith(answer({ chart, can_measure: false, measured_sentence: less }));
        renderSection();
        expect(await screen.findByText(less)).toBeInTheDocument();
        expect(screen.getByTestId('base-plot').compareDocumentPosition(screen.getByText(less)))
            .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });

    it('gives the reason in one sentence when there is no chart', async () => {
        answerWith(answer({ sentence: 'The exposure time of this stack is not known.', chart: null, can_measure: false }));
        renderSection();
        expect(await screen.findByText('The exposure time of this stack is not known.')).toBeInTheDocument();
        expect(screen.queryByTestId('base-plot')).toBeNull();
        expect(screen.queryByRole('button')).toBeNull();
    });

    it('shows nothing for a color or spectral stack, or with no image stack', async () => {
        answerWith(answer({ sentence: '', chart: null, can_measure: false }));
        const { container } = renderSection();
        await waitFor(() => expect(count('processing:stacking_gain')).toBe(1));
        expect(container).toBeEmptyDOMElement();
        expect(renderSection('').container).toBeEmptyDOMElement();
        expect(count('processing:stacking_gain')).toBe(1);
    });

    it('follows the measurement to its end and then reads the curve', async () => {
        answerWith(answer(), answer({ running_job_id: 'j1', can_measure: false }), answer({ chart, can_measure: false }));
        renderSection();
        fireEvent.click(await screen.findByRole('button', { name: 'Measure' }));
        expect(await screen.findByRole('button', { name: 'Measuring…' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
        expect(callBackendMock).toHaveBeenCalledWith(
            'processing:measure_stacking_gain', { target_id: 'M 31', stack_path: PATH }, { silent: true });

        act(() => announceJobEnded(jobRecord('completed') as never));

        await waitFor(() => expect(screen.queryByRole('button', { name: 'Measuring…' })).toBeNull());
        expect(await screen.findByTestId('base-plot')).toHaveTextContent('Measured');
        expect(screen.queryByRole('button', { name: 'Measure' })).toBeNull();
        expect(screen.queryByRole('alert')).toBeNull();
    });

    it('cancels only the measurement of this job', async () => {
        answerWith(answer({ running_job_id: 'j1', can_measure: false }));
        renderSection();
        fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
            'processing:cancel', { target_id: 'M 31', job_id: 'j1' }));
    });

    it('says why a measurement failed', async () => {
        answerWith(answer({ running_job_id: 'j1', can_measure: false }), answer());
        renderSection();
        await screen.findByRole('button', { name: 'Cancel' });
        act(() => announceJobEnded(jobRecord('failed', 'Too little to measure in this field.') as never));
        expect((await screen.findByRole('alert')).textContent).toContain('Too little to measure in this field.');
    });

    it('says why a measurement could not start', async () => {
        answerWith(answer());
        failure.error = new Error('This stack cannot be measured.');
        renderSection();
        fireEvent.click(await screen.findByRole('button', { name: 'Measure' }));
        expect((await screen.findByRole('alert')).textContent).toContain('This stack cannot be measured.');
    });
});

describe('the chart', () => {
    it('draws the ideal, forecast and measured lines and the two marks', () => {
        const traces = buildGainTraces(chart);
        expect(traces.map((trace) => trace.name)).toEqual(
            ['Ideal: all noise averages away', 'Forecast', 'Measured', 'Now', 'Worth it']);
        // The ideal line is named on the chart, so the legend holds only the other two lines.
        expect(traces.filter((trace) => trace.showlegend !== false).map((trace) => trace.name))
            .toEqual(['Forecast', 'Measured']);
        expect(traces[2].error_y?.array).toEqual([0, 0.03]);
        const layout = buildGainLayout(chart);
        expect(layout.annotations.map((note: { text: string }) => note.text))
            .toEqual(['Ideal: all noise averages away', 'Now', 'Worth it']);
        expect(layout.hovermode).toBe(false);
    });

    it('writes "Worth it" left of its line near the right edge, so it is not cut off', () => {
        const near = buildGainLayout({ ...chart, worth_it: { frames: 220, signal_to_noise: 1.2 } });
        const far = buildGainLayout(chart);
        const side = (layout: Record<string, any>) =>
            layout.annotations.find((note: { text: string }) => note.text === 'Worth it').xanchor;
        expect([side(near), side(far)]).toEqual(['right', 'left']);
    });

    it('writes the two names away from each other when the point is already passed', () => {
        const side = (layout: Record<string, any>, text: string) =>
            layout.annotations.find((note: { text: string }) => note.text === text).xanchor;
        const passed = buildGainLayout({ ...chart, worth_it: { frames: 70, signal_to_noise: 0.9 } });
        expect([side(passed, 'Worth it'), side(passed, 'Now')]).toEqual(['right', 'left']);
        // Near the left edge "Worth it" is written to the right of its line, so it is not cut off.
        const early = buildGainLayout({ ...chart, worth_it: { frames: 20, signal_to_noise: 0.5 } });
        expect(side(early, 'Worth it')).toBe('left');
    });

    it('leaves out the marks and lines the backend did not send', () => {
        const bare = { ...chart, worth_it: null, ideal: [], measured: [] };
        expect(buildGainTraces(bare).map((trace) => trace.name)).toEqual(['Forecast', 'Now']);
        expect(buildGainLayout(bare).shapes).toHaveLength(1);
    });
});
