/**
 * @fileoverview Tests of how Planetarium stars look: brightness and size spread over the
 * stars in the view, the user's own library stars drawn as filled dots like catalog stars (2D fallback), and each star drawn once.
 */

import { describe, expect, it, vi } from 'vitest';
import {
  computeLimitingMagnitude, computeMagnitudeScale, dropShadowedCatalogStars, computeSourceBrightness,
  MIN_MAGNITUDE_SPREAD, StarOverlay, STAR_BRIGHTEST_MARKER_RADIUS_PX,
  STAR_MARKER_RADIUS_PX, STAR_MAX_BRIGHTNESS, STAR_MIN_BRIGHTNESS, starMarkerRadius,
} from '../layers/StarOverlay';
import type { DrawableStar } from '../layers/StarOverlay';
import {
  dropCatalogStarsOnLibraryStars, dropDeepStarsOnBrightStars, LIBRARY_STAR_MATCH_RADIUS_ARCSEC,
} from '../utils/starDedupe';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';

/**
 * Makes a star source.
 * @param id The id.
 * @param extra Fields to set.
 * @returns The source.
 */
function star(id: string, extra: Partial<PlanetariumSource> = {}): PlanetariumSource {
  return { id, ra: 10, dec: 20, name: id, type: 'star', has_spectra: false, has_photometry: false, ...extra };
}

/**
 * Makes an on-screen star with a real catalog magnitude.
 * @param magnitude The magnitude.
 * @returns The drawable star.
 */
function drawable(magnitude: number): DrawableStar {
  return { source: star(`m${magnitude}`, { magnitude, has_catalog_magnitude: true, catalog_source: 'hipparcos' }), x: 5, y: 5 };
}

describe('brightness and size over the view', () => {
  const limit = computeLimitingMagnitude(10); // about 9.5
  const stars = [drawable(1), drawable(4), drawable(7), drawable(limit)];
  const scale = computeMagnitudeScale(stars, limit);

  /** The brightest star in view is full strength and biggest, the limit star is at the floor and smallest. */
  it('spreads strength and radius from the brightest star to the limiting magnitude', () => {
    const [brightest, , , faintest] = stars.map((entry) => entry.source);
    expect(computeSourceBrightness(brightest, 10, scale)).toBeCloseTo(STAR_MAX_BRIGHTNESS, 5);
    expect(computeSourceBrightness(faintest, 10, scale)).toBeCloseTo(STAR_MIN_BRIGHTNESS, 5);
    expect(starMarkerRadius(brightest, scale)).toBeCloseTo(STAR_BRIGHTEST_MARKER_RADIUS_PX, 5);
    expect(starMarkerRadius(faintest, scale)).toBeCloseTo(STAR_MARKER_RADIUS_PX, 5);
  });

  /** Stars fainter than magnitude 2.3 no longer all sit at the floor: they differ. */
  it('tells apart stars that used to share the floor', () => {
    const fourth = stars[1].source;
    const seventh = stars[2].source;
    expect(computeSourceBrightness(fourth, 10, scale)).toBeGreaterThan(computeSourceBrightness(seventh, 10, scale));
    expect(starMarkerRadius(fourth, scale)).toBeGreaterThan(starMarkerRadius(seventh, scale));
    expect(starMarkerRadius(seventh, scale)).toBeGreaterThanOrEqual(STAR_MARKER_RADIUS_PX);
  });

  /** A view with only faint stars still spreads over at least one magnitude. */
  it('keeps a minimum spread when the view has only stars near the limit', () => {
    const faintScale = computeMagnitudeScale([drawable(limit - 0.1)], limit);
    expect(faintScale.faintest - faintScale.brightest).toBeGreaterThanOrEqual(MIN_MAGNITUDE_SPREAD);
  });

  /** The scale follows the view: the same star is weaker when a brighter one is in view. */
  it('rescales when a brighter star enters the view', () => {
    const wide = computeMagnitudeScale([drawable(1), drawable(5)], limit);
    const narrow = computeMagnitudeScale([drawable(4), drawable(5)], limit);
    const fifth = drawable(5).source;
    expect(computeSourceBrightness(fifth, 10, narrow)).toBeGreaterThan(computeSourceBrightness(fifth, 10, wide));
  });
});

describe('the user\'s own library stars look like catalog stars', () => {
  /** A library star is sized from the view's magnitude scale exactly like a catalog star of the same magnitude. */
  it('gives a library star the same size and brightness as a catalog star', () => {
    const limit = computeLimitingMagnitude(10);
    const scale = computeMagnitudeScale([drawable(1), drawable(5)], limit);
    const mine = star('mine', { magnitude: 3, has_catalog_magnitude: true });
    const hip = star('hip', { magnitude: 3, has_catalog_magnitude: true, catalog_source: 'hipparcos' });
    expect(starMarkerRadius(mine, scale)).toBe(starMarkerRadius(hip, scale));
    expect(computeSourceBrightness(mine, 10, scale)).toBe(computeSourceBrightness(hip, 10, scale));
  });

  /** The 2D fallback fills a library star and a catalog star as dots; nothing is stroked. */
  it('draws a library star as a filled dot, never a stroked ring', () => {
    const context = { beginPath: vi.fn(), arc: vi.fn(), fill: vi.fn(), stroke: vi.fn(), fillStyle: '', strokeStyle: '', lineWidth: 0 };
    const sources = [
      star('mine', { ra: 100, dec: 0, magnitude: 5, has_catalog_magnitude: true }),
      star('hip', { ra: 100.5, dec: 0, magnitude: 5, has_catalog_magnitude: true, catalog_source: 'hipparcos' }),
    ];
    const projectionContext = {
      sources, width: 800, height: 600, fov: 10, showStars: true, showMyStars: true, selectedTargetId: undefined,
      centerAlt: 0, showEnvironment: false,
      projectCoords: (ra: number) => ({ x: ra * 4, y: 300, visible: true }),
      getRaDec: () => ({ ra: 0, dec: 0 }),
    } as any;
    new StarOverlay().draw(context as unknown as CanvasRenderingContext2D, projectionContext);
    expect(context.fill).toHaveBeenCalledTimes(2);
    expect(context.stroke).not.toHaveBeenCalled();
  });
});

describe('each star is drawn once', () => {
  const arcsec = 1 / 3600;

  /** A catalog star within 2 arcseconds of a library star is dropped; the library star stays. */
  it('drops a catalog star within the match radius of a library star', () => {
    const mine = star('mine', { ra: 50, dec: 30 });
    const hip = star('hip', { ra: 50 + (1.5 * arcsec) / Math.cos((30 * Math.PI) / 180), dec: 30, catalog_source: 'hipparcos' });
    const kept = dropCatalogStarsOnLibraryStars([mine, hip]);
    expect(kept.map((entry) => entry.id)).toEqual(['mine']);
  });

  /** Beyond the radius both stay. */
  it('keeps a catalog star farther than the match radius', () => {
    const mine = star('mine', { ra: 50, dec: 30 });
    const hip = star('hip', { ra: 50, dec: 30 + (LIBRARY_STAR_MATCH_RADIUS_ARCSEC + 1) * arcsec, catalog_source: 'hipparcos' });
    const result = dropCatalogStarsOnLibraryStars([mine, hip]);
    expect(result).toHaveLength(2);
  });

  /** Matches across the 0/360 degree RA seam and near the pole work, and deep catalog stars count too. */
  it('matches across the RA seam and removes deep catalog duplicates', () => {
    const mine = star('mine', { ra: 359.99999, dec: 10 });
    const gaia = star('gaia', { ra: 0.00001, dec: 10, catalog_source: 'deep_stars' });
    expect(dropCatalogStarsOnLibraryStars([mine, gaia]).map((entry) => entry.id)).toEqual(['mine']);
  });

  /** Two library stars, a catalog star with no library star near, and a target are never removed. */
  it('removes nothing else', () => {
    const sources = [
      star('a', { ra: 1, dec: 1 }), star('b', { ra: 1, dec: 1 }),
      star('hip', { ra: 80, dec: -20, catalog_source: 'hipparcos' }),
      { ...star('M 1', { ra: 1, dec: 1 }), type: 'target' as const },
    ];
    expect(dropCatalogStarsOnLibraryStars(sources)).toBe(sources);
  });
});

describe('a catalog star is dropped only when its library twin is drawn', () => {
  /**
   * Draws one library star on top of one Hipparcos star and returns the fill and stroke counts.
   * @param showMyStars The Measured Stars switch.
   * @returns How many dots were filled and how many shapes were stroked.
   */
  function drawTwins(showMyStars: boolean) {
    const context = { beginPath: vi.fn(), arc: vi.fn(), fill: vi.fn(), stroke: vi.fn(), fillStyle: '', strokeStyle: '', lineWidth: 0 };
    const sources = [
      star('mine', { ra: 100, dec: 0, magnitude: 5, has_catalog_magnitude: true }),
      star('hip', { ra: 100, dec: 0, magnitude: 5, has_catalog_magnitude: true, catalog_source: 'hipparcos' }),
    ];
    const projectionContext = {
      sources, width: 800, height: 600, fov: 10, showStars: true, showMyStars, selectedTargetId: undefined,
      centerAlt: 0, showEnvironment: false,
      projectCoords: (ra: number) => ({ x: ra * 4, y: 300, visible: true }),
      getRaDec: () => ({ ra: 0, dec: 0 }),
    } as any;
    new StarOverlay().draw(context as unknown as CanvasRenderingContext2D, projectionContext);
    return { dots: context.fill.mock.calls.length, strokes: context.stroke.mock.calls.length };
  }

  /** With Measured Stars on, the pair is drawn once, as one dot. */
  it('draws one dot when Measured Stars is on', () => {
    expect(drawTwins(true)).toEqual({ dots: 1, strokes: 0 });
  });

  /** With Measured Stars off, the catalog twin is still drawn, also as one dot. */
  it('draws the catalog star when Measured Stars is off', () => {
    expect(drawTwins(false)).toEqual({ dots: 1, strokes: 0 });
  });

  /** A library star that is not in the list leaves the catalog star alone. */
  it('keeps every star when no library star is in the list', () => {
    const only: DrawableStar[] = [{ source: star('hip', { catalog_source: 'hipparcos' }), x: 1, y: 1 }];
    expect(dropShadowedCatalogStars(only)).toBe(only);
  });
});

describe('a bright star in the deep catalog too', () => {
  const arcsec = 1 / 3600;

  /**
   * Makes a star of a catalog layer.
   * @param id The id.
   * @param catalog The catalog driver.
   * @param magnitude The magnitude.
   * @param offsetArcsec How far north of the first star it lies.
   * @returns The source.
   */
  const catalogStar = (id: string, catalog: string, magnitude: number, offsetArcsec = 0): PlanetariumSource =>
    star(id, { dec: 20 + offsetArcsec * arcsec, magnitude, catalog_source: catalog });

  /** The bright star is kept, also when the star has moved since its position was measured. */
  it('drops the deep twin and keeps the bright star', () => {
    const bright = catalogStar('HIP_1', 'hipparcos', 5.2);
    const twin = catalogStar('Gaia DR3 1', 'deep_stars', 4.9, 40);
    const other = catalogStar('Gaia DR3 2', 'deep_stars', 12, 1);
    expect(dropDeepStarsOnBrightStars([twin, other], [bright]).map((entry) => entry.id)).toEqual(['Gaia DR3 2']);
  });

  /** Of a close pair with one bright entry, only the nearer of the brighter star goes. */
  it('takes away one deep star for one bright star', () => {
    const bright = catalogStar('HIP_1', 'hipparcos', 3);
    const fainter = catalogStar('Gaia DR3 2', 'deep_stars', 4.5, 2);
    const twin = catalogStar('Gaia DR3 1', 'deep_stars', 3, 8);
    expect(dropDeepStarsOnBrightStars([fainter, twin], [bright]).map((entry) => entry.id)).toEqual(['Gaia DR3 2']);
  });

  /** A star too far off, or too faint to be the bright star, is another star. */
  it('keeps a distant or much fainter neighbor, in the same list', () => {
    const bright = catalogStar('HIP_1', 'hipparcos', 3);
    const deep = [catalogStar('Gaia DR3 1', 'deep_stars', 3, 61), catalogStar('Gaia DR3 2', 'deep_stars', 5.6, 5)];
    expect(dropDeepStarsOnBrightStars(deep, [bright])).toBe(deep);
    expect(dropDeepStarsOnBrightStars(deep, [])).toBe(deep);
  });
});
