/**
 * @file test_observationFrames.test.tsx
 * @description Tests of the picture table of a finished observation.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ObservationFrames } from '../ObservationFrames';
import type { Observation } from '../../common/types/backendTypes';

const backend = vi.hoisted(() => ({ files: [] as Record<string, unknown>[] }));
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (method: string) => Promise.resolve(method === 'target:get_files'
        ? { files: backend.files }
        : { frames: [{ path: '/2', name: 'b_002.fits', state: 'left_out' }], stacked_at: null }),
}));

/** Writes a time of the night as the file list does: local, in whole seconds. */
const local = (minute: number) => `2026-12-29 22:${String(minute).padStart(2, '0')}:10`;
const file = (path: string, name: string, minute: number, filter = 'SPEC') => ({
    path, name, camera: 'ZWO', filter, exposure_s: 30, date: local(minute),
});
const observation = {
    id: 'o1', target_id: 'Pi2 Orionis', status: 'complete',
    plan: { exposures: [{ frame_type: 'LIGHT', filter: 'Star Analyzer 200', exposure_s: 30, count: 2 }] },
    captured: {
        frame_count: 2, started_at: new Date(2026, 11, 29, 22, 10, 10, 700).toISOString(),
        ended_at: new Date(2026, 11, 29, 22, 12, 40).toISOString(),
    },
} as unknown as Observation;

const show = () => render(
    <QueryClientProvider client={new QueryClient()}>
        <ObservationFrames observation={observation} fallback={<p>The plan</p>} />
    </QueryClientProvider>
);
/** The file names from top to bottom. */
const names = () => screen.getAllByRole('row').slice(1).map((row) => within(row).getAllByRole('cell')[0].textContent);

describe('ObservationFrames', () => {
    beforeEach(() => { backend.files = []; });

    it('lists only the pictures of that observation, the newest first, with their status', async () => {
        backend.files = [
            file('/0', 'old_001.fits', 5), file('/1', 'b_001.fits', 10), file('/2', 'b_002.fits', 12),
            file('/3', 'lum_001.fits', 11, 'L'), file('/4', 'late_001.fits', 20),
        ];
        show();
        await waitFor(() => expect(names()).toEqual(['b_002.fits', 'b_001.fits']));
        expect(await screen.findByText('Left out')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('columnheader', { name: /Filename/ }));
        expect(names()).toEqual(['b_001.fits', 'b_002.fits']);
    });

    it('shows the plan when no picture is on the disk', async () => {
        show();
        expect(await screen.findByText('The plan')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
    });
});
