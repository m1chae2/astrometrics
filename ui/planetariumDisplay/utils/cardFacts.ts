/**
 * @module cardFacts
 * @fileoverview Works out what the Planetarium's information card shows: when an object is up, and the
 * pictures the library keeps of a target, by filter and exposure time.
 */

/** The fields of a kept frame the card reads. */
export interface KeptFrame {
  /** Short filter name such as "L" or "SPEC", or "None" for no filter. */
  filter?: string;
  /** How long the frame was exposed, in seconds. */
  exposure_s?: number;
}

/** The kept pictures of one filter and one exposure time: a row of the card's table. */
export interface PictureRow {
  /** The filter's name as shown. */
  filter: string;
  /** How long each picture was exposed, in seconds. */
  exposureS: number;
  /** How many pictures there are. */
  count: number;
}

/**
 * Writes a length of exposure time, such as "25 min" or "1 h 10 min".
 *
 * @param seconds The time in seconds.
 * @returns The text.
 */
export function exposureText(seconds: number): string {
  if (seconds < 1) return 'under 1 s';
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/**
 * Counts the pictures of each filter and exposure time. The filters are in the order they first
 * appear, the longest exposure first within one.
 *
 * @param frames The kept frames.
 * @returns The rows. A frame with no filter is counted under "No filter".
 */
export function pictureRows(frames: KeptFrame[]): PictureRow[] {
  const byFilter = new Map<string, Map<number, number>>();
  for (const frame of frames) {
    const filter = !frame.filter || frame.filter === 'None' ? 'No filter' : frame.filter;
    const exposureS = Number((frame.exposure_s || 0).toFixed(2));
    const counts = byFilter.get(filter) ?? new Map<number, number>();
    counts.set(exposureS, (counts.get(exposureS) ?? 0) + 1);
    byFilter.set(filter, counts);
  }
  return Array.from(byFilter).flatMap(([filter, counts]) => (
    Array.from(counts, ([exposureS, count]) => ({ filter, exposureS, count })).sort((a, b) => b.exposureS - a.exposureS)
  ));
}

/**
 * Writes the next time a UTC time of day comes round, as local clock time.
 *
 * @param utcTime The time of day in UTC, "HH:MM:SS".
 * @param now The moment to count from.
 * @returns Text such as "10:39 PM", or null when the value is not a time.
 */
export function nextLocalTime(utcTime: string, now: Date): string | null {
  const parts = /^(\d{2}):(\d{2}):(\d{2})$/.exec(utcTime);
  if (!parts) return null;
  let when = Date.UTC(
    now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(),
    Number(parts[1]), Number(parts[2]), Number(parts[3]),
  );
  if (when <= now.getTime()) when += 24 * 60 * 60 * 1000;
  return new Date(when).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

/**
 * Says in plain words when an object is up: "Up all night", "Sets 10:39 PM" or "Rises 1:20 AM".
 * The card uses it for a backend that does not say when the object is within the altitude limits
 * (see `observableText`).
 *
 * @param isUp Whether the object is above the horizon at the moment.
 * @param riseUtc The rise time the backend gives (UTC "HH:MM:SS", "Circumpolar" or "Never Rises").
 * @param setUtc The set time, in the same form.
 * @param now The moment the card describes.
 * @returns The words, or null when the times are not known.
 */
export function upText(
  isUp: boolean,
  riseUtc: string | undefined,
  setUtc: string | undefined,
  now: Date,
): string | null {
  if (riseUtc === 'Never Rises' || setUtc === 'Never Rises') return 'Never rises here';
  if (setUtc === 'Circumpolar') return 'Up all night';
  const utcTime = isUp ? setUtc : riseUtc;
  const time = utcTime ? nextLocalTime(utcTime, now) : null;
  if (!time) return null;
  return `${isUp ? 'Sets' : 'Rises'} ${time}`;
}
