/**
 * @file observableText.ts
 * @description Says in one short phrase when an object can be observed in the darkness of this
 * night, or by day of the coming one: "All night", "Until 8:04 PM", "From 11:43 PM",
 * "8:11 PM – 2:10 AM" or "Not tonight". The library works out the times, and the backend says how
 * they lie in the darkness.
 */

/** How an object's time lies in the darkness of the night, as the backend says. */
export type ObservableKind = 'all_night' | 'until' | 'from' | 'between' | 'not_tonight';

/** The fields of the visibility answer that the phrase reads. */
export interface ObservableFields {
    /** When it can first be observed in the dark (ISO, UTC); null when not tonight. */
    observable_from?: string | null;
    /** When that ends (ISO, UTC); null when not tonight. */
    observable_until?: string | null;
    /** Added by the backend. Left out by an older one. */
    observable_kind?: ObservableKind;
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
 * Says when an object can be observed in the night.
 * @param fields The answer for the object.
 * @return The phrase, or null when an older backend does not say.
 */
export function observableText(fields: ObservableFields): string | null {
    const { observable_from: from, observable_until: until, observable_kind: kind } = fields;
    if (kind === undefined) return null;
    if (kind === 'all_night') return 'All night';
    if (kind === 'not_tonight' || !from || !until) return 'Not tonight';
    if (kind === 'until') return `Until ${clockTime(until)}`;
    if (kind === 'from') return `From ${clockTime(from)}`;
    return `${clockTime(from)} – ${clockTime(until)}`;
}
