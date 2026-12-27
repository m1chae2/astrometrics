/**
 * @file NightPanel.tsx
 * @description The two narrow panels of the Execution Queue, joined to its left and right edges and
 * always open: sunset and full darkness on the left, the end of full darkness and sunrise on the right.
 * Each line is an icon and a time; what the time is stands
 * only in the name read out by a screen reader.
 */
import React from 'react';
import { clockTime } from './observationModel';

/** The line icons, drawn like those of the status chips. */
const ICONS: Record<'sunset' | 'dark' | 'darkEnds' | 'sunrise', React.ReactNode> = {
    // The sun on the horizon, with an arrow down or up.
    sunset: <path d="M1.5 13h13M4.5 10.5a3.5 3.5 0 0 1 7 0M8 1.5v5m-2.2-2.2L8 6.5l2.2-2.2" />,
    sunrise: <path d="M1.5 13h13M4.5 10.5a3.5 3.5 0 0 1 7 0M8 6.5v-5m-2.2 2.2L8 1.5l2.2 2.2" />,
    // A crescent moon with a star.
    dark: <path d="M11 10.5A5 5 0 0 1 5.5 3a5.5 5.5 0 1 0 7.8 6.3 5 5 0 0 1-2.3 1.2ZM11.5 2.5v4m-2-2h4" />,
    // Stars going out: one large, two faint dots.
    darkEnds: <path d="M6 3.5v7M2.5 7h7M12 3h.01M13 11h.01M9.5 13.5h.01" strokeLinecap="round" />,
};

/** One line of a panel. */
export interface NightTime {
    icon: keyof typeof ICONS;
    /** What the time is, such as "Sunset". */
    word: string;
    /** The moment, or null when the night has none. */
    at: string | null | undefined;
}

interface Props {
    times: NightTime[];
    /** Which edge of the queue the panel grows from. */
    edge: 'start' | 'end';
}

/**
 * Shows a panel.
 * @param props See {@link Props}.
 * @return The panel, or nothing when none of its times is known.
 */
export const NightPanel: React.FC<Props> = ({ times, edge }) => {
    const known = times.filter((time) => time.at);
    if (known.length === 0) return null;
    return (
        <ul className={`night-panel night-panel--${edge}`}>
            {known.map(({ icon, word, at }) => (
                <li key={icon} aria-label={`${word} ${clockTime(at!)}`}>
                    <svg
                        width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false"
                        fill="none" stroke="currentColor" strokeWidth="1.3"
                    >
                        {ICONS[icon]}
                    </svg>
                    <span aria-hidden="true">{clockTime(at!)}</span>
                </li>
            ))}
        </ul>
    );
};
