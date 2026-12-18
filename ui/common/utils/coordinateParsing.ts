/**
 * @module coordinateParsing
 * @fileoverview Parses the coordinate text the library stores for targets and stars
 * (decimal or sexagesimal) into decimal degrees. Shared by the Planetarium and the
 * Astronomy Manager star list.
 */

/**
 * Parses a coordinate value that may be a plain number, decimal string, or
 * sexagesimal string (H M S or D M S formats) into decimal degrees.
 *
 * @param {number | string | null | undefined} value - Raw input value from the backend or user input.
 * @param {boolean} [assumeRA] - True forces RA treatment (parsed hours become degrees); false forces
 *   degrees, so a spaced Dec such as "22 43 16.3" is not taken for an RA; left out, a string with an
 *   h or with spaces and no degree sign is taken for an RA.
 * @returns {number} Parsed decimal degree value, or 0 on failure.
 */
export const safeParse = (value: any, assumeRA?: boolean): number => {
  if (value === null || value === undefined) return 0;
  if (typeof value === 'number') return assumeRA ? value * 15.0 : value;
  const str = String(value).trim();
  if (!str) return 0;

  // Plain decimal representation
  if (/^-?\d+(\.\d+)?$/.test(str)) {
    const num = parseFloat(str);
    return assumeRA ? num * 15.0 : num;
  }

  // Sexagesimal: extract numeric components
  const parts = str.match(/-?\d+(\.\d+)?/g);
  if (!parts || parts.length === 0) return 0;

  const first = parseFloat(parts[0]);
  const min = parts.length > 1 ? parseFloat(parts[1]) : 0;
  const sec = parts.length > 2 ? parseFloat(parts[2]) : 0;

  const sign = first < 0 || Object.is(first, -0) ? -1 : 1;
  const absFirst = Math.abs(first);

  const decimalValue = absFirst + min / 60.0 + sec / 3600.0;
  const finalValue = decimalValue * sign;

  const isRA = assumeRA ?? (/h/i.test(str) || (!/°|d/i.test(str) && str.includes(' ')));
  if (isRA) {
    return finalValue * 15.0;
  }
  return finalValue;
};
