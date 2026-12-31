/**
 * @file totalTime.ts
 * @description Writes a total time in the words the screens share, such as "1 h 20 min".
 */

/**
 * Writes a run time in seconds as a short phrase: "3 min", or "1 h 20 min" from one hour on.
 * @param seconds Total run time in seconds.
 * @return The short phrase.
 */
export function formatTotalTime(seconds: number): string {
    const minutes = Math.max(1, Math.round((seconds || 0) / 60));
    if (minutes < 60) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** From this long on, a total exposure is written to whole minutes. */
const MINUTES_ONLY_FROM_S = 600;

/**
 * Writes the total exposure of pictures. A short one keeps its seconds; from 10 minutes on it reads
 * as {@link formatTotalTime} writes it.
 * @param seconds Total exposure in seconds.
 * @return The short phrase, such as "3 s", "1 min 20 s" or "1 h 40 min".
 */
export function formatTotalExposure(seconds: number): string {
    const whole = Math.round(seconds);
    if (whole >= MINUTES_ONLY_FROM_S) return formatTotalTime(seconds);
    if (whole < 60) return `${whole} s`;
    const rest = whole % 60;
    const minutes = `${Math.floor(whole / 60)} min`;
    return rest === 0 ? minutes : `${minutes} ${rest} s`;
}
