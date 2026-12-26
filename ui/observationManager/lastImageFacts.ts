/**
 * @file lastImageFacts.ts
 * @description The line under the Last Image: the target, filter, exposure and age, read from the
 * picture's FITS header, as a paired phone shows them.
 */
import { formatTotalTime } from './ImagingCard';
import { filterLabel } from './observationModel';

/** What is known about the newest picture. */
export interface LastImageFacts {
    target: string | null;
    filter: string | null;
    exposureSeconds: number | null;
    /** When the exposure ended, in milliseconds since 1970. */
    takenAtMillis: number | null;
}

/**
 * Reads the facts from the header.
 * @param headers The header cards.
 * @param folder The folder the frame is in, used when the header names no target.
 * @return The facts.
 */
export function lastImageFacts(headers: { key: string; value: string }[], folder: string): LastImageFacts {
    const header = new Map(headers.map((card) => [card.key, card.value.trim()]));
    const exposure = parseFloat(header.get('EXPTIME') || header.get('EXPOSURE') || '');
    const exposureSeconds = Number.isFinite(exposure) ? exposure : null;
    const began = header.get('DATE-OBS');
    // FITS files write the time in UTC, without saying so.
    const beganAt = began ? Date.parse(`${began.replace(/Z$/, '')}Z`) : NaN;
    return {
        target: header.get('OBJECT') || folder || null,
        filter: header.get('FILTER') || null,
        exposureSeconds,
        takenAtMillis: Number.isFinite(beganAt) ? beganAt + (exposureSeconds ?? 0) * 1000 : null,
    };
}

/**
 * Writes the facts as one line, such as "M 81 · L · 30 s · 12 s ago".
 * @param facts The facts.
 * @param nowMillis The time now.
 * @return The line; empty when nothing is known.
 */
export function lastImageLine(facts: LastImageFacts, nowMillis: number): string {
    const { target, filter, exposureSeconds, takenAtMillis } = facts;
    let age: string | null = null;
    if (takenAtMillis !== null) {
        const seconds = Math.max(0, Math.floor((nowMillis - takenAtMillis) / 1000));
        const days = Math.floor(seconds / 86_400);
        if (days >= 2) age = `${days} days ago`;
        else age = seconds < 60 ? `${seconds} s ago` : `${formatTotalTime(seconds)} ago`;
    }
    return [
        target,
        filter ? filterLabel(filter) : null,
        exposureSeconds === null ? null : `${Math.round(exposureSeconds)} s`,
        age,
    ].filter(Boolean).join(' · ');
}
