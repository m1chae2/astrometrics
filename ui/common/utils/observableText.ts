/**
 * @file observableText.ts
 * @description Says in one short phrase when an object is within the telescope's altitude
 * limits: "Until 2:50 AM", "From 9:15 PM", "Up all night", "Too low all night" or
 * "Too high all night".
 */
import type { Telescope } from '../types/backendTypes';

/** The telescope's altitude limits in degrees, as they narrow what can be observed. */
export interface AltitudeLimits {
    min: number;
    max: number;
}

/** The fields of the library's visibility answer that the phrase reads. */
export interface ObservableFields {
    /** When it next comes within the limits (ISO, UTC). Left out by an older backend. */
    observable_from?: string | null;
    /** When it next leaves them (ISO, UTC). */
    observable_until?: string | null;
    /** True when it is above 0 degrees and the horizon zone at its azimuth. */
    clear?: boolean;
    /** Its altitude at the start moment, in degrees. */
    altitude_deg?: number;
}

/**
 * Reads the limits of the active telescope.
 * @param telescope The active telescope, null when none is chosen, or undefined when it could not be read.
 * @return The limits, or null when they could not be read.
 */
export function altitudeLimitsOf(telescope: Telescope | null | undefined): AltitudeLimits | null {
    if (telescope === undefined) return null;
    if (!telescope || !telescope.altitude_limits_enabled) return { min: 0, max: 90 };
    return { min: Math.max(0, telescope.min_altitude_deg ?? 0), max: telescope.max_altitude_deg ?? 90 };
}

/**
 * Writes a moment as local clock time, such as "2:50 AM".
 * @param iso The moment as ISO 8601 text.
 * @return The text.
 */
function clockTime(iso: string): string {
    return new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

/**
 * Says when an object is within the altitude limits. When neither time is given, the object is
 * either within them all night or never: it is within them now when it is clear and its altitude
 * lies between the limits.
 * @param fields The library's answer for the object.
 * @param limits The telescope's altitude limits, or null when they are not known.
 * @return The phrase, or null when it cannot be said (an older backend, or unknown limits).
 */
export function observableText(fields: ObservableFields, limits: AltitudeLimits | null): string | null {
    const { observable_from: from, observable_until: until, clear, altitude_deg: altitude } = fields;
    if (from === undefined) return null;
    if (from) return `From ${clockTime(from)}`;
    if (until) return `Until ${clockTime(until)}`;
    if (!limits || altitude === undefined) return null;
    if (altitude > limits.max) return 'Too high all night';
    return clear && altitude >= limits.min ? 'Up all night' : 'Too low all night';
}
