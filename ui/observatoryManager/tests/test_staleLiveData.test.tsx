/**
 * @file test_staleLiveData.test.tsx
 * @description Tests that old live data does not look live: guiding samples count only while fresh and
 * connected, and the temperature graph ends at a gap and is hidden when nothing was read lately.
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, renderHook, screen } from '@testing-library/react';
import { useFreshGuidingHistory } from '../../common/hooks/useFreshGuidingHistory';
import { addTemperatureSample } from '../hooks/temperatureHistory';
import { CameraPanel } from '../panels/CameraPanel';

const plotted = vi.hoisted(() => ({ data: [] as { name: string; values: (number | null)[] }[] }));
vi.mock('../../common/components/plotting/TimeSeriesPlot', () => ({
    TimeSeriesPlot: ({ data }: { data: typeof plotted.data }) => { plotted.data = data; return <div>plot</div>; },
}));
vi.mock('../panels/CoolingControl', () => ({ CoolingControl: () => null }));
vi.mock('../panels/FocuserControl', () => ({ FocuserControl: () => null }));
vi.mock('../panels/FilterControl', () => ({ FilterControl: () => null }));
vi.mock('../../common/services/telescope/deviceService', () => ({
    fetchIndiDevices: () => new Promise(() => {}),
    fetchIndiProperties: vi.fn(),
}));

afterEach(() => vi.useRealTimers());

describe('useFreshGuidingHistory', () => {
    /** A lost star sends no new sample: the last ones stay while the guider looks for it. */
    it('keeps old samples while the guider is at work', () => {
        const old = [{ time: Date.now() / 1000 - 600, dra: 1, ddec: 1 }] as never;
        expect(renderHook(() => useFreshGuidingHistory(old, true, true)).result.current).toBe(old);
        expect(renderHook(() => useFreshGuidingHistory(old, false, true)).result.current).toEqual([]);
        expect(renderHook(() => useFreshGuidingHistory(old, true, false)).result.current).toEqual([]);
    });

    const sample = { time: 1000, dra: 0.1, ddec: 0.2, pulse_ra: 0, pulse_dec: 0 };

    it('drops the samples once no new one arrives for a minute', () => {
        vi.useFakeTimers();
        vi.setSystemTime(1_000_000);
        const history = [sample];
        const { result } = renderHook(() => useFreshGuidingHistory(history, true));
        expect(result.current).toBe(history);
        act(() => { vi.advanceTimersByTime(55_000); });
        expect(result.current).toBe(history);
        act(() => { vi.advanceTimersByTime(10_000); });
        expect(result.current).toEqual([]);
    });

    it('drops the samples while disconnected', () => {
        vi.useFakeTimers();
        vi.setSystemTime(1_000_000);
        const history = [sample];
        expect(renderHook(() => useFreshGuidingHistory(history, false)).result.current).toEqual([]);
    });
});

describe('Camera temperature graph', () => {
    const open = { disabled: false, reason: '' };

    it('ends the lines at a gap, then hides the graph', () => {
        render(
            <QueryClientProvider client={new QueryClient()}><CameraPanel cooling={open} focuser={open} filter={open} /></QueryClientProvider>,
        );
        act(() => addTemperatureSample({ time: 30, cameraC: -10, focuserC: 4 }));
        act(() => addTemperatureSample({ time: 60, cameraC: null, focuserC: null }));
        expect(plotted.data.map((line) => line.values)).toEqual([[-10, null], [4, null]]);
        expect(screen.getByRole('figure', { name: 'Temperature since the app was opened' })).toBeTruthy();
        act(() => addTemperatureSample({ time: 210, cameraC: null, focuserC: null }));
        expect(screen.queryByRole('figure')).toBeNull();
        act(() => addTemperatureSample({ time: 240, cameraC: -9, focuserC: null }));
        expect(screen.getByRole('figure')).toBeTruthy();
    });
});
