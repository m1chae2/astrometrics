/**
 * @file totalTime.ts
 * @description Writes a time in the words the screens share: a total, such as "1 h 20 min", or the
 * length of one picture, such as "0.2 s".
 */

/**
 * Writes the length of one picture with its unit, to two decimals. A length under a hundredth of a
 * second keeps its first two figures, so it never reads as nothing.
 * @param seconds The exposure, in seconds.
 * @return Text such as `300 s`, `0.5 s` or `0.00025 s`.
 */
export function formatExposureSeconds(seconds: number): string {
    const rounded = seconds >= 0.01 ? Number(seconds.toFixed(2)) : Number(seconds.toPrecision(2));
    return `${rounded} s`;
}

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
