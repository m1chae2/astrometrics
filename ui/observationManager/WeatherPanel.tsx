/**
 * @file WeatherPanel.tsx
 * @description The Weather panel beside the Image Planner: one square for each hour from sunset to
 * sunrise of the planned night, dark blue for a clear sky through to white for an overcast one. The
 * evening hours stand in one row and the morning hours in the next. The hours that the picked target's
 * pictures cover have an outline. The backend gets the forecast; a phone can show the same.
 */
import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../common/services/backendApi';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { SectionPanel } from '../common/components/SectionPanel';
import { ExternalLink } from '../common/components/ExternalLink';
import type { CloudHour, ObservationPackage } from '../common/types/backendTypes';
import './WeatherPanel.css';

/** How often the panel reads the forecast again. */
const REFRESH_MS = 30 * 60 * 1000;
/** How soon it asks again while it has no hours to show. */
const RETRY_MS = 5 * 60 * 1000;
const HOUR_MS = 60 * 60 * 1000;
/** The number of color steps, `--cloud-1` to `--cloud-5` in the theme. */
const STEPS = 5;

/** A stretch of time, in milliseconds since 1970. */
interface Span {
    start: number;
    end: number;
}

/**
 * Finds when the pictures of one observation are taken.
 * @param tonight Tonight's package.
 * @param selectedId The picked observation.
 * @return The stretches of time; empty when the night has none for it.
 */
function pictureSpans(tonight: ObservationPackage | null | undefined, selectedId: string | null): Span[] {
    if (!selectedId) return [];
    let times = (tonight?.night_events ?? [])
        .filter((event) => event.kind === 'target' && event.observation_id === selectedId)
        .map((event) => [event.start_utc, event.end_utc]);
    if (times.length === 0) {
        times = (tonight?.observations ?? [])
            .filter((item) => item.id === selectedId)
            .map((item) => [item.expected_start_utc, item.expected_end_utc]);
    }
    return times
        .filter(([start, end]) => start && end)
        .map(([start, end]) => ({ start: Date.parse(start!), end: Date.parse(end!) }));
}

interface Props {
    /** Tonight's package, for the times of its targets. */
    tonight: ObservationPackage | null | undefined;
    /** The observation picked in the queue or open in the Image Planner, or null. */
    selectedId: string | null;
}

/**
 * Shows the cloud forecast of the planned night.
 * @param props See {@link Props}.
 * @return The panel.
 */
export const WeatherPanel: React.FC<Props> = ({ tonight, selectedId }) => {
    const isDisplayActive = useIsDisplayActive();
    const { data, isPending } = useQuery({
        queryKey: ['clouds'],
        queryFn: () => callBackend('plan:get_clouds', {}, { silent: true }),
        enabled: isDisplayActive,
        refetchInterval: (query) => (query.state.data?.hours?.length ? REFRESH_MS : RETRY_MS),
        retry: false,
    });
    const hours = data?.hours ?? [];
    const spans = pictureSpans(tonight, selectedId);
    const evening = hours.filter((hour) => new Date(hour.start_utc).getHours() >= 12);
    const morning = hours.filter((hour) => new Date(hour.start_utc).getHours() < 12);
    const rows = [evening, morning].filter((row) => row.length > 0);

    /** Draws one hour: its local time above its square. */
    const renderHour = ({ start_utc: startUtc, cloud_percent: percent }: CloudHour) => {
        const start = Date.parse(startUtc);
        const time = new Date(start).toLocaleTimeString([], { hour: 'numeric' });
        const isKnown = percent !== null && percent !== undefined;
        const step = isKnown ? Math.min(STEPS, Math.floor((percent * STEPS) / 100) + 1) : 'none';
        const isCovered = spans.some((span) => start < span.end && start + HOUR_MS > span.start);
        return (
            <li key={startUtc} className="weather-hour">
                <span className="weather-hour__time" aria-hidden="true">{time}</span>
                <span
                    role="img"
                    aria-label={isKnown ? `${time}, ${percent}% cloud` : `${time}, no forecast`}
                    aria-current={isCovered ? 'time' : undefined}
                    className={`weather-hour__square weather-hour__square--${step}`}
                />
            </li>
        );
    };

    return (
        <SectionPanel title="Weather" className="weather-panel">
            {rows.length === 0 ? (
                !isPending && <p className="weather-panel__empty">No forecast</p>
            ) : (
                <>
                    <div className="weather-panel__night">
                        <div
                            className="weather-panel__rows"
                            style={{ '--weather-columns': Math.max(...rows.map((row) => row.length)) } as React.CSSProperties}
                        >
                            {rows.map((row) => (
                                <ul key={row[0].start_utc} className="weather-panel__row">{row.map(renderHour)}</ul>
                            ))}
                        </div>
                    </div>
                    <div className="weather-panel__credit">
                        <ExternalLink href="https://open-meteo.com/">Open-Meteo</ExternalLink>
                    </div>
                </>
            )}
        </SectionPanel>
    );
};
