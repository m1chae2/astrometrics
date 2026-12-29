/**
 * @fileoverview Library stars stay drawn at every zoom: the draw rule, density cap, shadow rule,
 * brightness and size are run on a library star field at several fields of view.
 */
import { describe, expect, it } from 'vitest';
import {
  computeLimitingMagnitude, computeMagnitudeScale, computeSourceBrightness, dropShadowedCatalogStars,
  isDisplayableStar, limitStarDensity, starMarkerRadius,
} from '../layers/StarOverlay';
import type { DrawableStar } from '../layers/StarOverlay';

/**
 * Builds library stars the way the backend sends them.
 *
 * @param count How many stars.
 * @param magnitude Catalog magnitude, or null for none.
 * @returns The stars, as drawable stars at spread-out screen places.
 */
function libraryStars(count: number, magnitude: number | null): DrawableStar[] {
  return Array.from({ length: count }, (_, index) => ({
    source: {
      id: `lib-${magnitude}-${index}`, name: 'lib', ra: 299.9 + index * 0.001, dec: 22.7, type: 'star',
      magnitude: magnitude ?? 0, has_catalog_magnitude: magnitude !== null, has_spectra: false, has_photometry: false,
    } as DrawableStar['source'],
    x: 100 + index, y: 100,
  }));
}

describe('library stars at every zoom', () => {
  for (const withMagnitude of [null, 9, 13]) {
    for (const fov of [8.5, 4, 1.5, 0.5]) {
      it(`draws library stars (magnitude ${withMagnitude}) at ${fov} degrees`, () => {
        const limit = computeLimitingMagnitude(fov);
        const stars = libraryStars(20, withMagnitude);
        const shown = stars.filter(({ source }) => isDisplayableStar(source, true, true, limit, fov));
        const drawn = limitStarDensity(dropShadowedCatalogStars(shown), 1920, 1000);
        const scale = computeMagnitudeScale(drawn, limit);
        const expectedShown = withMagnitude === null || withMagnitude <= limit;
        expect(drawn.length).toBe(expectedShown ? 20 : 0);
        for (const { source } of drawn) {
          const brightness = computeSourceBrightness(source, fov, scale);
          expect(Number.isFinite(brightness) && brightness > 0).toBe(true);
          expect(starMarkerRadius(source, scale)).toBeGreaterThan(1);
        }
      });
    }
  }
});

describe('renderer at M 27 across zoom', () => {
  /**
   * Counts the star dots the renderer builds for library stars around one target.
   *
   * @param fov The field of view in degrees.
   * @param magnitude The stars' catalog magnitude, or null for none.
   * @returns The number of star instances.
   */
  async function dotsAt(fov: number, magnitude: number | null): Promise<number> {
    const { StarFieldRenderer } = await import('../webgl/StarFieldRenderer');
    const { getAltAz, getRaDec, createAltAzProjector } = await import('../utils/projectionMath');
    const { unitVectorFromRaDec, viewCullCosine } = await import('../utils/viewCull');
    const lst = 100;
    const latitude = 45;
    const width = 1920;
    const height = 1000;
    const target = { ra: 299.9, dec: 22.7 };
    const { alt: centerAlt, az: centerAz } = getAltAz(target.ra, target.dec, lst, latitude);
    const project = createAltAzProjector(centerAlt, centerAz, fov, width, height);
    const center = getRaDec(centerAlt, centerAz, lst, latitude);
    const centerVector = unitVectorFromRaDec(center.ra, center.dec);
    const cull = viewCullCosine(width, height, fov);
    const sources = Array.from({ length: 600 }, (_, index) => ({
      id: `lib-${index}`, name: 'lib', type: 'star',
      ra: target.ra + ((index % 25) - 12) * 0.02, dec: target.dec + (Math.floor(index / 25) - 12) * 0.02,
      magnitude: magnitude === null ? 0 : magnitude + (index % 5) * 0.4, hasCatalogMagnitude: magnitude !== null,
      hasSpectra: false, hasPhotometry: false,
    }));
    const renderer = Object.create(StarFieldRenderer.prototype) as any;
    renderer.starInstanceData = new Float32Array(0);
    renderer.starInstanceCount = 0;
    renderer.rebuildStarInstanceData({
      width, height, fov, centerAlt, centerAz, lst, observerLat: latitude, sources, targets: [],
      showStars: true, showMyStars: true, showEnvironment: false, selectedTargetId: 'M 27',
      projectObject: (object: { ra: number; dec: number }) => {
        const v = unitVectorFromRaDec(object.ra, object.dec);
        if (v.x * centerVector.x + v.y * centerVector.y + v.z * centerVector.z < cull) {
          return { x: NaN, y: NaN, visible: false, alt: NaN };
        }
        const place = getAltAz(object.ra, object.dec, lst, latitude);
        const point = project(place.alt, place.az);
        return { ...point, alt: place.alt };
      },
    });
    return renderer.starInstanceCount as number;
  }

  for (const magnitude of [null, 11]) {
    it(`keeps library stars (magnitude ${magnitude}) drawn at 1.0, 1.5 and 3.9 degrees`, async () => {
      const wide = await dotsAt(3.9, magnitude);
      expect(wide).toBeGreaterThan(50);
      expect(await dotsAt(1.5, magnitude)).toBeGreaterThan(20);
      expect(await dotsAt(1.0, magnitude)).toBeGreaterThan(10);
    });
  }
});

describe('density cap', () => {
  it('keeps the library stars when a deep catalog fills a 1.5 degree view', () => {
    const catalog: DrawableStar[] = Array.from({ length: 5000 }, (_, index) => ({
      source: {
        id: `gaia-${index}`, name: 'g', ra: 10 + index * 0.0001, dec: 20, type: 'star', catalog_source: 'deep_stars',
        magnitude: 9 + (index % 40) / 10, has_catalog_magnitude: true, has_spectra: false, has_photometry: false,
      } as DrawableStar['source'],
      x: index % 1900, y: 50,
    }));
    const own = [...libraryStars(40, null), ...libraryStars(40, 12.5)];
    const drawn = limitStarDensity([...catalog, ...own], 1920, 1000);
    expect(drawn.filter(({ source }) => source.id.startsWith('lib-')).length).toBe(80);
    expect(drawn.length).toBeLessThanOrEqual(Math.round(1920 * 1000 / 1e6 * 800));
  });
});
