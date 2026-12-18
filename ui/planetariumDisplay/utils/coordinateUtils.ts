/**
 * @module coordinateUtils
 * @fileoverview Shared coordinate parsing and formatting utilities for the Planetarium display.
 *
 * Consolidates safeParse, formatRA, formatDec, and formatNumber in a single location
 * so that PlanetariumDisplay, CelestialSkyMap, and PlanetariumInfoCard all use the
 * same implementation.
 */

import { safeParse } from '../../common/utils/coordinateParsing';

export { safeParse };

/**
 * Formats a Right Ascension value in decimal degrees as a sexagesimal string (H M S).
 *
 * @param {number | string} ra - RA in decimal degrees.
 * @returns {string} Formatted string such as "12h 34m 56.7s".
 */
export const formatRA = (ra: any): string => {
  const raNum = safeParse(ra);
  const raHours = raNum / 15.0;
  const h = Math.floor(raHours);
  const m = Math.floor((raHours - h) * 60.0);
  const s = ((raHours - h - m / 60.0) * 3600.0).toFixed(1);
  return `${h}h ${m}m ${s}s`;
};

/**
 * Formats a Declination value in decimal degrees as a sexagesimal string (D M S).
 *
 * @param {number | string} dec - Dec in decimal degrees.
 * @returns {string} Formatted string such as "+45° 12' 34.5"".
 */
export const formatDec = (dec: any): string => {
  const decNum = safeParse(dec);
  const sign = decNum >= 0 ? '+' : '-';
  const absDec = Math.abs(decNum);
  const d = Math.floor(absDec);
  const m = Math.floor((absDec - d) * 60.0);
  const s = ((absDec - d - m / 60.0) * 3600.0).toFixed(1);
  return `${sign}${d}° ${m}' ${s}"`;
};

/**
 * Safely formats a numeric value to a fixed number of decimal places,
 * returning '--' when the value is absent or non-numeric.
 *
 * @param {number | string | null | undefined} value - Raw value to format.
 * @param {number} decimals - Number of decimal places. Defaults to 2.
 * @returns {string} Formatted string or '--' if the value is absent or non-numeric.
 */
export const formatNumber = (value: any, decimals: number = 2): string => {
  if (value === null || value === undefined || value === '') return '--';
  const num = typeof value === 'number' ? value : parseFloat(value);
  return isNaN(num) ? '--' : num.toFixed(decimals);
};
