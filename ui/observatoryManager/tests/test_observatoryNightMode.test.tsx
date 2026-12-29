/**
 * @file test_observatoryNightMode.test.tsx
 * @description Tests of the Observatory Manager's night mode. The shared night picker at the top
 * starts on Live (controls enabled, live plot). Choosing a past night shows a status banner,
 * greys the live-only controls with the reason, shows that night's guiding summary and lists only
 * that night's alignment attempts (or says there were none). The picker and the banner are in the
 * Performance panel. Choosing Live brings everything back. New guiding data refreshes the night list.
 */

import React from 'react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { act, render, screen, waitFor, within } from '@testing-library/react';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/IngestFramesModal', () => ({ IngestFramesModal: () => null }));
vi.mock('../../common/hooks/useIngestionManager', () => ({ useIngestionManager: () => ({ isActive: false }) }));
// Of the right column, only the Performance panel matters here: it holds the night picker and the banner.
vi.mock('../IndiStatusPanel', async () => {
    const { PerformancePanel } = await import('../panels/PerformancePanel');
    return {
        /** A stand-in for the right column that draws only the Performance panel. */
        IndiStatusPanel: ({ nightPicker }: { nightPicker: React.ComponentProps<typeof PerformancePanel>['nightPicker'] }) => (
            <PerformancePanel nightPicker={nightPicker} />
        ),
    };
});
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({ canCommand: true, reason: '', canCommandCapability: () => true, reasonForCapability: () => '' }),
}));
/** The time of the live guiding sample, in seconds: fresh, and the same on every draw. */
const LIVE_SAMPLE_TIME = vi.hoisted(() => Date.now() / 1000);
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
    useTelescopeStatus: () => ({
        trackingStatus: 'Idle',
        telemetry: {
            alignmentAttempts: [{ status: 'aligned', target_name: 'Live Target', timestamp: 1_762_300_000, delta_ra_arcsec: 1, delta_dec_arcsec: 2 }],
            guidingHistory: [{ time: LIVE_SAMPLE_TIME, dra: 0.1, ddec: 0.2, snr: 30, rms_ra: 0.3, rms_dec: 0.3, pulse_ra: 0, pulse_dec: 0 }],
        },
    }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ connected: true, activeJobs: [] }),
    useOptionalAstrometrics: () => undefined,
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
    useTargetContext: () => ({
        selectedTarget: 'M_13', pendingTarget: 'M_13', setPendingTarget: () => undefined, setSelectedTarget: () => undefined,
        reloadKey: 0, forceReload: () => undefined,
    }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: new Set() }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
    useTargetListLogic: () => ({ targets: [{ id: 'M_13' }, { id: 'M_57' }] }),
}));
vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({ TimeSeriesPlot: () => <div>live plot</div> }));
vi.mock('../../common/components/plotting/ScatterPlot', () => ({ ScatterPlot: () => <div>scatter</div> }));
vi.mock('../../common/hooks/useEquipmentConfiguration', () => ({
    useEquipmentConfiguration: () => ({
        configuration: null,
        availableCameras: [{ name: 'ZWO ASI533MM Pro', pixel_size_um: 3.76, sensor_width_px: 3008, sensor_height_px: 3008 }],
        loading: false, error: null, reload: () => undefined, setActiveCamera: () => undefined,
    }),
}));

import { ObservatoryManager } from '../ObservatoryManager';
import { socketClient } from '../../common/utils/socketClient';

const NIGHT_REASON = 'Viewing the night of 2026-11-04. Controls are live-only; pick Live to use them.';

const nights = [
    { night: '2026-11-04', target_ids: ['M_13', 'M_57'], guiding_runs: [{ id: 'a' }] },
    { night: '2026-11-03', target_ids: [], guiding_runs: [] },
];

const libraryReply = {
    detail: 'counts',
    darks: [{ row_key: 'dark-a', camera: 'ZWO ASI533MM Pro', gain: 100, offset: 10, binning: '1x1', exposure_s: 60, count: 20 }],
    biases: [],
    flats: [],
    camera_totals: [{ camera: 'ZWO ASI533MM Pro', dark_count: 20, bias_count: 0, flat_count: 0 }],
};

/**
 * Renders the Observatory Manager inside a fresh query client.
 * @return The render result.
 */
function renderDisplay() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}><ObservatoryManager /></QueryClientProvider>);
}

/**
 * Counts the calls the mock backend has seen for one method.
 * @param method The method name.
 * @return The count.
 */
const countCalls = (method: string): number => callBackendMock.mock.calls.filter((call) => call[0] === method).length;

/**
 * Opens the night picker and chooses an entry.
 * @param user The user-event instance.
 * @param entryText The text of the entry, such as "Live" or the night's date.
 */
async function chooseNight(user: ReturnType<typeof userEvent.setup>, entryText: string) {
    await user.click(screen.getByRole('button', { name: /^Night:/ }));
    const menu = screen.getByRole('group', { name: 'Night' });
    await user.click(within(menu).getByText(entryText).closest('button') as HTMLButtonElement);
}

beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockImplementation(async (method: string, params?: { detail?: string; night?: string }) => {
        if (method === 'performance:query') return nights;
        if (method === 'performance:get_limits') return {};
        if (method === 'performance:get') {
            if (params?.night !== '2026-11-04') return { night: params?.night };
            return {
                night: '2026-11-04',
                guiding_rms_total: 0.85,
                guiding_runs: [{ id: 'a', started_at: '2026-11-05T02:00:00Z', guiding_rms_total: 0.85 }],
                alignments: [{ attempts: [{ status: 'aligned', target_name: 'Night Target', timestamp: 1_762_200_000, delta_ra_arcsec: 3, delta_dec_arcsec: 4 }] }],
            };
        }
        if (method === 'calibration:query') return libraryReply;
        if (method === 'observatory:get_active_telescope') return { id: 't1', name: 'Scope', focal_length_mm: 500 };
        if (method === 'observatory:safety_status') return { delegation_policy: { id: 'p', capability_delegations: [] } };
        throw new Error(`unexpected ${method}`);
    });
});

describe('Observatory Manager night mode', () => {
    /** The view starts on Live: nothing is greyed for night reasons, the live plot and live alignment show. */
    it('starts on Live with controls enabled and the live views', async () => {
        renderDisplay();
        expect(screen.getByRole('button', { name: 'Night: Live' })).toBeTruthy();
        expect(screen.getByTestId('night-banner').textContent).toBe('');
        expect(screen.getByTestId('night-banner').getAttribute('role')).toBe('status');
        expect((screen.getByRole('button', { name: 'Park' }) as HTMLButtonElement).disabled).toBe(false);
        expect((screen.getByRole('button', { name: 'Slew to Target' }) as HTMLButtonElement).disabled).toBe(false);
        const downloads = await screen.findAllByRole('button', { name: 'Download Frames' }) as HTMLButtonElement[];
        expect(downloads.map((button) => button.disabled)).toEqual([false]);
        expect(screen.getByText('live plot')).toBeTruthy();
        expect(screen.getByText('Live Target')).toBeTruthy();
    });

    /** The picker lists every night, with the targets imaged as the detail. */
    it('offers each night with its targets', async () => {
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(0));
        await user.click(screen.getByRole('button', { name: /^Night:/ }));
        const menu = screen.getByRole('group', { name: 'Night' });
        await waitFor(() => expect(within(menu).getByText('2026-11-04')).toBeTruthy());
        expect(within(menu).getByText('M 13, M 57')).toBeTruthy();
        expect(within(menu).getByText('2026-11-03')).toBeTruthy();
    });

    /** A past night: banner, greyed controls with the reason, guiding summary and that night's alignment. */
    it('shows the whole view for the chosen night and returns to Live', async () => {
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(0));
        await user.click(screen.getByRole('button', { name: /^Night:/ }));
        await screen.findByText('2026-11-04');
        await user.click(screen.getByText('2026-11-04').closest('button') as HTMLButtonElement);

        expect(screen.getByRole('button', { name: 'Night: 2026-11-04' })).toBeTruthy();
        expect(screen.getByTestId('night-banner').textContent).toBe(NIGHT_REASON);
        expect(screen.getByTestId('night-banner').getAttribute('role')).toBe('status');

        // Live-only controls are greyed with the reason.
        const park = screen.getByRole('button', { name: 'Park' }) as HTMLButtonElement;
        expect(park.disabled).toBe(true);
        for (const name of ['Start Guiding', 'Measure Noise']) {
            expect((screen.getByRole('button', { name }) as HTMLButtonElement).disabled, name).toBe(true);
        }
        await user.click(within(screen.getByRole('tablist', { name: 'Telescope control groups' })).getByRole('tab', { name: 'Manual' }));
        for (const name of ['Fastest', 'Slew to Coordinates']) {
            expect((screen.getByRole('button', { name }) as HTMLButtonElement).disabled, name).toBe(true);
        }
        const greyedDownloads = await screen.findAllByRole('button', { name: 'Download Frames' }) as HTMLButtonElement[];
        expect(greyedDownloads.map((button) => button.disabled)).toEqual([true]);
        // The other Telescope Control tabs are greyed with the same reason.
        const telescopeTabs = within(screen.getByRole('tablist', { name: 'Telescope control groups' }));
        await user.click(telescopeTabs.getByRole('tab', { name: 'Limits' }));
        expect((screen.getByLabelText('Guiding Gain') as HTMLInputElement).disabled).toBe(true);
        expect(((await screen.findByRole('button', { name: 'Apply safety limits' })) as HTMLButtonElement).disabled).toBe(true);
        await user.click(telescopeTabs.getByRole('tab', { name: 'Mount' }));
        // Slew to Target is off, and a target can still be picked for later.
        expect((screen.getByRole('button', { name: 'Slew to Target' }) as HTMLButtonElement).disabled).toBe(true);
        expect((screen.getByRole('button', { name: 'Target: M 13' }) as HTMLButtonElement).disabled).toBe(false);

        // Guiding Trends shows the night's chart.
        expect(await screen.findByRole('button', { name: /0\.85″$/ })).toBeTruthy();
        expect(screen.queryByText('live plot')).toBeNull();

        // Alignment shows only that night's attempts.
        expect(await screen.findByText('Night Target')).toBeTruthy();
        expect(screen.queryByText('Live Target')).toBeNull();
        expect(callBackendMock).toHaveBeenCalledWith('performance:get', { night: '2026-11-04' });
        // The Performance panel, the guiding summary and the Alignment tab share one read.
        expect(callBackendMock.mock.calls.filter(([method, params]) => method === 'performance:get' && (params as { night?: string }).night === '2026-11-04')).toHaveLength(1);

        // Back to Live restores everything.
        await chooseNight(user, 'Live');
        expect(screen.getByRole('button', { name: 'Night: Live' })).toBeTruthy();
        expect(screen.getByTestId('night-banner').textContent).toBe('');
        expect((screen.getByRole('button', { name: 'Park' }) as HTMLButtonElement).disabled).toBe(false);
        const liveDownloads = screen.getAllByRole('button', { name: 'Download Frames' }) as HTMLButtonElement[];
        expect(liveDownloads.map((button) => button.disabled)).toEqual([false]);
        expect(screen.getByText('live plot')).toBeTruthy();
        expect(screen.getByText('Live Target')).toBeTruthy();
        expect(screen.queryByText('Night Target')).toBeNull();
    });

    /** A night with no alignment session says so instead of showing rows. */
    it('shows an empty state for a night with no alignment', async () => {
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(0));
        await user.click(screen.getByRole('button', { name: /^Night:/ }));
        await screen.findByText('2026-11-03');
        await user.click(screen.getByText('2026-11-03').closest('button') as HTMLButtonElement);
        expect(await screen.findByText('No alignment was recorded on the night of 2026-11-03.')).toBeTruthy();
    });

    /** The Guiding target tab says it plots live guiding while a past night is shown. */
    it('explains the Guiding target tab for a past night', async () => {
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(0));
        await user.click(screen.getByRole('button', { name: /^Night:/ }));
        await screen.findByText('2026-11-04');
        await user.click(screen.getByText('2026-11-04').closest('button') as HTMLButtonElement);
        await user.click(screen.getByRole('tab', { name: 'Guiding target' }));
        expect(screen.getByText(/shows live guiding only/)).toBeTruthy();
    });

    /** New guiding data makes the night list and the shown night read again; other events do not. */
    it('reads the night list and the chosen night again on library:guiding_updated', async () => {
        const user = userEvent.setup();
        renderDisplay();
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(0));
        await user.click(screen.getByRole('button', { name: /^Night:/ }));
        await screen.findByText('2026-11-04');
        await user.click(screen.getByText('2026-11-04').closest('button') as HTMLButtonElement);
        await screen.findByRole('button', { name: /0\.85″$/ });
        const listCalls = countCalls('performance:query');
        const nightCalls = countCalls('performance:get');
        const send = (action: string): void =>
            (socketClient as unknown as { emit: (name: string, ...args: unknown[]) => void }).emit('action', action, {});

        act(() => send('quality:measured'));
        expect(countCalls('performance:query')).toBe(listCalls);

        act(() => send('library:guiding_updated'));
        await waitFor(() => expect(countCalls('performance:query')).toBeGreaterThan(listCalls));
        await waitFor(() => expect(countCalls('performance:get')).toBeGreaterThan(nightCalls));
    });
});
