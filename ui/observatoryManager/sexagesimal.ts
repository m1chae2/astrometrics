/**
 * @file sexagesimal.ts
 * @description Reads a sky coordinate the ways people write it: "16h 41m 41s", "16:41:41", "16 41.7" or "16.695".
 */

/**
 * Reads a coordinate.
 * @param text The coordinate: hours or degrees, then minutes and seconds if any.
 * @return The value in hours or degrees, or null when the text is not a coordinate.
 */
export function parseSexagesimal(text: string): number | null {
    const normal = text.trim().replace(/[−–]/g, '-');
    const isNegative = normal.startsWith('-');
    const unsigned = normal.replace(/^[+-]/, '').trim();
    if (!/^[\d.\s:hmsd°'"′″]+$/i.test(unsigned)) return null;
    const parts = unsigned.split(/[\s:hmsd°'"′″]+/i).filter(Boolean).map(Number);
    if (parts.length < 1 || parts.length > 3 || parts.some(Number.isNaN)) return null;
    const [whole, minutes = 0, seconds = 0] = parts;
    if (minutes >= 60 || seconds >= 60) return null;
    const value = whole + minutes / 60 + seconds / 3600;
    return isNegative ? -value : value;
}
