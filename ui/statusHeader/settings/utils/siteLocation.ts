/**
 * @file siteLocation.ts
 * @description The observatory's location as Settings shows and checks it: which values are valid, and how
 * an old longitude above 180 is shown.
 */
import { ConfigData } from './configUtils';

/** The section of the configuration that holds the site. */
export const LOCATION_SECTION = 'Observatory.Location';

/** The three values of a site. */
export type SiteKey = 'latitude' | 'longitude' | 'elevation';

/** What is wrong with each value, for the values that are wrong. */
export type SiteErrors = Partial<Record<SiteKey, string>>;

/**
 * Reads a value as text.
 * @param data The configuration.
 * @param key The value's name.
 * @return The text, empty when there is none.
 */
function text(data: ConfigData, key: SiteKey): string {
    return String(data[LOCATION_SECTION]?.[key] ?? '').trim();
}

/**
 * Gives the text of a field. A stored longitude above 180 is shown as the same place counted westward;
 * the stored value is left as it is until it is edited.
 * @param data The configuration as edited.
 * @param patch The values the user changed.
 * @param key The value's name.
 * @return The text of the field.
 */
export function shownSiteValue(data: ConfigData, patch: ConfigData, key: SiteKey): string {
    const value = String(data[LOCATION_SECTION]?.[key] ?? '');
    const isEdited = patch[LOCATION_SECTION]?.[key] !== undefined;
    const number = Number(value);
    if (key !== 'longitude' || isEdited || !(number > 180 && number <= 360)) return value;
    const decimals = value.split('.')[1]?.length ?? 0;
    return (number - 360).toFixed(decimals);
}

/**
 * Checks what the user changed. Values that were not touched are not judged.
 * @param data The configuration as edited.
 * @param patch The values the user changed.
 * @return The wrong fields; empty when the change can be saved.
 */
export function siteErrors(data: ConfigData, patch: ConfigData): SiteErrors {
    const changed = patch[LOCATION_SECTION];
    if (!changed) return {};
    const errors: SiteErrors = {};
    const limits: Record<SiteKey, number> = { latitude: 90, longitude: 180, elevation: Number.MAX_VALUE };
    for (const key of Object.keys(limits) as SiteKey[]) {
        const value = text(data, key);
        if (changed[key] === undefined || value === '') continue;
        const number = Number(value);
        if (!Number.isFinite(number) || Math.abs(number) > limits[key]) {
            errors[key] = key === 'elevation' ? 'Not a number' : `-${limits[key]} to ${limits[key]}`;
        }
    }
    const [latitude, longitude] = [text(data, 'latitude'), text(data, 'longitude')];
    if (latitude && !longitude) errors.longitude = 'Required';
    if (longitude && !latitude) errors.latitude = 'Required';
    return errors;
}
