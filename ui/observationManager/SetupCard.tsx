/**
 * @file SetupCard.tsx
 * @description The slim card in the Execution Queue for the move, alignment and guider calibration
 * before a target's pictures. While it is the event under way it is marked and names the step, or
 * says Paused. It is not an observation:
 * it cannot be picked, dragged or removed, and it goes where its target goes.
 */
import React from 'react';
import { formatTotalTime } from './ImagingCard';

interface Props {
    /** How long it takes, in seconds. */
    seconds: number;
    /** The target that follows, for the card's name. */
    target: string;
    /** The step under way, such as "Aligning", or "Paused"; null while it is not under way. */
    step?: string | null;
    /** True when the session stands still on it. */
    isPaused?: boolean;
}

/**
 * Shows one setup.
 * @param props See {@link Props}.
 * @return The card.
 */
export const SetupCard: React.FC<Props> = ({ seconds, target, step = null, isPaused = false }) => {
    const length = formatTotalTime(seconds);
    return (
        <div
            className={`queue-setup${step ? ` queue-event queue-event--${isPaused ? 'paused' : 'running'}` : ''}`}
            role="group"
            aria-label={`Slew, Align, Guide for ${target}${step ? `, ${step}` : ''}, ${length}`}
            data-running={step ? 'true' : undefined}
        >
            <svg
                width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false"
                fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"
            >
                <circle cx="8" cy="8" r="4.5" />
                <path d="M8 1v4M8 11v4M1 8h4M11 8h4" />
            </svg>
            {step && <span className="queue-setup__step">{step}</span>}
            <span>{length}</span>
        </div>
    );
};
