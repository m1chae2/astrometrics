/**
 * @module cardFacts
 * @fileoverview Writes the short plain lines of the Planetarium's information card: when an object is up,
 * how much picture time the library keeps of a target, and when it was last taken.
 */

/** The fields of a kept frame these lines read. */
export interface KeptFrame {
  /** Short filter name such as "L" or "SPEC", or "None" for no filter. */
  filter?: string;
  /** How long the frame was exposed, in seconds. */
  exposureS?: number;
  /** When it was taken, as local "YYYY-MM-DD HH:MM:SS", or empty when not known. */
  date?: string;
}

/** The exposure time the library keeps through one filter. */
export interface FilterTime {
  /** The filter's name as shown. */
  filter: string;
  /** Total seconds. */
  seconds: number;
}

/** More filters than this are shown as one total on the card; Details lists them all. */
export const MAX_FILTERS_ON_LINE = 3;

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
 * Adds up the exposure time of each filter, in the order the filters first appear.
 *
 * @param frames The kept frames.
 * @returns One entry per filter. A frame with no filter is counted under "No filter".
 */
export function timePerFilter(frames: KeptFrame[]): FilterTime[] {
  const totals = new Map<string, number>();
  for (const frame of frames) {
    const filter = !frame.filter || frame.filter === 'None' ? 'No filter' : frame.filter;
    totals.set(filter, (totals.get(filter) ?? 0) + (frame.exposureS || 0));
  }
  return Array.from(totals, ([filter, seconds]) => ({ filter, seconds }));
}

/**
 * Writes the month of the newest frame, such as "Oct 2026".
 *
 * @param frames The kept frames.
 * @returns The month and year, or null when no frame has a date.
 */
export function lastImagedText(frames: KeptFrame[]): string | null {
  const newest = frames.reduce((latest, frame) => ((frame.date ?? '') > latest ? frame.date ?? '' : latest), '');
  const parts = /^(\d{4})-(\d{2})/.exec(newest);
  if (!parts) return null;
  return new Date(Number(parts[1]), Number(parts[2]) - 1, 1)
    .toLocaleDateString('en-US', { month: 'short', year: 'numeric' });
}

/**
 * Writes the card's pictures line: the time per filter and the month of the last picture.
 *
 * @param frames The kept frames of the target.
 * @returns Text such as "L 25 min, Ha 1 h 10 min · Oct 2026", or "No pictures yet".
 */
export function picturesText(frames: KeptFrame[]): string {
  if (frames.length === 0) return 'No pictures yet';
  const times = timePerFilter(frames);
  const total = times.reduce((sum, time) => sum + time.seconds, 0);
  let amount: string;
  if (times.length > MAX_FILTERS_ON_LINE) {
    amount = `${times.length} filters, ${exposureText(total)}`;
  } else if (times.length === 1 && times[0]?.filter === 'No filter') {
    amount = exposureText(total);
  } else {
    amount = times.map((time) => `${time.filter} ${exposureText(time.seconds)}`).join(', ');
  }
  const month = lastImagedText(frames);
  return month ? `${amount} · ${month}` : amount;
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
