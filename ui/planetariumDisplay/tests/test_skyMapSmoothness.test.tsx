/**
 * @fileoverview Checks the sky map's cheap-while-still rules: a map locked on a tracked point
 * at a tight view does not redraw, an untracked one still does as the sky turns, the picture
 * layer is told when the view is moving, and the parent hears the view center only at a
 * modest rate. The browser's frame callback and clock are driven by hand.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render } from '@testing-library/react';

const drawCount = { value: 0 };
const pictureLayerMotion: boolean[] = [];

vi.mock('../utils/perfMarks', () => ({
  perfStart: () => 0,
  perfEnd: (name: string) => {
    if (name === 'planetarium:overlay_draw') drawCount.value += 1;
  },
}));
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telemetry: { ra: '-', dec: '-' }, telescopeConnection: null }),
}));
vi.mock('../webgl/StarFieldRenderer', () => ({
  StarFieldRenderer: class {
    render() {}
    dispose() {}
  },
}));
vi.mock('../layers/StackPictureOverlay', () => ({
  StackPictureOverlay: class {
    id = 'stack-pictures';
    name = 'Stack Pictures';
    draw(_context: unknown, projectionContext: { viewInMotion?: boolean }) {
      pictureLayerMotion.push(!!projectionContext.viewInMotion);
    }
  },
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

import { CelestialSkyMap } from '../components/CelestialSkyMap';
import { calculateLST } from '../utils/siderealTime';

const FRAME_MS = 1000 / 60;
const LATITUDE = 45.76;
const LONGITUDE = -110.74;
const NOW = new Date('2026-11-06T06:00:00Z');
let pendingFrame: FrameRequestCallback | null = null;
let frameRequests = 0;

/** Runs the given number of 60 Hz animation frames, advancing the fake clock for each. */
function runFrames(count: number): void {
  for (let frame = 0; frame < count; frame += 1) {
    vi.advanceTimersByTime(FRAME_MS);
    const callback = pendingFrame;
    pendingFrame = null;
    if (callback) act(() => callback(performance.now()));
  }
}

/** A stand-in for a canvas context: any method can be called and returns another stand-in. */
function fakeContext(): any {
  const target = () => undefined;
  return new Proxy(target, { get: (_t, key) => (key === 'measureText' ? () => ({ width: 10 }) : fakeContext()), apply: () => fakeContext() });
}

/** A target high in the sky at the test's clock, so the horizon is far outside a tight view. */
function highTarget() {
  return { ra: calculateLST(NOW, 0, LONGITUDE), dec: 60 };
}

/** A target within a few degrees of the zenith at the test's clock (like M 31 from a mid-northern site). */
function zenithTarget() {
  return { ra: calculateLST(NOW, 0, LONGITUDE), dec: LATITUDE - 4 };
}

/** Renders the sky map on the high target at a 0.1 degree view. */
function renderMap(overrides: Record<string, unknown> = {}) {
  const props = {
    center: highTarget(), sources: [], targets: [], location: { latitude: LATITUDE, longitude: LONGITUDE } as any,
    showStars: true, showFOV: true, showEnvironment: true, showGrid: true, showCatalog: true,
    showConstellations: true, constellationLines: [], showTelescope: true, fov: 0.1,
    onFOVChange: vi.fn(), onSelectSource: vi.fn(), onRightClickSource: vi.fn(), selectedTargetId: 'target',
    slewRequestId: 0, onCenterChange: vi.fn(), ...overrides,
  };
  const view = render(<CelestialSkyMap {...(props as any)} />);
  return { view, props };
}

describe('sky map is cheap while still', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    drawCount.value = 0;
    pictureLayerMotion.length = 0;
    pendingFrame = null;
    frameRequests = 0;
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      frameRequests += 1;
      pendingFrame = callback;
      return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => {
      pendingFrame = null;
    });
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => document.body });
    HTMLCanvasElement.prototype.getBoundingClientRect = () =>
      ({ width: 1000, height: 600, left: 0, top: 0, right: 1000, bottom: 600, x: 0, y: 0, toJSON() {} }) as DOMRect;
    HTMLCanvasElement.prototype.getContext = (() => fakeContext()) as any;
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  /** Without tracking, the sky turns about 25 px a second at 0.1 degrees, so the map keeps drawing. */
  it('redraws an untracked still map as the sky turns past the tolerance', () => {
    renderMap();
    runFrames(10);
    drawCount.value = 0;
    runFrames(300);
    expect(drawCount.value).toBeGreaterThan(20);
  });

  /** Locked on the target with the horizon far outside the view, nothing on screen moves. */
  it('does not redraw a tracking-locked still map', () => {
    const { view, props } = renderMap();
    runFrames(10);
    view.rerender(<CelestialSkyMap {...(props as any)} slewRequestId={1} trackOnSlew />);
    runFrames(30);
    drawCount.value = 0;
    runFrames(600);
    expect(drawCount.value).toBeLessThanOrEqual(2);
  });

  /** Near the zenith the azimuth turns fast, yet a locked map at any zoom must still not redraw. */
  for (const [label, target, fieldOfView] of [
    ['near the zenith at 0.2 degrees', zenithTarget(), 0.2],
    ['near the zenith at 2 degrees', zenithTarget(), 2],
    ['at 40 degrees altitude at 0.2 degrees', { ra: highTarget().ra, dec: LATITUDE - 50 }, 0.2],
  ] as const) {
    it(`does not redraw a tracking-locked still map ${label}`, () => {
      const { view, props } = renderMap({ center: target, fov: fieldOfView });
      runFrames(10);
      view.rerender(<CelestialSkyMap {...(props as any)} slewRequestId={1} trackOnSlew />);
      runFrames(60);
      drawCount.value = 0;
      runFrames(600);
      expect(drawCount.value).toBeLessThanOrEqual(2);
    });
  }

  /** The usual route: the map starts elsewhere, then a pick slews to the target and turns tracking on. */
  for (const [label, target, fieldOfView] of [
    ['near the zenith at 0.2 degrees', zenithTarget(), 0.2],
    ['near the zenith at 2 degrees', zenithTarget(), 2],
    ['at 40 degrees altitude at 0.2 degrees', { ra: highTarget().ra, dec: LATITUDE - 50 }, 0.2],
  ] as const) {
    it(`locks after a slew from elsewhere ${label}`, () => {
      const { view, props } = renderMap({ center: null, selectedTargetId: '', fov: fieldOfView });
      runFrames(10);
      view.rerender(<CelestialSkyMap {...(props as any)} center={target} selectedTargetId="target" slewRequestId={1} trackOnSlew />);
      runFrames(400);
      drawCount.value = 0;
      runFrames(600);
      expect(drawCount.value).toBeLessThanOrEqual(2);
    });
  }

  /** A parent that rebuilds the tracked point's numbers with rounding noise must not drop the lock. */
  it('keeps the lock when the tracked point is re-parsed with tiny rounding noise', () => {
    const target = zenithTarget();
    const { view, props } = renderMap({ center: target, fov: 0.2 });
    runFrames(10);
    view.rerender(<CelestialSkyMap {...(props as any)} slewRequestId={1} trackOnSlew />);
    runFrames(60);
    drawCount.value = 0;
    for (let second = 0; second < 10; second += 1) {
      view.rerender(
        <CelestialSkyMap {...(props as any)} slewRequestId={1} trackOnSlew center={{ ra: target.ra + 1e-8 * second, dec: target.dec - 1e-8 * second }} />,
      );
      runFrames(60);
    }
    // Each re-render restarts the loop and draws once; the sky time must not keep moving.
    expect(drawCount.value).toBeLessThanOrEqual(12);
  });

  /** A still, untracked 60 degree map asks for no animation frame until the sky has turned enough. */
  it('asks for no animation frames while idle, then one once the sky has moved enough', () => {
    renderMap({ fov: 60, center: null, selectedTargetId: '' });
    runFrames(10);
    // At 60 degrees across, a quarter pixel of sky turn takes about 6 seconds.
    frameRequests = 0;
    runFrames(60 * 4);
    expect(frameRequests).toBe(0);
    runFrames(60 * 4);
    expect(frameRequests).toBeGreaterThanOrEqual(1);
  });

  /** After a slew ends, a still untracked map must go back to its timer, wherever the target lies in azimuth. */
  for (const [label, hourAngleDegrees, declination] of [
    ['just west of north (azimuth near 360)', 0.01, LATITUDE + 10],
    ['just east of north (azimuth near 0)', -0.01, LATITUDE + 10],
    ['due south (azimuth near 180)', 0, LATITUDE - 30],
  ] as const) {
    it(`stops requesting animation frames after a slew to a target ${label}`, () => {
      const target = { ra: calculateLST(NOW, 0, LONGITUDE) - hourAngleDegrees, dec: declination };
      const { view, props } = renderMap({ center: null, selectedTargetId: '', fov: 60 });
      runFrames(10);
      view.rerender(<CelestialSkyMap {...(props as any)} center={target} selectedTargetId="target" slewRequestId={1} />);
      // The slew finishes in about a second. The window after it is short enough that the sky
      // (a quarter pixel per 6 seconds at this zoom) has not turned enough for a real draw.
      runFrames(120);
      frameRequests = 0;
      runFrames(60 * 2);
      expect(frameRequests).toBe(0);
    });
  }

  /** The picture layer is told the view is moving during a zoom, and gets a full-detail frame after. */
  it('draws the picture layer coarse during a zoom and in full once it settles', () => {
    const picture = { id: 'p', width: 100, height: 100, gridSize: 3, grid: Array(9).fill([0, 0]) };
    const stackPictures = { show: true, opacity: 1, pictures: [picture], getDrawable: () => null };
    const { view } = renderMap({ fov: 60, stackPictures });
    const canvas = view.container.querySelector('canvas') as HTMLCanvasElement;
    runFrames(10);
    pictureLayerMotion.length = 0;
    fireEvent.wheel(canvas, { deltaY: -100 });
    runFrames(200);
    expect(pictureLayerMotion.length).toBeGreaterThan(3);
    expect(pictureLayerMotion[0]).toBe(true);
    expect(pictureLayerMotion[pictureLayerMotion.length - 1]).toBe(false);
    expect(pictureLayerMotion.filter((moving) => !moving).length).toBeLessThanOrEqual(2);
  });

  /** A drag tells the parent the center at a modest rate, not every frame. */
  it('reports the view center to the parent at a modest rate during a drag', () => {
    const { view, props } = renderMap({ fov: 60 });
    const canvas = view.container.querySelector('canvas') as HTMLCanvasElement;
    runFrames(10);
    (props.onCenterChange as ReturnType<typeof vi.fn>).mockClear();
    fireEvent.pointerDown(canvas, { clientX: 500, clientY: 300, pointerId: 1 });
    for (let step = 1; step <= 30; step += 1) {
      fireEvent.pointerMove(canvas, { clientX: 500 - step * 5, clientY: 300, pointerId: 1 });
      runFrames(1);
    }
    fireEvent.pointerUp(canvas, { pointerId: 1 });
    runFrames(60);
    const calls = (props.onCenterChange as ReturnType<typeof vi.fn>).mock.calls.length;
    expect(calls).toBeGreaterThan(0);
    expect(calls).toBeLessThanOrEqual(8);
  });
});
