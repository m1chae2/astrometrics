/**
 * @file clockTime.ts
 * @description Writes a moment as a time of day, as the style guide gives it.
 */

/**
 * Formats the time of day of a moment, on this computer's clock.
 * @param moment The moment, as an ISO text or in milliseconds since 1970.
 * @return For example "8:23 PM".
 */
export function formatClockTime(moment: string | number): string {
    return new Date(moment).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}
