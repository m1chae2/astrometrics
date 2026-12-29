/**
 * @fileoverview Tests of the camera profile and calibration library panels:
 * the noise measurement asks before saving.
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MeasurementStatus } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/IngestFramesModal', () => ({ IngestFramesModal: () => null }));
vi.mock('../../common/hooks/useIngestionManager', () => ({ useIngestionManager: () => ({ isActive: false }) }));
vi.mock('../IndiStatusPanel', () => ({ IndiStatusPanel: () => <div>Devices</div> }));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
    useTelescopeStatus: () => ({ tracking_status: 'Idle', telemetry: { alignment_attempts: [] } }),
}));
vi.mock('../../common/context/AstrometricsContext', () => ({ useAstrometrics: () => ({ connected: true, activeJobs: [] }) }));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));

import { findCamera } from '../calibration/CameraNoise';
import { CalibrationLibraryPanel, formatExposure } from '../calibration/CalibrationLibraryPanel';

const cameras = [{ name: 'ZWO ASI533MM Pro', pixel_size_um: 3.76, sensor_width_px: 3008, sensor_height_px: 3008, aliases: [], sensor_noise: [] }];
const libraryReply = {
    detail: 'counts',
    darks: [
        { row_key: 'dark-a', camera: 'ZWO ASI533MM Pro', gain: 100, offset: 10, binning: '1x1', exposure_s: 60, count: 20 },
        { row_key: 'dark-b', camera: 'ZWO ASI533MM Pro', gain: 0, offset: 10, binning: '1x1', exposure_s: 60, count: 5 },
    ],
    biases: [{ row_key: 'bias-a', camera: 'ZWO ASI533MM Pro', gain: 100, offset: 10, binning: '1x1', count: 30 }],
    flats: [],
    camera_totals: [{ camera: 'ZWO ASI533MM Pro', dark_count: 25, bias_count: 30, flat_count: 0 }],
};

/**
 * Renders a component inside a fresh query client.
 * @param ui The component.
 * @return The render result.
 */
function renderWithQuery(ui: React.ReactElement) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

/**
 * Answers each backend method with a canned reply.
 * @param method The RPC method.
 * @return The reply.
 */
async function answer(method: string): Promise<unknown> {
    if (method === 'observatory:get_equipment_configuration') {
        return {
            telescope: { name: 'Scope', focal_length_mm: 400, focal_ratio: 5 },
            camera: cameras[0],
            plate_scale_arcsec_per_px: 1.94,
            fov_width_deg: 1.6,
            fov_height_deg: 1.6,
        };
    }
    if (method === 'observatory:list_cameras') return cameras;
    if (method === 'calibration:query') return libraryReply;
    if (method === 'observatory:safety_status') return { delegation_policy: { id: 'p', capability_delegations: [] } };
    throw new Error(`unexpected ${method}`);
}

beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockImplementation((method: string) => answer(method));
});

describe('the Noise table', () => {
    // The library names the camera as its image headers do; the settings know that name as an alias.
    const measured = [{
        ...cameras[0],
        name: 'ZWO ASI533',
        aliases: ['ZWO ASI533MM Pro'],
        sensor_noise: [{
            camera_name: 'ZWO ASI533',
            gain: 0,
            offset: 10,
            binning: '1x1',
            temperature_c: -10,
            gain_e_per_adu: { value: 0.783, status: 'measured', kind: 'measured', source: 'flat pairs' },
            read_noise: { value: 3.8, status: 'design_estimate', kind: 'datasheet', source: 'datasheet' },
            status: 'partly_measured',
        }],
    }] as unknown as React.ComponentProps<typeof CalibrationLibraryPanel>['cameras'];

    /** Renders the panel and waits for the library, so the Noise table is on screen. */
    async function openNoise(props: React.ComponentProps<typeof CalibrationLibraryPanel>) {
        const user = userEvent.setup();
        renderWithQuery(<CalibrationLibraryPanel {...props} />);
        await screen.findByRole('heading', { name: 'Noise' });
        return user;
    }

    /** The table shows the values of the picked camera with one word for how well they are known. */
    it('shows the recorded noise of the picked camera', async () => {
        await openNoise({ cameras: measured });
        const table = screen.getByRole('table', { name: 'Noise' });
        expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual(['Gain', 'Offset', 'Temp', 'e⁻/ADU', 'Read noise (e⁻)', 'Status']);
        const row = within(table).getAllByRole('row')[1];
        expect(within(row).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['0', '10', '-10 °C', '0.783', '3.80', 'Partly measured']);
        // Measure Noise and Download Frames are both in the panel header.
        const header = within(document.querySelector('#calibrationLibrary .panel__header') as HTMLElement);
        expect(header.getByRole('button', { name: 'Measure Noise' })).toBeTruthy();
        expect(header.getByRole('button', { name: 'Download Frames' })).toBeTruthy();
    });

    /** A camera with no recorded noise, one the settings do not have, and a failed read. */
    it('says when there is nothing to show', async () => {
        await openNoise({ cameras });
        expect(screen.getByText('Not measured yet')).toBeTruthy();
        cleanup();
        await openNoise({ cameras: [] });
        expect((screen.getByRole('button', { name: 'Measure Noise' }) as HTMLButtonElement).disabled).toBe(true);
        cleanup();
        const retry = vi.fn();
        const user = await openNoise({ cameras: [], camerasError: 'boom', onReloadCameras: retry });
        await user.click(screen.getByText('Try again'));
        expect(retry).toHaveBeenCalled();
    });

    /** Measuring never saves. Save writes the result, reads the cameras again and closes the window. */
    it('measures first and saves only on Save', async () => {
        callBackendMock.mockImplementation(async (method: string, params: { save: boolean }) => (method === 'calibration:query' ? libraryReply : {
            status: MeasurementStatus.MEASURED, camera_id: 'ZWO ASI533', gain: 100, offset: 10, binning: '1', gain_e_per_adu: 0.9, read_noise_e: 1.6, saved: params.save,
        }));
        const measureCalls = () => callBackendMock.mock.calls.filter(([method]) => method === 'calibration:measure_sensor_noise').map(([, params]) => params);
        const reload = vi.fn();
        const user = await openNoise({ cameras: measured, onReloadCameras: reload });
        await user.click(screen.getByRole('button', { name: 'Measure Noise' }));
        const dialog = within(screen.getByRole('dialog'));
        expect(document.activeElement).toBe(dialog.getByLabelText('Gain'));
        expect((dialog.getByRole('button', { name: 'Measure' }) as HTMLButtonElement).disabled).toBe(true);
        await user.type(dialog.getByLabelText('Gain'), '100');
        await user.type(dialog.getByLabelText('Offset'), '10');
        await user.click(dialog.getByRole('button', { name: 'Measure' }));
        expect((await dialog.findByTestId('noise-measurement')).textContent).toBe('0.900 e⁻/ADU, read noise 1.60 e⁻');
        expect(measureCalls()).toEqual([{ camera_id: 'ZWO ASI533', gain: 100, offset: 10, save: false }]);

        // A result belongs to its setting: changing the setting takes Save away.
        await user.type(dialog.getByLabelText('Offset'), '0');
        expect(dialog.queryByRole('button', { name: 'Save' })).toBeNull();
        await user.click(dialog.getByRole('button', { name: 'Measure' }));
        await user.click(await dialog.findByRole('button', { name: 'Save' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        expect(measureCalls().map((params) => [params.offset, params.save])).toEqual([[10, false], [100, false], [100, true]]);
        expect(reload).toHaveBeenCalledTimes(1);
        expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Measure Noise' }));
    });

    /** Two spellings of one camera are the same camera; another camera is not. */
    it('finds a camera by any of its names', () => {
        expect(findCamera(measured ?? [], 'zwo asi-533mm pro')?.name).toBe('ZWO ASI533');
        expect(findCamera(measured ?? [], 'Nikon D5300')).toBeUndefined();
    });
});

describe('formatExposure', () => {
    /** Sub-second exposures read in milliseconds and longer ones in seconds. */
    it('picks milliseconds or seconds', () => {
        expect(formatExposure(0.01)).toBe('10 ms');
        expect(formatExposure(0.00025)).toBe('0.25 ms');
        expect(formatExposure(30)).toBe('30 s');
        expect(formatExposure(null)).toBe('—');
    });
});

describe('CalibrationLibraryPanel', () => {
    /** The text of the heading over each table, such as "Darks 25". */
    const headings = () => screen.getAllByRole('heading', { level: 4 }).map((heading) => heading.textContent);

    /** The camera picker, and the four tables at once, each under a heading with its count. */
    it('shows the camera picker, the four tables and their counts', async () => {
        callBackendMock.mockResolvedValue(libraryReply);
        renderWithQuery(<CalibrationLibraryPanel />);
        await screen.findByRole('table', { name: 'Darks' });
        expect(screen.getByRole('button', { name: 'Camera: ZWO ASI533MM Pro' })).toBeTruthy();
        // The Darks table is always shown; there is no Show darks toggle.
        expect(screen.queryByRole('button', { name: 'Show darks' })).toBeNull();
        const table = screen.getByRole('table', { name: 'Darks' });
        const headers = within(table).getAllByRole('columnheader').map((header) => header.textContent);
        expect(headers).toEqual(['Exposure', 'Gain', 'Offset', 'Count', 'Health']);
        // In order: the same exposure is told apart by its gain. No row has a temperature, so there is no column for it.
        expect(within(table).getAllByRole('row').slice(1).map((row) => row.children[1].textContent)).toEqual(['0', '100']);
        expect(within(table).getAllByText('60 s')).toHaveLength(2);
        // There are no tabs: every kind is shown, each heading with its count. A kind with no frames says so.
        expect(screen.queryByRole('tab')).toBeNull();
        expect(headings()).toEqual(['Darks 25', 'Biases 30', 'Flats 0', 'Noise']);
        expect(screen.getByRole('table', { name: 'Biases' })).toBeTruthy();
        expect(screen.queryByRole('table', { name: 'Flats' })).toBeNull();
        expect(screen.getByText('None yet')).toBeTruthy();
        expect(screen.getByText('Not measured yet')).toBeTruthy();
    });

    /** Choosing another camera shows only that camera's rows. */
    it('filters by the chosen camera', async () => {
        callBackendMock.mockResolvedValue({
            ...libraryReply,
            darks: [...libraryReply.darks, { row_key: 'dark-n', camera: 'Nikon D5300', gain: 800, offset: null, binning: '1x1', exposure_s: 30, count: 7 }],
            flats: [{ row_key: 'flat-n', camera: 'Nikon D5300', gain: 800, filter: 'L', count: 4 }],
            camera_totals: [
                ...libraryReply.camera_totals,
                { camera: 'Nikon D5300', dark_count: 7, bias_count: 0, flat_count: 4 },
            ],
        });
        renderWithQuery(<CalibrationLibraryPanel />);
        await screen.findByRole('table', { name: 'Darks' });
        await userEvent.click(screen.getByRole('button', { name: 'Camera: ZWO ASI533MM Pro' }));
        await userEvent.click(screen.getByRole('button', { name: 'Nikon D5300' }));
        const table = screen.getByRole('table', { name: 'Darks' });
        expect(within(table).getAllByRole('row')).toHaveLength(2);
        expect(within(table).getByText('30 s')).toBeTruthy();
        expect(headings()).toEqual(['Darks 7', 'Biases 0', 'Flats 4', 'Noise']);
    });

    /** Refresh reads the library again. */
    it('refreshes the library from the refresh button', async () => {
        callBackendMock.mockResolvedValue(libraryReply);
        renderWithQuery(<CalibrationLibraryPanel />);
        await screen.findByRole('table', { name: 'Darks' });
        const before = callBackendMock.mock.calls.length;
        await userEvent.click(screen.getByRole('button', { name: 'Refresh calibration library' }));
        await waitFor(() => expect(callBackendMock.mock.calls.length).toBeGreaterThan(before));
    });

    /** Rows that differ only by gain or binning still get unique keys. */
    it('does not warn about duplicate React keys', async () => {
        const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
        callBackendMock.mockResolvedValue({
            ...libraryReply,
            darks: [
                { row_key: 'k1', camera: 'ZWO ASI533MM Pro', gain: 100, offset: 10, binning: '1x1', exposure_s: 60, count: 20 },
                { row_key: 'k2', camera: 'ZWO ASI533MM Pro', gain: 100, offset: 10, binning: '2x2', exposure_s: 60, count: 5 },
            ],
        });
        renderWithQuery(<CalibrationLibraryPanel />);
        await screen.findByRole('table', { name: 'Darks' });
        const keyWarnings = errorSpy.mock.calls.filter((call) => String(call[0]).includes('same key'));
        errorSpy.mockRestore();
        expect(keyWarnings).toHaveLength(0);
    });

    /** The 10 second background read does not sweep the updating bar across the panel. */
    it('shows no updating bar during the quiet background poll', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            let reads = 0;
            callBackendMock.mockImplementation(async (method: string, params: { detail?: string }) => {
                if (method === 'calibration:query' && params?.detail === 'counts') {
                    reads += 1;
                    // The second counts read (the poll) is slow, so the bar would show if it were tied to fetching.
                    if (reads > 1) await new Promise((resolve) => setTimeout(resolve, 5000));
                    return libraryReply;
                }
                throw new Error(`unexpected ${method}`);
            });
            renderWithQuery(<CalibrationLibraryPanel />);
            await screen.findByRole('table', { name: 'Darks' });
            await act(async () => { await vi.advanceTimersByTimeAsync(10500); });
            expect(reads).toBeGreaterThan(1);
            expect(screen.queryByRole('progressbar', { name: /./ })).toBeNull();
        } finally {
            vi.useRealTimers();
        }
    });

    /** The loading state shows while the first read is pending. */
    it('shows the loading state', () => {
        callBackendMock.mockReturnValue(new Promise(() => undefined));
        renderWithQuery(<CalibrationLibraryPanel />);
        expect(screen.getByText('Loading the calibration library').closest('[role="status"]')).not.toBeNull();
    });

    /** An empty library says what to do. */
    it('shows the empty state', async () => {
        callBackendMock.mockResolvedValue({ detail: 'counts', darks: [], biases: [], flats: [], camera_totals: [] });
        renderWithQuery(<CalibrationLibraryPanel />);
        expect(await screen.findByText(/No calibration frames yet/)).toBeTruthy();
    });

    /** A failed read shows the error state. */
    it('shows the error state', async () => {
        callBackendMock.mockRejectedValue(new Error('down'));
        renderWithQuery(<CalibrationLibraryPanel />);
        expect(await screen.findByText('Could not load the calibration library')).toBeTruthy();
    });
});
