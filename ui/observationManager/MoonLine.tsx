/**
 * @file MoonLine.tsx
 * @description The Moon under the cloud strip, on the same time axis: a thin bar lit while it is up, and
 * words such as "Moon 93%, up from 7 PM". Close to the picked target, the words say how close.
 */
import React from 'react';
import type { NightMoon } from '../common/types/backendTypes';
import { hourLabel } from './cloudWords';

/** A stretch of time, in milliseconds since 1970. */
export interface TimeStretch {
    start: number;
    end: number;
}

const HOUR_MS = 60 * 60 * 1000;

/** Writes the hour nearest to a moment. */
const nearestHour = (iso: string) => hourLabel(Math.round(Date.parse(iso) / HOUR_MS) * HOUR_MS);

/**
 * Says when the Moon is up tonight.
 * @param moon The Moon of the night.
 * @return Such as "Moon 93%, up from 7 PM".
 */
export function moonWords(moon: NightMoon): string {
    const lit = `Moon ${Math.round(moon.illumination_percent ?? 0)}%`;
    const { rise_utc: rise, set_utc: set, up_at_sunset: isUp } = moon;
    if (isUp) {
        if (!set) return `${lit}, up all night`;
        return `${lit}, up until ${nearestHour(set)}${rise ? ` and from ${nearestHour(rise)}` : ''}`;
    }
    if (!rise) return 'No Moon tonight';
    return set ? `${lit}, up ${nearestHour(rise)} to ${nearestHour(set)}` : `${lit}, up from ${nearestHour(rise)}`;
}

/**
 * Finds when the Moon is up within the night shown.
 * @param moon The Moon of the night.
 * @param axis The night shown.
 * @return The stretches of time.
 */
export function moonSpans(moon: NightMoon, axis: TimeStretch): TimeStretch[] {
    const rise = moon.rise_utc ? Date.parse(moon.rise_utc) : null;
    const set = moon.set_utc ? Date.parse(moon.set_utc) : null;
    const spans = moon.up_at_sunset
        ? [{ start: axis.start, end: set ?? axis.end }, ...(set && rise ? [{ start: rise, end: axis.end }] : [])]
        : rise ? [{ start: rise, end: set ?? axis.end }] : [];
    return spans.filter((span) => span.end > span.start);
}

interface Props {
    moon: NightMoon;
    /** The night the strip covers, or null when it is not known: then only the words show. */
    axis: TimeStretch | null;
    /** The picked target, when the Moon is likely to spoil its pictures. */
    close?: { target: string; degrees: number } | null;
}

/**
 * Shows the Moon.
 * @param props See {@link Props}.
 * @return The bar and the words.
 */
export const MoonLine: React.FC<Props> = ({ moon, axis, close = null }) => {
    const share = (moment: number) => (
        Math.min(100, Math.max(0, ((moment - axis!.start) / (axis!.end - axis!.start)) * 100))
    );
    return (
        <div className="weather-moon">
            <div className="weather-moon__bar" aria-hidden="true">
                {axis && moonSpans(moon, axis).map((span) => (
                    <span
                        key={span.start}
                        className="weather-moon__up"
                        style={{ left: `${share(span.start)}%`, width: `${share(span.end) - share(span.start)}%` }}
                    />
                ))}
            </div>
            {close ? (
                <span className="weather-moon__words weather-moon__words--close">
                    {`Moon ${Math.round(moon.illumination_percent ?? 0)}%, ${Math.round(close.degrees)}° from ${close.target}`}
                </span>
            ) : <span className="weather-moon__words">{moonWords(moon)}</span>}
        </div>
    );
};
