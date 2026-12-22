/**
 * @fileoverview Tests of the Health column of the calibration library panel:
 * the health of each set comes with its count, is worded in plain words, and
 * "Not checked" is told from "OK".
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { CalibrationSet } from '../../common/types/backendTypes';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/IngestFramesModal', () => ({ IngestFramesModal: () => null }));
vi.mock('../../common/hooks/useIngestionManager', () => ({ useIngestionManager: () => ({ isActive: false }) }));

import { CalibrationLibraryPanel, formatTemperature } from '../calibration/CalibrationLibraryPanel';
import { healthWord } from '../calibration/calibrationHealth';

const CAMERA = 'ZWO ASI533MM Pro';

/**
 * Builds one calibration set as `calibration:query` lists it.
 * @param rowKey The key no other set has.
 * @param status good, warning or not_checked.
 * @param reason The one-sentence reason.
 * @param extra Other fields to set.
 * @return The set.
 */
function set(rowKey: string, status: string, reason: string, extra: Partial<CalibrationSet> = {}) {
    return {
        row_key: rowKey, kind: 'dark', camera: CAMERA, gain: 0, offset: 10, binning: 1, sensor_temperature_c: -9,
        exposure_s: 120, frame_count: 30, unique_frame_count: 30, status, reason, checks: [], ...extra,
    };
}

const libraryReply = {
    detail: 'counts',
    darks: [
        set('dark-ok', 'good', 'No problem found.'),
        set('dark-bad', 'warning', 'dark frames are cut off at zero: 96% of the pixels read exactly zero.', {
            offset: 0,
            exposure_s: 300,
            checks: [
                { name: 'dark_zero_pixel_fraction', status: 'failed', detail: 'use a camera offset above 0', measuredValue: 0.96 },
                { name: 'calibration_frame_count', status: 'passed' },
            ] as CalibrationSet['checks'],
            frames_of_concern: [{ path: '/lib/darks/Dark_001.fits', reason: '96% of its pixels are exactly zero' }],
        }),
        set('dark-new', 'not_checked', 'none of the 9 dark frame(s) has been measured yet', { sensor_temperature_c: null, frame_count: 9 }),
    ],
    biases: [set('bias-a', 'good', 'No problem found.', { frame_count: 20 })],
    flats: [
        set('flat-a', 'warning', 'flats are faint', { telescope: 'Scope A', filter: 'Luminance' as CalibrationSet['filter'], frame_count: 12 }),
        set('flat-b', 'good', 'No problem found.', { telescope: 'Scope B', filter: 'Luminance' as CalibrationSet['filter'], frame_count: 15 }),
    ],
    camera_totals: [{ camera: CAMERA, dark_count: 69, bias_count: 20, flat_count: 27 }],
};

/**
 * Renders the panel in a fresh query client.
 * @return The render result.
 */
function renderPanel() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <CalibrationLibraryPanel />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockResolvedValue(libraryReply);
});

describe('the Health column of the Darks table', () => {
    /** Each row says its health in words as well as a shape, from the one read of the library. */
    it('says the health of each set in words', async () => {
        renderPanel();
        const table = await screen.findByRole('table', { name: 'Darks' });
        expect(within(table).getByText('Warning')).toBeTruthy();
        expect(within(table).getByText('OK')).toBeTruthy();
        expect(within(table).getByText('Not checked')).toBeTruthy();
        expect(callBackendMock).toHaveBeenCalledWith('calibration:query', { detail: 'counts' });
        expect(callBackendMock).toHaveBeenCalledTimes(1);
    });

    /** Choosing a set shows its reason, each check and the files to look at in plain words. */
    it('shows the plain reason and the files of concern when a set is chosen', async () => {
        renderPanel();
        const table = await screen.findByRole('table', { name: 'Darks' });
        expect(within(table).getByText('Warning')).toBeTruthy();
        await userEvent.click(within(table).getByRole('button', { name: /Warning/ }));
        const detail = await screen.findByTestId('calibration-health-detail');
        expect(detail.textContent).toContain('cut off at zero');
        expect(detail.textContent).toContain('Cut off at zero — Failed: use a camera offset above 0');
        expect(detail.textContent).toContain('Number of frames — Passed');
        expect(detail.textContent).toContain('Dark_001.fits');
    });

    /** A set that could not be checked says why, apart from a pass. */
    it('shows the reason of a set that is not checked', async () => {
        renderPanel();
        const table = await screen.findByRole('table', { name: 'Darks' });
        expect(within(table).getByText('Not checked')).toBeTruthy();
        await userEvent.click(within(table).getByRole('button', { name: /Not checked/ }));
        expect((await screen.findByTestId('calibration-health-detail')).textContent).toContain('has been measured yet');
    });
});

describe('the Biases and Flats tables', () => {
    /** The Biases tab has Gain, Offset, Count and Health. */
    it('shows the Biases columns and its health', async () => {
        renderPanel();
        await screen.findByRole('table', { name: 'Darks' });
        await userEvent.click(screen.getByRole('tab', { name: /^Biases/ }));
        const table = await screen.findByRole('table', { name: 'Biases' });
        expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual(['Gain', 'Offset', 'Count', 'Health']);
        expect(within(table).getByText('OK')).toBeTruthy();
    });

    /** The flats of two telescopes are two sets, each with its own health. */
    it('shows the flats of each telescope with their own health', async () => {
        renderPanel();
        await screen.findByRole('table', { name: 'Darks' });
        await userEvent.click(screen.getByRole('tab', { name: /^Flats/ }));
        const table = await screen.findByRole('table', { name: 'Flats' });
        expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual(['Filter', 'Gain', 'Offset', 'Count', 'Health']);
        expect(within(table).getByText('Warning')).toBeTruthy();
        expect(within(table).getByText('OK')).toBeTruthy();
    });
});

describe('the health helpers', () => {
    /** Each status has its own word, and no status reads as a pass. */
    it('words the three statuses and treats anything else as not checked', () => {
        expect(healthWord('good').word).toBe('OK');
        expect(healthWord('warning').word).toBe('Warning');
        expect(healthWord('not_checked').word).toBe('Not checked');
        expect(healthWord(undefined).word).toBe('Not checked');
    });

    /** A temperature slot is shown with its unit, and a missing one as a dash. */
    it('formats the temperature of a dark set', () => {
        expect(formatTemperature(-9)).toBe('-9 °C');
        expect(formatTemperature(null)).toBe('—');
    });
});
