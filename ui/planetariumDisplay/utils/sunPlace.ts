/**
 * @module sunPlace
 * @fileoverview Gives the Sun's place at any shown time from the places the backend worked out
 * a day apart.
 */

import type { SunPlace } from '../../common/types/backendTypes';

/**
 * How far before the first place or after the last one the curve through them is still used.
 * Farther out the Sun is not drawn, rather than drawn in the wrong place.
 */
export const SUN_REACH_MS = 10 * 24 * 60 * 60 * 1000;

/**
 * Gives the Sun's place at a moment, on the curve through three places a day apart.
 *
 * @param {readonly SunPlace[]} places The places, equally spaced in time, earliest first.
 * @param {number} timeMs The moment, in milliseconds since 1970.
 * @returns {{ ra: number; dec: number } | null} Right ascension (0 to 360) and declination in
 *   degrees, or null when the places do not cover the moment.
 */
export function sunAt(places: readonly SunPlace[], timeMs: number): { ra: number; dec: number } | null {
  if (places.length !== 3) return null;
  const [before, middle, after] = places;
  if (timeMs < before.at_unix_ms - SUN_REACH_MS || timeMs > after.at_unix_ms + SUN_REACH_MS) return null;
  const steps = (timeMs - middle.at_unix_ms) / (after.at_unix_ms - middle.at_unix_ms);
  /**
   * Fits one coordinate.
   *
   * @param {number} first How far from the middle value it is one step before.
   * @param {number} last How far from the middle value it is one step after.
   * @returns {number} How far it is from the middle value at the moment.
   */
  const change = (first: number, last: number): number => (
    (steps * (last - first)) / 2 + (steps * steps * (last + first)) / 2
  );
  /**
   * Gives the short way round from the middle right ascension, so 0 h is no jump.
   *
   * @param {number} ra A right ascension in degrees.
   * @returns {number} The turn from the middle one, from -180 to 180.
   */
  const turn = (ra: number): number => ((((ra - middle.ra_deg + 180) % 360) + 360) % 360) - 180;
  const ra = middle.ra_deg + change(turn(before.ra_deg), turn(after.ra_deg));
  return {
    ra: ((ra % 360) + 360) % 360,
    dec: middle.dec_deg + change(before.dec_deg - middle.dec_deg, after.dec_deg - middle.dec_deg),
  };
}
