/**
 * @file test_alignmentSessionVisibility.test.tsx
 * @description Tests that the Planetarium has no alignments with "No Night Selected", and gives the
 * chosen night's as before.
 */

import { describe, expect, it, vi, beforeEach } from 'vitest';
import { renderHook, waitFor, act } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

import { useAlignmentSessionData } from '../hooks/useAlignmentSessionData';
import { firstOffsetOf } from '../utils/alignmentMatch';
import type { Alignment } from '../../common/types/backendTypes';

const placed = { target_name: 'IC 1396', mean_ra_deg: 324, mean_dec_deg: 57, initial_error_arcsec: 40 } as unknown as Alignment;
const failed = { target_name: 'M 13', mean_ra_deg: null, mean_dec_deg: null, initial_error_arcsec: null } as unknown as Alignment;
/** 22:00 on the evening of 2026-09-24, on this computer's clock. */
const EVENING = new Date(2026, 8, 24, 22).getTime() / 1000;

beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockImplementation((method: string) => {
        if (method === 'performance:query') {
            return Promise.resolve([
                { night: '2026-09-24', alignments: [placed] },
                { night: '2026-09-23', alignments: [], guiding_runs: [{ id: 'r' }] },
                { night: '2026-09-22', alignments: [], guiding_runs: [] },
            ]);
        }
        if (method === 'performance:get') return Promise.resolve({ night: '2026-09-24', alignments: [placed, failed] });
        if (method === 'performance:query_newest_alignments') return Promise.resolve([placed]);
        return Promise.resolve(null);
    });
});

describe('useAlignmentSessionData session overlays', () => {
    /** The picker lists the nights that have something to show. */
    it('lists the nights with alignments or guiding', async () => {
        const { result } = renderHook(() => useAlignmentSessionData());
        await waitFor(() => expect(result.current.availableSessions.map((night) => night.night)).toEqual(['2026-09-24', '2026-09-23']));
        expect(callBackendMock).toHaveBeenCalledWith('performance:query', { limit: 50 }, expect.anything());
    });

    /** No session picked: nothing is handed to the sky map. */
    it('gives no session overlays with No Night Selected', async () => {
        const { result } = renderHook(() => useAlignmentSessionData());
        await waitFor(() => expect(result.current.availableSessions).toHaveLength(2));
        expect(result.current.selectedSessionId).toBeNull();
        expect(result.current.activeAlignmentTargets).toEqual([]);
    });

    /** A picked night shows its own alignments; one with no place on the sky is left out. */
    it('gives the selected night its overlays', async () => {
        const { result } = renderHook(() => useAlignmentSessionData());
        act(() => result.current.setSelectedSessionId('2026-09-24'));
        await waitFor(() => expect(result.current.activeAlignmentTargets).toEqual([placed]));
        expect(callBackendMock).toHaveBeenCalledWith('performance:get', { night: '2026-09-24' }, expect.anything());
    });

    /** Going back to No Night Selected clears the overlays again. */
    it('clears the overlays when the session is unselected', async () => {
        const { result } = renderHook(() => useAlignmentSessionData());
        act(() => result.current.setSelectedSessionId('all'));
        await waitFor(() => expect(result.current.activeAlignmentTargets).toEqual([placed]));
        act(() => result.current.setSelectedSessionId(null));
        expect(result.current.activeAlignmentTargets).toEqual([]);
    });
});

describe('firstOffsetOf', () => {
    /** The first offset after the slew comes from the measured points. */
    it('gives the first point, or nothing', () => {
        const point = { elapsed_s: 0, delta_ra_arcsec: 3, delta_dec_arcsec: 4, total_error_arcsec: 5, timestamp: EVENING };
        expect(firstOffsetOf({ ...placed, time_series: [point] })).toMatchObject({ delta_ra_arcsec: 3, pointing_error_arcsec: 5, timestamp: EVENING });
        expect(firstOffsetOf(placed)).toBeUndefined();
    });
});
