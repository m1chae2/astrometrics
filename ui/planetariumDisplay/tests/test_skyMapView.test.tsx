/**
 * @fileoverview Checks that the sky map still puts things where the sky math puts them after its
 * drawing was made cheaper: the context the layers get projects like getAltAz with projectAltAz,
 * the time slider and a drag move the view, and a picture at the screen edge is drawn as before
 * while one outside the view is not projected at all.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';

const drawn: { context: any } = { context: null };
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telemetry: { ra: '-', dec: '-' }, telescopeConnection: null }),
}));
vi.mock('../webgl/StarFieldRenderer', () => ({
  StarFieldRenderer: class {
    render(projectionContext: unknown) { drawn.context = projectionContext; }
    dispose() {}
  },
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

import { CelestialSkyMap } from '../components/CelestialSkyMap';
import { StackPictureOverlay } from '../layers/StackPictureOverlay';
import type { ProjectionContext } from '../layers/overlayTypes';
import { createSkyProjector, getAltAz, getRaDec, projectAltAz } from '../utils/projectionMath';
import { calculateLST } from '../utils/siderealTime';
import { capReachesView, unitVectorFromRaDec, viewCullCosine } from '../utils/viewCull';
import type { StackSkyPicture } from '../../common/types/planetariumTypes';

const NOW = new Date('2026-11-06T06:00:00Z');
const LOCATION = { latitude: 45, longitude: -110 };

describe('what the sky map tells its layers to project', () => {
  let pendingFrame: FrameRequestCallback | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    pendingFrame = null;
    drawn.context = null;
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { pendingFrame = callback; return 1; });
    vi.stubGlobal('cancelAnimationFrame', () => { pendingFrame = null; });
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => document.body });
    HTMLCanvasElement.prototype.getBoundingClientRect = () =>
      ({ width: 1000, height: 600, left: 0, top: 0, right: 1000, bottom: 600, x: 0, y: 0, toJSON() {} }) as DOMRect;
    const stand = (): any => new Proxy(() => undefined, {
      get: (_target, key) => (key === 'measureText' ? () => ({ width: 1 }) : stand()), apply: () => stand(),
    });
    HTMLCanvasElement.prototype.getContext = (() => stand()) as any;
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  /** Runs some animation frames. */
  const runFrames = (count = 5): void => {
    for (let frame = 0; frame < count; frame += 1) {
      vi.advanceTimersByTime(1000 / 60);
      const callback = pendingFrame;
      pendingFrame = null;
      if (callback) act(() => callback(performance.now()));
    }
  };

  /** Checks a sky point against the altitude and azimuth math for the camera the layers were given. */
  const expectMathPlace = (ra: number, dec: number): { x: number; y: number } => {
    const context = drawn.context as ProjectionContext;
    const { alt, az } = getAltAz(ra, dec, context.lst, LOCATION.latitude);
    const expected = projectAltAz(alt, az, context.centerAlt, context.centerAz, context.fov, context.width, context.height);
    for (const point of [context.projectCoords(ra, dec), context.projectObject!({ ra, dec })]) {
      expect(point.x).toBeCloseTo(expected.x, 6);
      expect(point.y).toBeCloseTo(expected.y, 6);
      expect(point.alt).toBeCloseTo(alt, 6);
    }
    return context.projectCoords(ra, dec);
  };

  /** The still picture, the time slider and a drag all agree with the sky math. */
  it('follows the camera and the time slider', () => {
    // Well below the zenith, where a sideways drag moves the sky about as far as the pointer.
    const center = { ra: calculateLST(NOW, 0, LOCATION.longitude), dec: 0 };
    const view = render(
      <CelestialSkyMap
        center={center} sources={[]} targets={[]} location={LOCATION as any} showStars showFOV={false}
        showEnvironment showGrid showMyStars showConstellations={false} constellationLines={[]} showTelescope={false}
        fov={30} onFOVChange={vi.fn()} onSelectSource={vi.fn()} onRightClickSource={vi.fn()} selectedTargetId="x"
        slewRequestId={0} onCenterChange={vi.fn()}
      />,
    );
    runFrames();
    const still = expectMathPlace(center.ra + 3, 2);

    fireEvent.change(screen.getByRole('slider'), { target: { value: '60' } });
    // The slider does not wake a sleeping map: it looks again within a second.
    runFrames(90);
    const anHourOn = expectMathPlace(center.ra + 3, 2);
    // An hour turns the sky 15 degrees, which is hundreds of pixels at this zoom.
    expect(Math.hypot(anHourOn.x - still.x, anHourOn.y - still.y)).toBeGreaterThan(100);

    const canvas = view.container.querySelector('canvas')!;
    // A mouse event carries the position; the test environment's pointer events do not.
    fireEvent(canvas, new MouseEvent('pointerdown', { bubbles: true, clientX: 500, clientY: 300 }));
    fireEvent(canvas, new MouseEvent('pointermove', { bubbles: true, clientX: 600, clientY: 300 }));
    runFrames(60);
    const dragged = expectMathPlace(center.ra + 3, 2);
    expect(dragged.x - anHourOn.x).toBeGreaterThan(50);
  });
});

describe('a picture at the edge of the view', () => {
  const WIDTH = 1000;
  const HEIGHT = 600;
  const FOV = 2;
  const LST = 100;
  const LATITUDE = 45;
  /** A picture one degree across around RA 100, Dec 40, with the app's 17 by 17 grid. */
  const picture = {
    target_id: 'M 1', picture_path: '/a.jpg', picture_version: '', width: 3000, height: 3000, grid_size: 17,
    grid: Array.from({ length: 289 }, (_, index) => (
      [100.65 - (1.3 * (index % 17)) / 16, 40.5 - Math.floor(index / 17) / 16]
    )),
  } as unknown as StackSkyPicture;

  /**
   * Draws the picture for a camera and records the triangles, with the map's new shortcuts or with
   * the plain projection of RA and Dec only.
   */
  const trianglesFor = (centerRa: number, centerDec: number, hasShortcuts: boolean) => {
    const camera = getAltAz(centerRa, centerDec, LST, LATITUDE);
    const triangles: number[][] = [];
    let path: number[] = [];
    const context = {
      save: () => undefined, restore: () => undefined, transform: () => undefined, drawImage: () => undefined,
      closePath: () => undefined, clip: () => triangles.push(path.map((value) => Math.round(value * 1000) / 1000)),
      beginPath: () => { path = []; }, moveTo: (x: number, y: number) => path.push(x, y),
      lineTo: (x: number, y: number) => path.push(x, y), setTransform: () => undefined, clearRect: () => undefined,
      getTransform: () => ({}), canvas: { width: WIDTH, height: HEIGHT },
    } as unknown as CanvasRenderingContext2D;
    const projectCoords = vi.fn((ra: number, dec: number) => {
      const { alt, az } = getAltAz(ra, dec, LST, LATITUDE);
      return { ...projectAltAz(alt, az, camera.alt, camera.az, FOV, WIDTH, HEIGHT), alt };
    });
    const projectSky = createSkyProjector(camera.alt, camera.az, FOV, WIDTH, HEIGHT, LST, LATITUDE);
    const projectDirection = vi.fn(projectSky);
    const viewMiddle = getRaDec(camera.alt, camera.az, LST, LATITUDE);
    const shortcuts = {
      projectDirection,
      isSkyPatchOnScreen: (cap: Parameters<typeof capReachesView>[0]) => capReachesView(
        cap, unitVectorFromRaDec(viewMiddle.ra, viewMiddle.dec), Math.acos(viewCullCosine(WIDTH, HEIGHT, FOV)),
      ),
    };
    const image = { naturalWidth: 3000, naturalHeight: 3000 } as HTMLImageElement;
    new StackPictureOverlay(() => context).draw(context, {
      width: WIDTH, height: HEIGHT, fov: FOV, projectCoords, ...(hasShortcuts ? shortcuts : {}),
      stackPictures: { show: true, opacity: 1, pictures: [picture], getDrawable: () => image },
    } as unknown as ProjectionContext);
    return { triangles, projected: projectDirection.mock.calls.length };
  };

  /** Over the middle, over each edge and just past it, the same triangles are drawn either way. */
  it('is drawn as before', () => {
    const centers = [[100, 40], [98, 40], [102, 40], [100, 38.6], [100, 41.4], [97.9, 38.9]];
    for (const [ra, dec] of centers) {
      const plain = trianglesFor(ra, dec, false);
      const quick = trianglesFor(ra, dec, true);
      expect(plain.triangles.length, `${ra}, ${dec}`).toBeGreaterThan(0);
      expect(quick.triangles, `${ra}, ${dec}`).toEqual(plain.triangles);
    }
  });

  /** Well outside the view no point of it is projected. */
  it('is skipped whole when it is outside the view', () => {
    expect(trianglesFor(110, 40, false).triangles).toEqual([]);
    expect(trianglesFor(110, 40, true)).toEqual({ triangles: [], projected: 0 });
  });
});
