/**
 * @fileoverview Checks the projectors of fixed sky points and of Alt/Az points, the test that skips
 * a patch of sky out of view, the horizon test used while the camera follows the sky, and the mesh a
 * picture is drawn with during pan and zoom and at a wide view.
 */

import { describe, expect, it, vi } from 'vitest';
import * as projectionMath from '../utils/projectionMath';
import { createAltAzProjector, createSkyProjector, projectAltAz } from '../utils/projectionMath';
import { capAround, capReachesView, unitVectorFromRaDec } from '../utils/viewCull';
import { horizonCouldBeOnScreen } from '../utils/skyMotion';
import {
  buildMesh, coarseMeshStride, meshStride, COARSE_MESH_CELLS_PER_SIDE, COARSE_PICTURE_SIDE_PX,
} from '../layers/StackPictureOverlay';
import type { StackSkyPicture } from '../../common/types/planetariumTypes';

describe('createSkyProjector', () => {
  /**
   * A fixed sky point projected from its direction lands where the altitude and azimuth math puts it,
   * with the same altitude and the same "visible", all over the sky and at wide and tight views.
   */
  it('gives the same points as getAltAz followed by projectAltAz', () => {
    const cameras = [[52.5, 310, 90], [5, 0.2, 20], [89.5, 180, 2], [-30, 90, 135], [40, 200, 0.2]];
    for (const [centerAlt, centerAz, fov] of cameras) {
      for (const [lst, latitude] of [[0, 45.7], [123.4, -33], [359.9, 0]]) {
        const project = createSkyProjector(centerAlt, centerAz, fov, 1543, 909, lst, latitude);
        for (let ra = 0; ra < 360; ra += 17) {
          for (let dec = -88; dec <= 88; dec += 11) {
            const { alt, az } = projectionMath.getAltAz(ra, dec, lst, latitude);
            const expected = projectAltAz(alt, az, centerAlt, centerAz, fov, 1543, 909);
            const point = project(unitVectorFromRaDec(ra, dec));
            expect(point.alt).toBeCloseTo(alt, 6);
            expect(point.visible).toBe(expected.visible);
            // Far behind the viewer the projection runs off to huge numbers; near the view it must agree.
            if (expected.visible) {
              expect(point.x).toBeCloseTo(expected.x, 4);
              expect(point.y).toBeCloseTo(expected.y, 4);
            }
          }
        }
      }
    }
  });
});

describe('skipping a patch of sky', () => {
  /** A patch is skipped only when none of it can be on screen. */
  it('keeps a patch that reaches the view and drops one that does not', () => {
    const viewMiddle = unitVectorFromRaDec(100, 0);
    const viewRadius = (10 * Math.PI) / 180;
    const around = (ra: number, halfWidth: number) => capAround(
      unitVectorFromRaDec(ra, 0), [unitVectorFromRaDec(ra - halfWidth, 0), unitVectorFromRaDec(ra + halfWidth, 0)],
    );
    expect((around(100, 3).radius * 180) / Math.PI).toBeCloseTo(3, 6);
    expect(capReachesView(around(100, 3), viewMiddle, viewRadius)).toBe(true);
    // Its middle is 12 degrees off and it reaches 3 back: its edge is in the view.
    expect(capReachesView(around(112, 3), viewMiddle, viewRadius)).toBe(true);
    expect(capReachesView(around(114, 3), viewMiddle, viewRadius)).toBe(false);
    expect(capReachesView(around(280, 3), viewMiddle, Math.PI)).toBe(true);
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

  /** A picture that is small on screen needs few cells; a large one keeps its full grid. */
  it('sizes the mesh to the picture on screen', () => {
    expect(meshStride(16, 10, false)).toBe(4);
    expect(meshStride(16, COARSE_PICTURE_SIDE_PX, false)).toBe(4);
    expect(meshStride(16, COARSE_PICTURE_SIDE_PX + 1, false)).toBe(2);
    expect(meshStride(16, 2 * COARSE_PICTURE_SIDE_PX + 1, false)).toBe(1);
    expect(meshStride(16, 5000, true)).toBe(4);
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
