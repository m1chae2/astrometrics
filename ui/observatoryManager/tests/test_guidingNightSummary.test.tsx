/**
 * @file test_guidingNightSummary.test.tsx
 * @description Tests of the Guiding Trends panel with a night chosen at the top of the view:
 * Live shows the plot, a night shows its chart, a night with no
 * guiding says so, and the panel no longer has a picker of its own.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, fireEvent } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({ TimeSeriesPlot: () => <div>live plot</div> }));
vi.mock('../../common/components/plotting/ScatterPlot', () => ({ ScatterPlot: () => <div>scatter</div> }));

import { GuidingTrendsPlot } from '../panels/GuidingStatusPanel';
import { ObservatoryNightContext, liveOnlyReasonForNight, LIVE_NIGHT_VALUE_OBJECT } from '../ObservatoryNightContext';

const liveSample = { time: 1, dra: 0.1, ddec: 0.2, snr: 30, rms_ra: 0.3, rms_dec: 0.3, pulse_ra: 0, pulse_dec: 0 };

/**
 * Renders the panel for Live or for one night.
 * @param nightId The night, or null for Live.
 * @return The render result.
 */
function renderPanel(nightId: string | null, history: unknown[] = [liveSample]) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const value = nightId === null
        ? LIVE_NIGHT_VALUE_OBJECT
        : { isLive: false, nightId, nightDate: nightId, night: null, liveOnlyReason: liveOnlyReasonForNight(nightId) };
    return render(
        <QueryClientProvider client={client}>
            <ObservatoryNightContext.Provider value={value}>
                <GuidingTrendsPlot history={history as never[]} />
            </ObservatoryNightContext.Provider>
        </QueryClientProvider>,
    );
}

/**
 * Makes the backend answer how the equipment did on a night.
 * @param night What the answer holds beside the night's name, or null when nothing is recorded.
 */
function answerWith(night: Record<string, unknown> | null) {
    callBackendMock.mockImplementation((method: string) => {
        if (method === 'performance:get') return Promise.resolve(night && { night: '2026-11-04', ...night });
        return Promise.resolve(null);
    });
}

describe('Guiding Trends for a chosen night', () => {
    beforeEach(() => callBackendMock.mockReset());

    /** Live shows the plot and its controls, and the panel has no Night picker of its own. */
    it('shows the live plot on Live', () => {
        renderPanel(null);
        expect(screen.getByText('live plot')).toBeTruthy();
        expect(screen.getByText('History:')).toBeTruthy();
        expect(screen.queryByLabelText('Night:')).toBeNull();
        expect(callBackendMock).not.toHaveBeenCalled();
    });

    /** A night is read by id and drawn as bars in place of the plot, the worst run picked. */
    it('charts the chosen night and picks the worst run', async () => {
        const run = (id: string, at: string, total: number, level: string, extra = {}) => ({
            id, started_at: at, ended_at: null, guiding_rms_total: total, guiding_level: level, written_by_ekos: true, ...extra,
        });
        answerWith({
            guiding_rms_total: 1.77, guiding_limit_arcsec: 1.91, guiding_lost_fraction: 0.002,
            guiding_runs: [
                run('a', '2026-11-05T02:00:00Z', 1.2, 'good', { target_id: 'M_27' }),
                run('b', '2026-11-05T03:00:00Z', 2.4, 'high', { altitude_deg: 55.4, pier_side: 'East' }),
            ],
        });
        const { container } = renderPanel('2026-11-04');
        expect(await screen.findByText('1.77″ of 1.91″, 0% lost')).toBeTruthy();
        expect(screen.getByText('Guiding, night of Nov 4')).toBeTruthy();
        expect(callBackendMock).toHaveBeenCalledWith('performance:get', { night: '2026-11-04' });
        const [first, second] = screen.getAllByRole('button', { name: /″$/ });
        expect(second.getAttribute('aria-pressed')).toBe('true');
        const picked = () => container.querySelector('.guiding-night__picked')?.textContent ?? '';
        expect(picked()).toContain('Target—Error2.40″Altitude55°Pier sideEast');
        expect(container.querySelectorAll('.guiding-night__bar--high')).toHaveLength(1);
        fireEvent.click(first);
        expect(picked()).toContain('TargetM 27Error1.20″Altitude—Pier side—');
        expect(screen.queryByText('live plot')).toBeNull();
    });

    /** A backend that sends no totals: the runs show, and nothing is set against the limit. */
    it('draws no limit and no comparison without the totals', async () => {
        answerWith({
            guiding_rms_arcsec: 0.9, guiding_limit_arcsec: 1.91,
            guiding_runs: [{ id: 'a', started_at: '2026-11-05T02:00:00Z', guiding_rms_arcsec: 0.9, written_by_ekos: true }],
        });
        const { container } = renderPanel('2026-11-04');
        expect(await screen.findByRole('button', { name: /—$/ })).toBeTruthy();
        expect(container.querySelector('.guiding-night__limit')).toBeNull();
        expect(screen.queryByText(/0\.90|1\.91/)).toBeNull();
    });

    /** A night without guiding says so, whether the backend knows the night or not. */
    it.each([null, { notes: ['Too few guide samples.'], guiding_runs: [] }])('says when the night has no guiding (%#)', async (night) => {
        answerWith(night);
        renderPanel('2026-11-02');
        expect(await screen.findByText('No guiding is recorded for this night.')).toBeTruthy();
    });

    /** With no live samples the panel shows the newest night that has guiding data. */
    it('shows the last night with guiding when there are no live samples', async () => {
        callBackendMock.mockImplementation((method: string) => {
            if (method === 'performance:query') {
                return Promise.resolve([
                    { night: '2026-11-05', guiding_runs: [] },
                    { night: '2026-11-04', guiding_runs: [{ id: 'a' }] },
                    { night: '2026-11-02', guiding_runs: [{ id: 'a' }] },
                ]);
            }
            if (method === 'performance:get') {
                return Promise.resolve({
                    night: '2026-11-04', guiding_rms_total: 0.7,
                    guiding_runs: [{ id: 'a', started_at: '2026-11-05T02:00:00Z', guiding_rms_total: 0.7 }],
                });
            }
            return Promise.resolve(null);
        });
        const view = renderPanel(null, []);
        expect(await screen.findByText('Guiding, night of Nov 4')).toBeTruthy();
        expect((await screen.findAllByText('0.70″')).length).toBeGreaterThan(0);
        expect(callBackendMock).toHaveBeenCalledWith('performance:get', { night: '2026-11-04' });
        expect(screen.queryByText('No guiding data yet. The trends appear once guiding starts.')).toBeNull();
        // Live samples arrive: back to the live plot.
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        view.rerender(
            <QueryClientProvider client={client}>
                <ObservatoryNightContext.Provider value={LIVE_NIGHT_VALUE_OBJECT}>
                    <GuidingTrendsPlot history={[liveSample as never]} />
                </ObservatoryNightContext.Provider>
            </QueryClientProvider>,
        );
        expect(await screen.findByText('live plot')).toBeTruthy();
        expect(screen.getByText('Guiding Trends')).toBeTruthy();
        expect(screen.queryByText(/night of/)).toBeNull();
    });

    /** With no live samples and no night with guiding data, the old message stays. */
    it('keeps the message when no night has guiding data', async () => {
        callBackendMock.mockImplementation((method: string) =>
            Promise.resolve(method === 'performance:query' ? [{ night: '2026-11-03', guiding_runs: [] }] : null));
        renderPanel(null, []);
        expect(await screen.findByText('No guiding data yet. The trends appear once guiding starts.')).toBeTruthy();
    });
});
