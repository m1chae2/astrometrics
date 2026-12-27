/**
 * @file WeatherPanel.tsx
 * @description The Weather panel beside the Image Planner: the cloud of the planned
 * night as one strip from sunset to sunrise (dark blue for a clear hour through to grey for an overcast
 * one), times under it, and the Moon when it is known. The hours the picked target's pictures cover have
 * one outline. A thin line marks the present time. The backend gets the forecast; a phone can show the same.
 */
import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../common/services/backendApi';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { SectionPanel } from '../common/components/SectionPanel';
import { ExternalLink } from '../common/components/ExternalLink';
import type { CloudHour, ObservationSchedule } from '../common/types/backendTypes';
import './WeatherPanel.css';
import { hourLabel } from './hourLabel';
import { MoonLine, TimeStretch } from './MoonLine';

/** How often the panel reads the forecast again. */
const REFRESH_MS = 30 * 60 * 1000;
/** How soon it asks again while it has no hours to show. */
const RETRY_MS = 5 * 60 * 1000;
const HOUR_MS = 60 * 60 * 1000;
/** How often the line of the present time moves on. */
const NOW_MS = 60 * 1000;
/** The number of color steps, `--cloud-1` to `--cloud-5` in the theme. */
const STEPS = 5;

/** How many times are written under the strip, at most. */
const TIME_LABELS = 5;

/**
 * Finds when the pictures of one observation are taken.
 * @param tonight Tonight's package.
 * @param selectedId The picked observation.
 * @return The stretches of time; empty when the night has none for it.
 */
function pictureSpans(tonight: ObservationSchedule | null | undefined, selectedId: string | null): TimeStretch[] {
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
    tonight: ObservationSchedule | null | undefined;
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
    // The present time, read again each minute while the panel is shown, so its line moves.
    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        if (!isDisplayActive) return undefined;
        // Once right away too: a panel shown again must not wait a minute.
        const first = window.setTimeout(() => setNow(Date.now()), 0);
        const timer = window.setInterval(() => setNow(Date.now()), NOW_MS);
        return () => {
            window.clearTimeout(first);
            window.clearInterval(timer);
        };
    }, [isDisplayActive]);
    const hours = data?.hours ?? [];
    const axis = hours.length > 0
        ? { start: Date.parse(hours[0].start_utc), end: Date.parse(hours[hours.length - 1].start_utc) + HOUR_MS }
        : null;
    // The Moon's bar keeps the strip's axis, or the night's own ends where there is no forecast.
    const night = axis ?? (tonight?.sunset_utc && tonight.sunrise_utc
        ? { start: Date.parse(tonight.sunset_utc), end: Date.parse(tonight.sunrise_utc) }
        : null);
    const picking = tonight?.observations?.find((item) => item.id === selectedId);
    const close = picking?.moon_is_close && picking.moon_distance_deg !== null && picking.moon_distance_deg !== undefined
        ? { target: picking.target_id, degrees: picking.moon_distance_deg }
        : null;
    // The plan's Moon, or with nothing planned the one that comes with the forecast.
    const moon = tonight?.moon ?? data?.moon;
    /** A moment's place along the strip, in percent. */
    const place = (moment: number) => Math.min(100, Math.max(0, ((moment - axis!.start) / (axis!.end - axis!.start)) * 100));
    // One outline over all the time the picked target's pictures take.
    const spans = pictureSpans(tonight, selectedId);
    const picked = axis && spans.length > 0
        ? {
            left: place(Math.min(...spans.map((span) => span.start))),
            right: place(Math.max(...spans.map((span) => span.end))),
        }
        : null;
    const labels = hours.length > 0
        ? [...new Set(Array.from({ length: TIME_LABELS }, (_, index) => (
            Math.round((index * hours.length) / (TIME_LABELS - 1))
        )))]
        : [];

    /** Draws one hour of the strip. */
    const renderHour = ({ start_utc: startUtc, cloud_percent: percent }: CloudHour) => {
        const time = hourLabel(Date.parse(startUtc));
        const isKnown = percent !== null && percent !== undefined;
        const step = isKnown ? Math.min(STEPS, Math.floor((percent * STEPS) / 100) + 1) : 'none';
        return (
            <li
                key={startUtc}
                className={`weather-strip__hour weather-strip__hour--${step}`}
                aria-label={isKnown ? `${time}, ${percent}% cloud` : `${time}, no forecast`}
            />
        );
    };

    return (
        <SectionPanel title="Weather" className="weather-panel">
            <div className="weather-strip">
                {hours.length > 0
                    ? <ul className="weather-strip__hours" aria-label="Cloud by hour">{hours.map(renderHour)}</ul>
                    : <div className="weather-strip__hours weather-strip__hour--none" />}
                {axis && now >= axis.start && now <= axis.end && (
                    <span
                        className="weather-strip__now"
                        data-testid="present-time"
                        aria-hidden="true"
                        style={{ left: `${place(now)}%` }}
                    />
                )}
                {picked && (
                    <span
                        className="weather-strip__picked"
                        data-testid="picked-hours"
                        aria-hidden="true"
                        style={{ left: `${picked.left}%`, width: `${picked.right - picked.left}%` }}
                    />
                )}
            </div>
            <div className="weather-panel__times" aria-hidden="true">
                {labels.map((index) => (
                    <span
                        key={index}
                        className="weather-panel__time"
                        style={{ left: `${(index / hours.length) * 100}%`, translate: `-${(index / hours.length) * 100}%` }}
                    >
                        {hourLabel(axis!.start + index * HOUR_MS)}
                    </span>
                ))}
            </div>
            {/* The Moon's place is kept, so the panel is as high before its data arrives. */}
            <div className="weather-panel__moon">
                {moon && <MoonLine moon={moon} axis={night} close={close} />}
                {!isPending && (
                    <span className="weather-panel__source">
                        {hours.length > 0
                            ? <ExternalLink href="https://open-meteo.com/" quiet>Open-Meteo</ExternalLink>
                            : 'No forecast'}
                    </span>
                )}
            </div>
        </SectionPanel>
    );
};
