/**
 * @file test_guidingPlots.test.tsx
 * @description Tests of the guiding plots: right ascension drawn as Ekos draws it, a gap across a pause, local
 * time, an SNR axis from zero and the compass letters.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const plotted = vi.hoisted(() => ({ trends: {} as any, target: {} as any }));
vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({
    TimeSeriesPlot: (props: unknown) => { plotted.trends = props; return null; },
}));
vi.mock('../../common/components/plotting/ScatterPlot', () => ({
    ScatterPlot: (props: unknown) => { plotted.target = props; return null; },
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: () => Promise.resolve([]) }));

import { GuidingTargetPlot, GuidingTrendsPlot } from '../panels/GuidingStatusPanel';

/** Builds one stored sample. */
const sample = (time: number) => ({ time, dra: 1.5, ddec: -0.5, pulse_ra: -200, pulse_dec: 100, snr: 57.3 });

/** Two readings, a pause of a minute, and two more. */
const history = [sample(100), sample(102), sample(162), sample(164)];

/** Gives the values of one line of the trend plot. */
const lineValues = (name: string) => plotted.trends.data.find((line: { name: string }) => line.name === name).values;

describe('Guiding Trends plot', () => {
    it('draws right ascension west up, with a gap across the pause', () => {
        render(<QueryClientProvider client={new QueryClient()}><GuidingTrendsPlot history={history} /></QueryClientProvider>);
        expect(lineValues('dRA')).toEqual([-1.5, -1.5, null, -1.5, -1.5]);
        expect(lineValues('dDEC')).toEqual([-0.5, -0.5, null, -0.5, -0.5]);
        expect(lineValues('Corr RA (s)')).toEqual([0.2, 0.2, null, 0.2, 0.2]);
        expect(plotted.trends.localTime).toBe(true);
        expect(plotted.trends.y2Range).toEqual([0, 60]);
        for (const letter of ['N', 'S', 'W', 'E']) expect(screen.getByText(letter)).toBeTruthy();
    });
});

describe('Guiding target plot', () => {
    it('keeps the stored values on a reversed axis, which puts west on the right as Ekos does', () => {
        render(<GuidingTargetPlot history={history} />);
        expect(plotted.target.data[0].x[0]).toBe(1.5);
        expect(plotted.target.xRange).toEqual([5, -5]);
        expect(screen.getByText('S E')).toBeTruthy();
    });

    it('draws rings at 1, 1.5 and 2 limits and grows the axes to hold them', () => {
        render(<GuidingTargetPlot history={history} limitArcsec={4} />);
        expect(plotted.target.rings.map((ring: { radius: number }) => ring.radius)).toEqual([4, 6, 8]);
        expect(plotted.target.xRange).toEqual([8, -8]);
    });
});
