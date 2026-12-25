/**
 * @file cloudWords.ts
 * @description Puts the night's cloud forecast into a few plain words, such as "Clear 11 PM to 5 AM".
 */
import type { CloudHour } from '../common/types/backendTypes';

/**
 * An hour with less cloud than this is called clear in the words. It is the top of the first color step
 * of the strip, so the words name exactly the hours drawn in the clear color.
 */
export const CLEAR_CLOUD_PERCENT = 20;

/** A night with all hours at or above this is called cloudy; below it there may be thin patches. */
const OVERCAST_PERCENT = 80;

const HOUR_MS = 60 * 60 * 1000;

/** Writes a whole hour of local time, such as "11 PM". */
export const hourLabel = (moment: number) => new Date(moment).toLocaleTimeString('en-US', { hour: 'numeric' });

/**
 * Says how cloudy the night is.
 * @param hours The forecast's hours, in order.
 * @return The words.
 */
export function cloudWords(hours: CloudHour[]): string {
    const known = hours.filter((hour) => hour.cloud_percent !== null && hour.cloud_percent !== undefined);
    if (known.length === 0) return 'No forecast';
    /** The longest run of clear hours, as its first hour and length. */
    let best = { first: 0, length: 0 };
    let first = 0;
    let length = 0;
    hours.forEach((hour, index) => {
        const percent = hour.cloud_percent;
        if (percent === null || percent === undefined || percent >= CLEAR_CLOUD_PERCENT) {
            length = 0;
            return;
        }
        if (length === 0) first = index;
        length += 1;
        if (length > best.length) best = { first, length };
    });
    if (best.length === hours.length) return 'Clear all night';
    if (best.length === 0) {
        const isOvercast = known.length === hours.length
            && known.every((hour) => hour.cloud_percent! >= OVERCAST_PERCENT);
        return isOvercast ? 'Cloudy all night' : 'No clear hours';
    }
    if (best.length === 1) return 'Only short clear gaps';
    const start = Date.parse(hours[best.first].start_utc);
    return `Clear ${hourLabel(start)} to ${hourLabel(start + best.length * HOUR_MS)}`;
}
