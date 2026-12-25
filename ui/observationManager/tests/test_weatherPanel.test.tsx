/**
 * @file test_weatherPanel.test.tsx
 * @description Tests of the Weather panel beside the Image Planner.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WeatherPanel } from '../WeatherPanel';
import { cloudWords } from '../cloudWords';
import { moonWords } from '../MoonLine';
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

/** A night with these cloud values, from 4 PM. */
const clouds = (...percents: (number | null)[]) => percents.map((percent, index) => ({
    start_utc: atHour(4 + index), cloud_percent: percent,
}));

describe('WeatherPanel', () => {
    it('shows one strip for the whole night, with words, times and the source', async () => {
        show(night(4, 16));
        const list = await screen.findByRole('list', { name: 'Cloud by hour' });
        expect(list.children).toHaveLength(16);
        expect(screen.getAllByRole('listitem')[0]).toHaveAccessibleName(/^4.*, 0% cloud$/);
        expect(screen.getAllByRole('listitem')[1]).toHaveAccessibleName(/, no forecast$/);
        expect(screen.getByRole('link', { name: 'Open-Meteo' })).toHaveClass('external-link--quiet');
        const times = [...document.querySelectorAll('.weather-panel__time')].map((item) => item.textContent);
        expect(times).toEqual(['4 PM', '8 PM', '12 AM', '4 AM', '8 AM']);
    });

    it.each([
        [clouds(90, 90, 0, 10, 19, 20, 0, 90), /^Clear 6 PM to 9 PM$/],
        [clouds(0, 5, 10), /^Clear all night$/],
        [clouds(100, 80, 95), /^Cloudy all night$/],
        [clouds(90, 0, 90, 10, 90), /^Only short clear gaps$/],
        [clouds(50, 30, 90), /^No clear hours$/],
        [clouds(null, null), /^No forecast$/],
    ])('puts the night into words', (hours, words) => {
        expect(cloudWords(hours)).toMatch(words);
    });

    it('draws one outline over the time of the picked target, also inside an hour', async () => {
        const tonight = {
            night_events: [{
                kind: 'target', observation_id: 'a',
                start_utc: new Date(2026, 0, 1, 18, 30).toISOString(),
                end_utc: new Date(2026, 0, 1, 20, 0).toISOString(),
            }],
        } as unknown as ObservationPackage;
        show(night(4, 16), tonight, 'a');
        await screen.findByRole('list', { name: 'Cloud by hour' });
        const outline = screen.getByTestId('picked-hours');
        expect(outline.style.left).toBe('15.625%');
        expect(outline.style.width).toBe('9.375%');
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
        } as unknown as ObservationPackage;
        show(night(4, 16), tonight, 'a');
        expect(await screen.findByText('Moon 93%, 15° from NGC 2903')).toHaveClass('weather-moon__words--close');
    });

    it('shows no Moon line with no plan', async () => {
        show(night(4, 16));
        await screen.findByRole('list', { name: 'Cloud by hour' });
        expect(screen.queryByText(/Moon/)).not.toBeInTheDocument();
    });
});
