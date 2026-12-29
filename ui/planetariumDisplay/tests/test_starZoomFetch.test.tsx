/**
 * @fileoverview Library stars stay in the fetched list as the view zooms in: the request the
 * sky map makes at each field of view is answered like the backend answers it (stars inside the
 * circle and at or under the magnitude limit) and the list must hold the stars the view needs.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const callBackend = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackend(...args) }));
vi.mock('../../common/utils/catalogVersionStore', () => ({ useCatalogVersion: () => 0 }));
vi.mock('../hooks/useOnlineCatalogSources', () => ({ LOCAL_CATALOG_QUERY_DEBOUNCE_MS: 0 }));

import { usePlanetariumSources } from '../hooks/usePlanetariumSources';
import { computeLimitingMagnitude } from '../layers/StarOverlay';

const CENTER = { ra: 299.9, dec: 22.7 };

/** Library stars around M 27, as the library holds them. */
const FIELD = Array.from({ length: 600 }, (_, index) => ({
  id: `lib-${index}`, name: 'lib', type: 'star',
  ra: CENTER.ra + ((index % 25) - 12) * 0.02, dec: CENTER.dec + (Math.floor(index / 25) - 12) * 0.02,
  magnitude: 9 + (index % 9) * 0.5, hasCatalogMagnitude: true,
}));

/**
 * Answers a `planetarium:get_sources` request the way the backend does.
 *
 * @param params The request's parameters.
 * @returns The stars inside the circle and under the magnitude limit.
 */
function answer(params: Record<string, number | boolean>) {
  return FIELD.filter((star) =>
    Math.hypot((star.ra - (params.ra_deg as number)) * Math.cos((22.7 * Math.PI) / 180), star.dec - (params.dec_deg as number))
      <= (params.radius_deg as number)
    && star.magnitude <= (params.magnitude_max as number));
}

describe('library stars fetched while zooming in', () => {
  afterEach(() => callBackend.mockReset());

  it('hold the stars the view needs at 1.0 and 1.5 degrees', async () => {
    callBackend.mockImplementation(async (_method: string, params: Record<string, number | boolean>) => answer(params));
    const query = (fov: number) => ({
      radius: Math.max(fov * 1.5, 0.5), magnitude: Math.ceil(computeLimitingMagnitude(fov)), include: fov <= 10,
    });
    const { result, rerender } = renderHook(
      ({ fov }) => {
        const wanted = query(fov);
        return usePlanetariumSources(CENTER.ra, CENTER.dec, wanted.radius, wanted.magnitude, wanted.include);
      },
      { initialProps: { fov: 8.5 } },
    );
    for (const fov of [8.5, 3.9, 1.5, 1.0]) {
      rerender({ fov });
      const needed = FIELD.filter((star) => star.magnitude <= computeLimitingMagnitude(fov)
        && Math.hypot((star.ra - CENTER.ra) * 0.92, star.dec - CENTER.dec) <= fov / 2).length;
      await waitFor(() => {
        const held = result.current.sources.filter((star) => star.magnitude !== undefined
          && star.magnitude <= computeLimitingMagnitude(fov)
          && Math.hypot((star.ra - CENTER.ra) * 0.92, star.dec - CENTER.dec) <= fov / 2).length;
        expect(held).toBe(needed);
      });
      expect(needed).toBeGreaterThan(0);
    }
  });
});
