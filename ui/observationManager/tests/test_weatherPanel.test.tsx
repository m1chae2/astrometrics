/**
 * @file test_weatherPanel.test.tsx
 * @description Tests of the Weather panel beside the Image Planner.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WeatherPanel } from '../WeatherPanel';
import { moonWords } from '../MoonLine';
import { callBackend } from '../../common/services/backendApi';
import type { ObservationSchedule } from '../../common/types/backendTypes';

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
const show = (answer: unknown, tonight: ObservationSchedule | null = null, selectedId: string | null = null) => {
    vi.mocked(callBackend).mockResolvedValue(answer as never);
    return render(
        <QueryClientProvider client={new QueryClient()}>
            <WeatherPanel tonight={tonight} selectedId={selectedId} />
        </QueryClientProvider>
    );
};

describe('WeatherPanel', () => {
    it('shows one strip for the whole night, with times and the source, and no words on the cloud', async () => {
        show(night(4, 16));
        const list = await screen.findByRole('list', { name: 'Cloud by hour' });
        expect(list.children).toHaveLength(16);
        expect(screen.getAllByRole('listitem')[0]).toHaveAccessibleName(/^4.*, 0% cloud$/);
        expect(screen.getAllByRole('listitem')[1]).toHaveAccessibleName(/, no forecast$/);
        expect(screen.getByRole('link', { name: 'Open-Meteo' })).toHaveClass('external-link--quiet');
        expect(screen.queryByText(/clear|cloudy/i)).toBeNull();
        const times = [...document.querySelectorAll('.weather-panel__time')].map((item) => item.textContent);
        expect(times).toEqual(['4 PM', '8 PM', '12 AM', '4 AM', '8 AM']);
    });

    it('draws one outline over the time of the picked target, also inside an hour', async () => {
        const tonight = {
            night_events: [{
                kind: 'target', observation_id: 'a',
                start_utc: new Date(2026, 0, 1, 18, 30).toISOString(),
                end_utc: new Date(2026, 0, 1, 20, 0).toISOString(),
            }],
        } as unknown as ObservationSchedule;
        show(night(4, 16), tonight, 'a');
        await screen.findByRole('list', { name: 'Cloud by hour' });
        const outline = screen.getByTestId('picked-hours');
        expect(outline.style.left).toBe('15.625%');
        expect(outline.style.width).toBe('9.375%');
    });

    it('marks the present time, moves it each minute, and only within the hours shown', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            vi.setSystemTime(new Date(2026, 0, 1, 18, 0));
            show(night(4, 16));
            await screen.findByRole('list', { name: 'Cloud by hour' });
            const line = screen.getByTestId('present-time');
            expect(line.style.left).toBe('12.5%');
            expect(line).toHaveAttribute('aria-hidden', 'true');
            await act(async () => { await vi.advanceTimersByTimeAsync(60 * 60 * 1000); });
            expect(parseFloat(screen.getByTestId('present-time').style.left)).toBeCloseTo(18.75, 1);
            vi.setSystemTime(new Date(2026, 0, 2, 9, 0));
            await act(async () => { await vi.advanceTimersByTimeAsync(60 * 1000); });
            expect(screen.queryByTestId('present-time')).toBeNull();
        } finally {
            vi.useRealTimers();
        }
    });

    it('says only that there is no forecast', async () => {
        show({ hours: [], fetched_at_utc: null });
        expect(await screen.findByText('No forecast')).toBeInTheDocument();
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
    });

    it.each([
        [{ up_at_sunset: false, rise_utc: atHour(7) }, /^Moon 93%, up from 7\sPM$/],
        [{ up_at_sunset: true, set_utc: atHour(13) }, /^Moon 93%, up until 1\sAM$/],
        [{ up_at_sunset: true }, /^Moon 93%, up all night$/],
        [{ up_at_sunset: false }, /^No Moon tonight$/],
    ])('says when the Moon is up', (times, words) => {
        expect(moonWords({ illumination_percent: 93, ...times })).toMatch(words);
    });

    it('says how far the Moon is from a picked target it is likely to spoil', async () => {
        const tonight = {
            moon: { illumination_percent: 93, up_at_sunset: true },
            observations: [{ id: 'a', target_id: 'NGC 2903', moon_is_close: true, moon_distance_deg: 15.4 }],
        } as unknown as ObservationSchedule;
        show(night(4, 16), tonight, 'a');
        expect(await screen.findByText('Moon 93%, 15° from NGC 2903')).toBeInTheDocument();
    });

    it('takes the Moon from the forecast with nothing planned', async () => {
        show({ ...night(4, 16), moon: { illumination_percent: 40, up_at_sunset: true } });
        expect(await screen.findByText('Moon 40%, up all night')).toBeInTheDocument();
    });

    it('shows no Moon line for a backend that sends none', async () => {
        show(night(4, 16));
        await screen.findByRole('list', { name: 'Cloud by hour' });
        expect(screen.queryByText(/Moon/)).not.toBeInTheDocument();
    });
});
