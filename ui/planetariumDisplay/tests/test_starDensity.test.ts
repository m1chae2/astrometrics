/**
 * @fileoverview Tests of the one star-density rule every Planetarium star layer follows: a
 * magnitude limit that tightens with the view, and at most a fixed number of dots per screen
 * area, brightest first, always keeping the selected star.
 */

import { describe, expect, it } from 'vitest';
import {
  CATALOG_STAR_DEFAULT_MAGNITUDE, computeLimitingMagnitude, dropShadowedCatalogStars, limitStarDensity,
  MAX_STARS_PER_MEGAPIXEL,
} from '../layers/StarOverlay';
import type { DrawableStar } from '../layers/StarOverlay';

/**
 * Makes on-screen stars with magnitudes 1, 2, 3, ...
 * @param count How many.
 * @returns The stars.
 */
function stars(count: number): DrawableStar[] {
  return Array.from({ length: count }, (_, index) => ({
    source: { id: `star ${index}`, ra: 1, dec: 1, name: '', type: 'star', magnitude: 1 + index / 100, has_catalog_magnitude: true, has_spectra: false, has_photometry: false },
    x: 10,
    y: 10,
  }));
}

describe('star density rule', () => {
  /** The limit tightens with the view: sparse wide, deeper when zoomed in. */
  it('lets fainter stars in only as the view narrows', () => {
    expect(computeLimitingMagnitude(90)).toBeCloseTo(6, 5);
    expect(computeLimitingMagnitude(15)).toBeLessThan(10);
    expect(computeLimitingMagnitude(2)).toBeGreaterThan(computeLimitingMagnitude(15));
    expect(computeLimitingMagnitude(0.5)).toBeGreaterThan(computeLimitingMagnitude(2));
  });

  /** A crowded screen keeps only the brightest, up to the per-area cap. */
  it('keeps the brightest stars up to the cap', () => {
    const cap = Math.round(1 * MAX_STARS_PER_MEGAPIXEL); // a 1000 x 1000 screen
    const drawn = limitStarDensity(stars(cap + 500), 1000, 1000);
    expect(drawn).toHaveLength(cap);
    expect(Math.max(...drawn.map((star) => star.source.magnitude as number))).toBeLessThan(1 + cap / 100);
  });

  /** The selected star is kept even when it is the faintest. */
  it('always keeps the selected star', () => {
    const all = stars(MAX_STARS_PER_MEGAPIXEL + 100);
    const faintest = all[all.length - 1].source.id;
    const drawn = limitStarDensity(all, 1000, 1000, faintest);
    expect(drawn.some((star) => star.source.id === faintest)).toBe(true);
  });

  /**
   * A catalog-layer star with no magnitude ranks at the same default magnitude the drawing rule
   * gives it, so it is kept ahead of fainter stars. One of the user's own stars is kept before any catalog star, so a dense
   * catalog cannot push it off the sky.
   */
  it('ranks a catalog star with no magnitude at the default magnitude', () => {
    // Magnitudes 1 to 1 + count/100: the cap falls well past the default magnitude.
    const count = MAX_STARS_PER_MEGAPIXEL + 100;
    expect(1 + MAX_STARS_PER_MEGAPIXEL / 100).toBeGreaterThan(CATALOG_STAR_DEFAULT_MAGNITUDE);
    const catalogStar: DrawableStar = {
      source: { id: 'hip', ra: 1, dec: 1, name: '', type: 'star', catalog_source: 'hipparcos', has_spectra: false, has_photometry: false },
      x: 10, y: 10,
    };
    const ownStar: DrawableStar = {
      source: { id: 'own', ra: 1, dec: 1, name: '', type: 'star', has_spectra: false, has_photometry: false },
      x: 10, y: 10,
    };
    const catalogStars = stars(count).map((star) => ({ ...star, source: { ...star.source, catalog_source: 'hipparcos' as const } }));
    const drawn = limitStarDensity([...catalogStars, catalogStar, ownStar], 1000, 1000);
    expect(drawn.some((star) => star.source.id === 'hip')).toBe(true);
    expect(drawn.some((star) => star.source.id === 'own')).toBe(true);
  });

  /**
   * The pick sorts only the stars it takes. The result must be that of sorting them all by brightness
   * and cutting the list: the same stars in the same order, ties keeping the order they came in.
   */
  it('gives what a full sort and cut would give, ties included', () => {
    const mixed: DrawableStar[] = stars(MAX_STARS_PER_MEGAPIXEL * 3).map((star, index) => ({
      ...star,
      source: {
        ...star.source,
        magnitude: (index * 7919) % 13,
        catalog_source: index % 5 === 0 ? undefined : ('hipparcos' as const),
      },
    }));
    /** The reference: every star sorted by magnitude, the user's own first, cut at the cap. */
    const sorted = (list: DrawableStar[]) => [...list].sort((a, b) => (a.source.magnitude as number) - (b.source.magnitude as number));
    const expected = [
      ...sorted(mixed.filter((star) => !star.source.catalog_source)),
      ...sorted(mixed.filter((star) => !!star.source.catalog_source)),
    ].slice(0, MAX_STARS_PER_MEGAPIXEL);
    expect(limitStarDensity(mixed, 1000, 1000).map((star) => star.source.id)).toEqual(expected.map((star) => star.source.id));
  });

  /** A catalog star under a library star is left out only while that library star is itself drawn. */
  it('drops a catalog star only when its library twin is on screen', () => {
    const [mine] = stars(1);
    const twin: DrawableStar = { ...mine, source: { ...mine.source, id: 'hip', catalog_source: 'hipparcos' as const } };
    const whole = [mine.source, twin.source];
    expect(dropShadowedCatalogStars([mine, twin], whole).map((star) => star.source.id)).toEqual(['star 0']);
    expect(dropShadowedCatalogStars([twin], whole).map((star) => star.source.id)).toEqual(['hip']);
  });

  /** Under the cap, nothing is dropped. */
  it('leaves a sparse screen alone', () => {
    const few = stars(10);
    expect(limitStarDensity(few, 1000, 1000)).toBe(few);
  });
});
