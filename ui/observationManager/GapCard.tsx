/**
 * @file GapCard.tsx
 * @description The card in the Execution Queue for time with nothing to take: the wait before a target,
 * or the darkness left after the last one. It shows its length and its span. It is not an observation: it cannot be picked, dragged or dropped on.
 */
import React from 'react';
import { formatTotalTime } from './ImagingCard';
import { timeRangeText } from './observationModel';

interface Props {
    /** How long it takes, in seconds. */
    seconds: number;
    /** When it begins and ends (ISO), or null when not known. */
    startsAt: string | null | undefined;
    endsAt: string | null | undefined;
    /** True while a card is dragged: it keeps its place but does not show. */
    isHidden?: boolean;
    /** ``dark``: the full darkness left after the last target, with a crescent moon. */
    kind?: 'gap' | 'dark';
}

/**
 * Shows one gap.
 * @param props See {@link Props}.
 * @return The card.
 */
export const GapCard: React.FC<Props> = ({ seconds, startsAt, endsAt, isHidden = false, kind = 'gap' }) => {
    const length = formatTotalTime(seconds);
    const span = startsAt && endsAt ? timeRangeText(startsAt, endsAt) : null;
    return (
        <div className={`queue-gap queue-gap--${kind}${isHidden ? ' queue-gap--hidden' : ''}`} role="group" aria-label={kind === 'gap' ? `Gap of ${length}` : `${length} of darkness left`}>
            <svg
                width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false"
                fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"
            >
                {kind === 'gap'
                    ? <><circle cx="8" cy="8" r="6" /><path d="M8 4.5V8l2.5 1.5" /></>
                    : <path d="M11 10.5A5 5 0 0 1 5.5 3a5.5 5.5 0 1 0 7.8 6.3 5 5 0 0 1-2.3 1.2Z" />}
            </svg>
            <span>{length}</span>
            {span && <span className="queue-gap__span">{span}</span>}
        </div>
    );
};
