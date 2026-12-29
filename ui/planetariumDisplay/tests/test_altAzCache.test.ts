/**
 * @fileoverview Checks the altitude/azimuth cache, the per-camera projector, the horizon test
 * used while the camera follows the sky, and the coarse picture mesh used during pan and zoom.
 */

import { describe, expect, it, vi } from 'vitest';
import { AltAzCache } from '../utils/altAzCache';
import * as projectionMath from '../utils/projectionMath';
import { createAltAzProjector, projectAltAz } from '../utils/projectionMath';
import { horizonCouldBeOnScreen } from '../utils/skyMotion';
import { buildMesh, coarseMeshStride, COARSE_MESH_CELLS_PER_SIDE } from '../layers/StackPictureOverlay';
import type { StackSkyPicture } from '../../common/types/planetariumTypes';

describe('AltAzCache', () => {
  /** A second look-up for the same time and latitude does not repeat the trig. */
  it('reuses an answer while the time and latitude stay the same', () => {
    const cache = new AltAzCache();
    const star = { ra: 10, dec: 20 };
    const first = cache.lookup(star, 100, 45);
    const second = cache.lookup(star, 100, 45);
    expect(second).toBe(first);
    expect(first).toMatchObject(projectionMath.getAltAz(10, 20, 100, 45));
  });

  /** A new time, latitude or position forces a fresh answer. */
  it('works the answer out again when time, latitude or the object changes', () => {
    const cache = new AltAzCache();
    const star = { ra: 10, dec: 20 };
    const first = cache.lookup(star, 100, 45);
    expect(cache.lookup(star, 100.5, 45)).not.toBe(first);
    const secondTime = cache.lookup(star, 100.5, 45);
    expect(cache.lookup(star, 100.5, 46)).not.toBe(secondTime);
    const secondLatitude = cache.lookup(star, 100.5, 46);
    star.ra = 11;
    expect(cache.lookup(star, 100.5, 46)).not.toBe(secondLatitude);
    expect(cache.lookup({ ra: 11, dec: 20 }, 100.5, 46)).toMatchObject(cache.lookup(star, 100.5, 46));
  });
});

describe('createAltAzProjector', () => {
  /** The per-camera projector gives exactly the numbers projectAltAz gives. */
  it('matches projectAltAz for points around the camera', () => {
    const project = createAltAzProjector(52.5, 310, 3, 1600, 1000);
    for (const [alt, az] of [[52.5, 310], [53, 311], [-10, 20], [89, 180], [30, 359.9]]) {
      expect(project(alt, az)).toEqual(projectAltAz(alt, az, 52.5, 310, 3, 1600, 1000));
    }
  });
});

describe('horizonCouldBeOnScreen', () => {
  /** A tight view far above the horizon cannot show it. */
  it('is false for a 0.1 degree view at 60 degrees altitude', () => {
    expect(horizonCouldBeOnScreen(60, 1600, 1000, 1000 / 0.1)).toBe(false);
  });
  /** A wide view, or one at the horizon, can. */
  it('is true near the horizon, for wide views and for an unmeasured canvas', () => {
    expect(horizonCouldBeOnScreen(1, 1600, 1000, 1000 / 0.1)).toBe(true);
    expect(horizonCouldBeOnScreen(30, 1600, 1000, 1000 / 90)).toBe(true);
    expect(horizonCouldBeOnScreen(60, 0, 0, 0)).toBe(true);
  });
});

describe('coarse picture mesh', () => {
  const picture = {
    width: 1000, height: 800, grid_size: 9,
    grid: Array.from({ length: 81 }, (_, index) => [index % 9, Math.floor(index / 9)]),
  } as unknown as StackSkyPicture;
  const screen = picture.grid.map(([x, y]) => ({ x: x * 10, y: y * 10 }));

  /** An 8-cell grid is merged 2 to 1, leaving the allowed number of cells. */
  it('picks a stride that divides the grid', () => {
    expect(coarseMeshStride(8)).toBe(2);
    expect(coarseMeshStride(16)).toBe(4);
    expect(coarseMeshStride(3)).toBe(1);
    expect(8 / coarseMeshStride(8)).toBeLessThanOrEqual(COARSE_MESH_CELLS_PER_SIDE);
  });

  /** The coarse mesh has fewer triangles and still ends on the picture's far corner. */
  it('builds fewer triangles that cover the same picture', () => {
    const full = buildMesh(picture, screen);
    const coarse = buildMesh(picture, screen, coarseMeshStride(8));
    expect(full).toHaveLength(2 * 8 * 8);
    expect(coarse).toHaveLength(2 * 4 * 4);
    const farthest = Math.max(...coarse.flatMap((triangle) => triangle.source.map(([u]) => u)));
    expect(farthest).toBe(1000);
  });
});
