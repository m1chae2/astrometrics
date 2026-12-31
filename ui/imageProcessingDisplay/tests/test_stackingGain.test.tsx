/**
 * @file test_stackingGain.test.tsx
 * @description Tests of "Signal and exposure": the chart of a stack under its heading, a stack with a reason
 * or with nothing to show, and what the chart draws: the curve, the level line of the most possible, the two
 * marks and where their names go.
 */
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { StackingGainSection } from '../components/StackingGainSection';
import { buildGainLayout, buildGainTraces } from '../components/StackingGainPlot';
import type { StackingGain, StackingGainChart } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/plotting/BasePlot', () => ({
    BasePlot: (props: { layout: { annotations: { text: string }[] } }) => (
        <div data-testid="base-plot">{props.layout.annotations.map((note) => note.text).join('|')}</div>
    ),
}));

const PATH = '/stacks/M1_stack.fits';

/** A chart with a limit: today at 16 frames, the target at 22. */
const chart: StackingGainChart = {
    x_label: 'Frames stacked (300 s each)',
    y_label: 'Share of the most possible',
    y_suffix: '%',
    x_max: 40,
    most_possible: 100,
    most_possible_label: 'Most possible',
    curve_label: '',
    now_label: 'Now 83%',
    exposure_target_label: 'Target 86%',
    now: { frames: 16, signal_to_noise: 82.5 },
    exposure_target: { frames: 22, signal_to_noise: 85.9 },
    forecast: [{ frames: 1, signal_to_noise: 40 }, { frames: 16, signal_to_noise: 82.5 }, { frames: 40, signal_to_noise: 92 }],
};

/** A chart with no limit: the axis counts in today's stack. */
const open: StackingGainChart = {
    ...chart,
    y_label: 'Signal/noise (today = 1)',
    y_suffix: '',
    x_max: 136,
    most_possible: null,
    most_possible_label: '',
    curve_label: 'At best',
    now_label: 'Now',
    exposure_target_label: 'Target',
    now: { frames: 6, signal_to_noise: 1 },
    exposure_target: { frames: 118, signal_to_noise: 4.4 },
    forecast: [{ frames: 1, signal_to_noise: 0.4 }, { frames: 6, signal_to_noise: 1 }, { frames: 136, signal_to_noise: 4.8 }],
};

/** Where a name is written: the end of it that lies on its mark's line. */
const side = (layout: Record<string, any>, text: string): string =>
    layout.annotations.find((note: { text: string }) => note.text === text).xanchor;

/** Renders the block in a fresh client. */
const renderSection = (stackPath: string = PATH) => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <StackingGainSection targetId="M 1" stackPath={stackPath} />
    </QueryClientProvider>
);

/** An answer of the backend. */
const answer = (changes: Partial<StackingGain> = {}): StackingGain => ({
    target_id: 'M 1', stack_path: PATH, reason: '', chart, ...changes,
});

beforeEach(() => callBackendMock.mockReset());

describe('StackingGainSection', () => {
    it('shows only its heading and the chart of the stack on screen', async () => {
        callBackendMock.mockResolvedValue(answer());
        renderSection();
        expect(await screen.findByTestId('base-plot')).toBeInTheDocument();
        expect(screen.getByText('Signal and exposure')).toBeInTheDocument();
        expect(screen.getByTestId('stacking-gain').querySelector('p')).toBeNull();
        expect(screen.queryByRole('button')).toBeNull();
        expect(callBackendMock).toHaveBeenCalledWith(
            'processing:stacking_gain', { target_id: 'M 1', stack_path: PATH }, { silent: true });
    });

    it('gives the reason in one sentence when there is no chart', async () => {
        callBackendMock.mockResolvedValue(answer({ reason: 'The exposure time of this stack is not known.', chart: null }));
        renderSection();
        expect(await screen.findByText('The exposure time of this stack is not known.')).toBeInTheDocument();
        expect(screen.queryByTestId('base-plot')).toBeNull();
    });

    it('shows nothing for a color or spectral stack, or with no image stack', async () => {
        callBackendMock.mockResolvedValue(answer({ chart: null }));
        const { container } = renderSection();
        await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(1));
        expect(container).toBeEmptyDOMElement();
        expect(renderSection('').container).toBeEmptyDOMElement();
        expect(callBackendMock).toHaveBeenCalledTimes(1);
    });
});

describe('the chart', () => {
    it('draws one curve, the level of the most possible and the two marks, with no legend', () => {
        const traces = buildGainTraces(chart);
        expect(traces.map((trace) => trace.name)).toEqual([undefined, 'Now 83%', 'Target 86%']);
        const layout = buildGainLayout(chart);
        expect(layout.showlegend).toBe(false);
        expect(layout.hovermode).toBe(false);
        expect(layout.yaxis.ticksuffix).toBe('%');
        expect(layout.yaxis.range[1]).toBeCloseTo(114);
        expect(layout.shapes[0]).toMatchObject({ xref: 'paper', y0: 100, y1: 100 });
        expect(layout.annotations.map((note: { text: string }) => note.text))
            .toEqual(['Most possible', 'Now 83%', 'Target 86%']);
    });

    it('draws no level line without a limit, and says "At best" on the curve', () => {
        const layout = buildGainLayout(open);
        expect(layout.shapes).toHaveLength(2);
        expect(layout.yaxis.range[1]).toBeCloseTo(4.8 * 1.06);
        expect(layout.annotations.map((note: { text: string }) => note.text)).toEqual(['At best', 'Now', 'Target']);
    });

    it('writes the two names away from each other, however close the marks are', () => {
        const equal = buildGainLayout({ ...chart, exposure_target: { frames: 16, signal_to_noise: 82.5 } });
        expect([side(equal, 'Now 83%'), side(equal, 'Target 86%')]).toEqual(['right', 'left']);
        const passed = buildGainLayout({ ...chart, exposure_target: { frames: 13, signal_to_noise: 80 } });
        expect([side(passed, 'Now 83%'), side(passed, 'Target 86%')]).toEqual(['left', 'right']);
    });

    it('turns a name away from an edge it would be cut off at', () => {
        // Today is near the left edge and the target near the right one.
        const far = buildGainLayout(open);
        expect([side(far, 'Now'), side(far, 'Target')]).toEqual(['left', 'right']);
        // A passed target near the left edge is written to the right of its line.
        const early = buildGainLayout({ ...chart, exposure_target: { frames: 4, signal_to_noise: 60 } });
        expect(side(early, 'Target 86%')).toBe('left');
    });

    it('leaves out the target mark when there is none', () => {
        const bare = { ...chart, exposure_target: null };
        expect(buildGainTraces(bare)).toHaveLength(2);
        expect(buildGainLayout(bare).shapes).toHaveLength(2);
    });
});
