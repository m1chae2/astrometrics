/**
 * @file startTime.ts
 * @description The time of the Image Planner's "Start" line. A time field holds a local clock time of
 * the coming night: an evening time is on the night's first date, and a time before noon, such as
 * 1:30 AM, is after midnight.
 */

/** Until this long after midnight, the night that began the evening before is still the coming one. */
const NIGHT_STARTS_AFTER_MS = 6 * 60 * 60 * 1000;

/**
 * Turns a clock time into a moment of the coming night.
 * @param time The field's value, "HH:MM".
 * @param nowMillis The time now.
 * @return The moment as ISO text, or null when the field holds no full time.
 */
export function nightMoment(time: string, nowMillis: number): string | null {
    const parts = /^(\d{2}):(\d{2})/.exec(time);
    if (!parts) return null;
    const [, hours, minutes] = parts.map(Number);
    const moment = new Date(nowMillis - NIGHT_STARTS_AFTER_MS);
    moment.setHours(hours, minutes, 0, 0);
    if (hours < 12) moment.setDate(moment.getDate() + 1);
    return moment.toISOString();
}

/**
 * Writes a moment as the value of a time field.
 * @param iso The moment, or null.
 * @return "HH:MM" in local time, or an empty string.
 */
export function fieldTime(iso: string | null | undefined): string {
    if (!iso) return '';
    const moment = new Date(iso);
    return `${String(moment.getHours()).padStart(2, '0')}:${String(moment.getMinutes()).padStart(2, '0')}`;
}
