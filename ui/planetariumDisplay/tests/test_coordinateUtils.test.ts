/**
 * @fileoverview Tests that coordinate text is turned into degrees the right way for RA and Dec.
 */

import { describe, expect, it } from 'vitest';
import { safeParse } from '../utils/coordinateUtils';

describe('safeParse', () => {
  /** A spaced Dec given as degrees is not mistaken for an RA in hours. */
  it('keeps a spaced Dec in degrees when told it is not an RA', () => {
    expect(safeParse('22 43 16.31', false)).toBeCloseTo(22.7212, 3);
  });

  /** A spaced RA is read as hours and returned in degrees. */
  it('reads a spaced RA as hours', () => {
    expect(safeParse('19 59 36.36', true)).toBeCloseTo(299.9015, 3);
  });

  /** With no hint, a spaced string is still taken for an RA, as before. */
  it('infers an RA from a spaced string when no hint is given', () => {
    expect(safeParse('19 59 36.36')).toBeCloseTo(299.9015, 3);
  });
});
