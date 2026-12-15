/**
 * @file test_starSelection.test.ts
 * @description Tests that the selected star is saved with its target: it reads back on that target only,
 * never on another target, and text saved before the target was kept selects nothing.
 */
import { describe, expect, it } from 'vitest';
import { encodeStarSelection, starSelectedOn } from '../utils/starSelection';

describe('star selection per target', () => {
  /**
   * A star picked on NGC 7331 is selected there and nowhere else.
   */
  it('selects the star only on the target it was picked on', () => {
    const saved = encodeStarSelection('NGC 7331', 'Gaia DR3 1903906917252698752');
    expect(starSelectedOn(saved, 'NGC 7331')).toBe('Gaia DR3 1903906917252698752');
    expect(starSelectedOn(saved, 'M 57')).toBeNull();
  });

  /**
   * Missing parts, nothing saved and the old target-less text all select nothing.
   */
  it('selects nothing for missing parts or old saved text', () => {
    expect(encodeStarSelection(null, 'HD 1')).toBeNull();
    expect(encodeStarSelection('M 57', null)).toBeNull();
    expect(starSelectedOn(null, 'M 57')).toBeNull();
    expect(starSelectedOn('Gaia DR3 1903906917252155136', 'NGC 7331')).toBeNull();
    expect(starSelectedOn(encodeStarSelection('M 57', 'HD 1'), null)).toBeNull();
  });
});
