/**
 * @fileoverview BusyStatus: a line of text with a moving bar and a running clock, for work that takes a while and
 * cannot say how far it is.
 */

import React, { useEffect, useState } from 'react';
import './sharedComponents.css';

export interface BusyStatusProps {
    /** What is under way, for example "Starting the simulator". */
    label: string;
    /** How long it usually takes, or what to do meanwhile. */
    hint?: string;
}

/**
 * Writes seconds as minutes and seconds.
 * @param seconds Whole seconds.
 * @return For example "1:05".
 */
export function formatElapsed(seconds: number): string {
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/**
 * Shows that work is under way. The clock starts when the line appears, and shows that the app is not stuck.
 * Screen readers hear the text once; the clock is hidden from them, or they would read it every second.
 *
 * @param props See {@link BusyStatusProps}.
 * @return The status line.
 */
export const BusyStatus: React.FC<BusyStatusProps> = ({ label, hint }) => {
    const [seconds, setSeconds] = useState(0);

    useEffect(() => {
        const started = Date.now();
        const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000);
        return () => clearInterval(timer);
    }, []);

    return (
        <div className="busy-status">
            <div className="busy-status__line">
                <span role="status">{label}…</span>
                <span className="busy-status__clock" aria-hidden="true">{formatElapsed(seconds)}</span>
            </div>
            <div className="busy-status__track" aria-hidden="true"><div className="busy-status__runner" /></div>
            {hint && <div className="busy-status__hint">{hint}</div>}
        </div>
    );
};
