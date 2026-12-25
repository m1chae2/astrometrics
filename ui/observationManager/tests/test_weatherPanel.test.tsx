/**
 * @file test_weatherPanel.test.tsx
 * @description Tests of the Weather panel beside the Image Planner.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WeatherPanel } from '../WeatherPanel';
import { callBackend } from '../../common/services/backendApi';
import type { ObservationPackage } from '../../common/types/backendTypes';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));

/** A local hour of the made-up night, `offset` hours after noon. */
const atHour = (offset: number) => new Date(2026, 0, 1, 12 + offset).toISOString();

/** A night of `count` hours that starts `first` hours after noon. */
const night = (first: number, count: number) => ({
    hours: Array.from({ length: count }, (_, index) => ({
        start_utc: atHour(first + index),
        cloud_percent: index === 1 ? null : Math.min(100, index * 10),
    })),
    fetched_at_utc: atHour(0),
});

/** Shows the panel with a package, after the forecast answer. */
const show = (answer: unknown, tonight: ObservationPackage | null = null, selectedId: string | null = null) => {
    vi.mocked(callBackend).mockResolvedValue(answer as never);
    return render(
        <QueryClientProvider client={new QueryClient()}>
            <WeatherPanel tonight={tonight} selectedId={selectedId} />
        </QueryClientProvider>
    );
};

describe('WeatherPanel', () => {
    it.each([[9, 8, 4, 5], [16, 4, 8, 8]])(
        'shows the %i hours of a night in an evening and a morning row',
        async (count, first, evening, morning) => {
            show(night(first, count));
            expect(await screen.findAllByRole('img')).toHaveLength(count);
            const rows = screen.getAllByRole('list');
            expect(rows.map((row) => row.children.length)).toEqual([evening, morning]);
        }
    );

    it('names each square with its time and cloud, and credits the source', async () => {
        show(night(8, 9));
        const squares = await screen.findAllByRole('img');
        expect(squares[0]).toHaveAccessibleName(/^8.*, 0% cloud$/);
        expect(squares[1]).toHaveAccessibleName(/, no forecast$/);
        expect(squares[8]).toHaveAccessibleName(/, 80% cloud$/);
        expect(screen.getByRole('link', { name: 'Open-Meteo' })).toBeInTheDocument();
    });

    it('outlines the hours the picked target covers', async () => {
        const tonight = {
            night_events: [{
                kind: 'target', observation_id: 'a',
                start_utc: new Date(2026, 0, 1, 21, 30).toISOString(), end_utc: atHour(11),
            }],
        } as unknown as ObservationPackage;
        show(night(8, 9), tonight, 'a');
        const squares = await screen.findAllByRole('img');
        expect(squares.map((square) => square.hasAttribute('aria-current'))).toEqual(
            [false, true, true, false, false, false, false, false, false]
        );
    });

    it('says only that there is no forecast', async () => {
        show({ hours: [], fetched_at_utc: null });
        expect(await screen.findByText('No forecast')).toBeInTheDocument();
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
    });
});
