/**
 * @fileoverview Tests that useSourceMerging hands the sky map the bundled bright stars
 * even when the deep-star (Gaia) catalog is not installed.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';

const deepCatalog = vi.hoisted(() => ({ status: null as { complete: boolean; magnitude_limit: number } | null }));

vi.mock('../common/services/backendApi', () => ({
  callBackend: vi.fn(),
}));
vi.mock('../planetariumDisplay/hooks/usePlanetariumSources', () => ({
  usePlanetariumSources: () => ({ sources: [], loading: false, error: null }),
}));
vi.mock('../planetariumDisplay/hooks/usePlanetariumTargets', () => ({
  usePlanetariumTargets: () => ({ targets: [] }),
}));
vi.mock('../planetariumDisplay/hooks/useDeepCatalogStatus', () => ({
  useDeepCatalogStatus: () => ({ status: deepCatalog.status }),
}));

import { callBackend } from '../common/services/backendApi';
import { clearCatalogSourceCache } from '../planetariumDisplay/utils/catalogSourceCache';
import { useSourceMerging } from '../planetariumDisplay/hooks/useSourceMerging';

const mockedCallBackend = vi.mocked(callBackend);

/** A bundled bright star as the backend sends it. */
const brightStar = {
  id: 'HIP_32349', ra: 101.3, dec: -16.7, name: 'HIP 32349', magnitude: -1.44, type: 'star',
  hasSpectra: false, hasPhotometry: false, catalogSource: 'hipparcos', hasCatalogMagnitude: true,
};

describe('useSourceMerging without the deep-star catalog', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mockedCallBackend.mockReset();
    clearCatalogSourceCache();
    deepCatalog.status = null;
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('still returns the bundled bright stars when the deep-star query finds nothing', async () => {
    mockedCallBackend.mockImplementation((async (_action: string, params: { catalog_drivers: string[] }) => {
      const sources = params.catalog_drivers.includes('hipparcos') ? [brightStar] : [];
      return { sources, starsTruncated: false };
    }) as never);

    const { result } = renderHook(() => useSourceMerging(0, 0, 90, true));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });

    expect(result.current.stars.map(star => star.id)).toEqual(['HIP_32349']);
  });

  it('gives a bright star that the deep catalog holds too only once', async () => {
    const twin = { ...brightStar, id: 'Gaia DR3 1', magnitude: -1.4, catalogSource: 'deep_stars' };
    const faint = { ...brightStar, id: 'Gaia DR3 2', magnitude: 9, catalogSource: 'deep_stars' };
    mockedCallBackend.mockImplementation((async (_action: string, params: { catalog_drivers: string[] }) => ({
      sources: params.catalog_drivers.includes('hipparcos') ? [brightStar] : [twin, faint],
      starsTruncated: false,
    })) as never);

    const { result } = renderHook(() => useSourceMerging(101.3, -16.7, 1, true));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });

    expect(result.current.stars.map(star => star.id)).toEqual(['HIP_32349', 'Gaia DR3 2']);
  });

  it.each([[0.1, 18], [0.5, 16], [1, 15], [15, 10]])(
    'at a view of %s degrees asks for stars to magnitude %s, also beside a shallower deep-star catalog',
    async (fovDegrees, magnitude) => {
      deepCatalog.status = { complete: true, magnitude_limit: 16 };
      mockedCallBackend.mockResolvedValue({ sources: [], starsTruncated: false } as never);

      renderHook(() => useSourceMerging(101.3, -16.7, fovDegrees, true));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });

      const asked = mockedCallBackend.mock.calls
        .map((call) => call[1] as unknown as { catalog_drivers: string[]; magnitude_max?: number; radius_deg: number })
        .filter((params) => params.catalog_drivers.includes('deep_stars'));
      expect(asked.map((params) => params.magnitude_max)).toEqual([magnitude]);
      expect(asked[0].radius_deg).toBeCloseTo(1.5 * fovDegrees);
    },
  );
});
