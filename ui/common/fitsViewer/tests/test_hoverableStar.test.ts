/**
 * @file test_hoverableStar.test.ts
 * @description Tests that the pointer finds a named star only while it has a label on screen, and always finds
 * the small marks for unmatched detections and missed catalog stars.
 */
import { describe, expect, it } from 'vitest';
import type { AstrometryOverlayStar } from '../../services/astronomyService';
import { isHoverableStar } from '../hooks/useStarOverlay';

/** Builds an overlay star of the given match kind. */
function star(id: string, matchKind?: AstrometryOverlayStar['match_kind']): AstrometryOverlayStar {
  return { id, name: id, x: 1, y: 1, match_kind: matchKind } as AstrometryOverlayStar;
}

describe('hoverable stars', () => {
  /**
   * A named star answers only while labeled; the small marks always answer.
   */
  it('offers a named star only while it has a label', () => {
    const labeled = new Set(['Gaia DR3 1']);
    expect(isHoverableStar(star('Gaia DR3 1', 'matched'), labeled)).toBe(true);
    expect(isHoverableStar(star('Gaia DR3 2', 'matched'), labeled)).toBe(false);
    expect(isHoverableStar(star('Gaia DR3 3'), labeled)).toBe(false);
    expect(isHoverableStar(star('d-7', 'unmatched'), labeled)).toBe(true);
    expect(isHoverableStar(star('c-9', 'catalog_only'), labeled)).toBe(true);
  });
});
