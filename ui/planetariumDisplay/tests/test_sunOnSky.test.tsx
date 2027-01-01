/**
 * @fileoverview Tests of the Sun on the Planetarium: its place between the backend's places (the
 * time slider, across 0 h of right ascension), the disk and its name, below the horizon, and
 * reading the places. The reference places were worked out with the library's ephemeris for
 * latitude 40, longitude -105 around the March equinox of 2026.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, renderHook, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/utils/socketClient', async () => {
  const { EventEmitter } = await import('events');
  return { socketClient: new EventEmitter() };
});
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telemetry: { ra: '-', dec: '-' }, telescopeConnection: null }),
}));
vi.mock('../webgl/StarFieldRenderer', () => ({
  StarFieldRenderer: class {
    render() {}
    dispose() {}
  },
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

/** The shown time of every frame the real sky map drew. */
const drawnTimes: number[] = [];
/** The shown time of the last frame. */
const lastDrawnTime = (): number => drawnTimes[drawnTimes.length - 1];
vi.mock('../layers/CompassOverlay', () => ({
  CompassOverlay: class {
    id = 'compass';
    draw(_context: unknown, projectionContext: { timeMs?: number }) {
      drawnTimes.push(projectionContext.timeMs as number);
    }
  },
}));

import { CelestialSkyMap } from '../components/CelestialSkyMap';
import { SunOverlay, SUN_MIN_RADIUS_PX } from '../layers/SunOverlay';
import { useSunPlaces } from '../hooks/useSunPlaces';
import { sunAt, SUN_REACH_MS } from '../utils/sunPlace';
import { socketClient } from '../../common/utils/socketClient';
import type { SunPlace } from '../../common/types/backendTypes';
import type { ProjectionContext } from '../layers/overlayTypes';

const EQUINOX_MS = 1774017960000; // 2026-03-20T14:46:00Z
const HOUR_MS = 3_600_000;

/** A day before, at and a day after the equinox. */
const PLACES: SunPlace[] = [
  { at_unix_ms: EQUINOX_MS - 24 * HOUR_MS, ra_deg: 358.7572, dec_deg: -0.5412 },
  { at_unix_ms: EQUINOX_MS, ra_deg: 359.6695, dec_deg: -0.1458 },
  { at_unix_ms: EQUINOX_MS + 24 * HOUR_MS, ra_deg: 0.5812, dec_deg: 0.2494 },
];

describe('sunAt', () => {
  /** Between the places, and days beyond them, it is within 0.1 degree of the ephemeris. */
  it.each([
    [-12, 359.21, -0.3435],
    [10, 0.0459, 0.0189],
    [120, 4.2237, 1.8262],
  ])('gives the place %i hours from the middle one, across 0 h', (hours, ra, dec) => {
    const sun = sunAt(PLACES, EQUINOX_MS + hours * HOUR_MS)!;
    expect(Math.abs(((sun.ra - ra + 540) % 360) - 180)).toBeLessThan(0.1);
    expect(sun.dec).toBeCloseTo(dec, 1);
    expect(sun.ra).toBeGreaterThanOrEqual(0);
    expect(sun.ra).toBeLessThan(360);
  });

  /** Far outside the places, or without them, there is no Sun to draw. */
  it('gives nothing for a time the places do not cover', () => {
    expect(sunAt(PLACES, EQUINOX_MS + 24 * HOUR_MS + SUN_REACH_MS + HOUR_MS)).toBeNull();
    expect(sunAt([], EQUINOX_MS)).toBeNull();
  });
});

/**
 * Draws the Sun on a fake canvas, with a projection that puts 0 h, 0 degrees in the middle.
 * @param changes Parts of the view to change.
 * @returns The disks and the texts drawn.
 */
function drawSun(changes: Partial<ProjectionContext> = {}, alt = 30) {
  const disks: number[][] = [];
  const texts: string[] = [];
  const context = {
    save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(), fill: vi.fn(), stroke: vi.fn(), setLineDash: vi.fn(),
    moveTo: vi.fn(), lineTo: vi.fn(), rect: vi.fn(), roundRect: vi.fn(),
    measureText: () => ({ width: 20 }),
    arc: (x: number, y: number, radius: number) => disks.push([x, y, radius]),
    fillText: (text: string) => texts.push(text),
  } as unknown as CanvasRenderingContext2D;
  new SunOverlay().draw(context, {
    width: 800,
    height: 600,
    fov: 60,
    centerAlt: 45,
    showEnvironment: true,
    sunPlaces: PLACES,
    timeMs: EQUINOX_MS,
    projectCoords: (ra: number, dec: number) => ({
      x: 400 + 10 * (((ra + 180) % 360) - 180), y: 300 - 10 * dec, visible: true, alt,
    }),
    ...changes,
  } as unknown as ProjectionContext);
  return { disks, texts };
}

describe('SunOverlay', () => {
  /** A disk that can be seen at any zoom, with the name, at the Sun's place at the shown time. */
  it('draws a named disk where the Sun is', () => {
    const { disks, texts } = drawSun();
    expect(disks).toHaveLength(1);
    expect(disks[0][0]).toBeCloseTo(396.7, 0);
    expect(disks[0][1]).toBeCloseTo(301.5, 0);
    expect(disks[0][2]).toBe(SUN_MIN_RADIUS_PX);
    expect(texts).toEqual(['Sun']);
    // A day later it has moved east.
    expect(drawSun({ timeMs: EQUINOX_MS + 24 * HOUR_MS }).disks[0][0]).toBeCloseTo(405.8, 0);
  });

  /** Zoomed in, the disk has the Sun's true size. */
  it('grows to the true size when zoomed in', () => {
    expect(drawSun({ fov: 2 }).disks[0][2]).toBeCloseTo(0.266 * 300, 1);
  });

  /** Below the horizon the ground covers the disk, so no name sticks out of it. */
  it('drops the name below the horizon when the ground is shown', () => {
    const hidden = drawSun({ centerAlt: 10 }, -3);
    expect(hidden.disks).toHaveLength(1);
    expect(hidden.texts).toEqual([]);
    expect(drawSun({ centerAlt: 10, showEnvironment: false }, -3).texts).toEqual(['Sun']);
  });

  /** With no places, or off the canvas, nothing is drawn. */
  it('draws nothing without a place on the canvas', () => {
    expect(drawSun({ sunPlaces: [] }).disks).toEqual([]);
    expect(drawSun({ projectCoords: () => ({ x: -500, y: 300, visible: false, alt: 30 }) }).disks).toEqual([]);
  });
});

describe('useSunPlaces', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
  });

  /** A live sky asks for now; a planned time asks for that time. */
  it('asks for the shown time and again when it or a setting changes', async () => {
    callBackendMock.mockResolvedValue(PLACES);
    const { result, rerender } = renderHook(({ time }: { time: string | undefined }) => useSunPlaces(time), {
      initialProps: { time: undefined as string | undefined },
    });
    await waitFor(() => expect(result.current).toEqual(PLACES));
    expect(callBackendMock.mock.calls[0].slice(0, 2)).toEqual(['planetarium:get_sun', {}]);

    rerender({ time: '2026-06-01T00:00:00.000Z' });
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(2));
    expect(callBackendMock.mock.calls[1][1]).toEqual({ time: '2026-06-01T00:00:00.000Z' });

    act(() => { socketClient.emit('action', 'library:changed', { domain: 'settings' }); });
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(3));
  });

  /** With nothing to read there is no Sun and no error. */
  it('has no places when they cannot be read', async () => {
    callBackendMock.mockRejectedValue(new Error('Method not found'));
    const { result } = renderHook(() => useSunPlaces(undefined));
    await waitFor(() => expect(callBackendMock).toHaveBeenCalled());
    expect(result.current).toEqual([]);
  });
});

describe('the sky map time', () => {
  let pendingFrame: FrameRequestCallback | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(EQUINOX_MS));
    drawnTimes.length = 0;
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      pendingFrame = callback;
      return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => { pendingFrame = null; });
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => document.body });
    HTMLCanvasElement.prototype.getBoundingClientRect = () =>
      ({ width: 1000, height: 600, left: 0, top: 0, right: 1000, bottom: 600, x: 0, y: 0, toJSON() {} }) as DOMRect;
    const fakeContext = (): any => new Proxy(() => undefined, {
      get: (_target, key) => (key === 'measureText' ? () => ({ width: 10 }) : fakeContext()),
      apply: () => fakeContext(),
    });
    HTMLCanvasElement.prototype.getContext = (() => fakeContext()) as any;
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  /** Runs one animation frame. */
  const runFrame = (): void => {
    vi.advanceTimersByTime(20);
    const callback = pendingFrame;
    pendingFrame = null;
    if (callback) act(() => callback(performance.now()));
  };

  /** The time handed to the layers moves with the time slider. */
  it('follows the clock and the time slider', () => {
    const { container } = render(
      <CelestialSkyMap
        center={null} sources={[]} targets={[]} location={{ latitude: 40.0, longitude: -105.0 } as any}
        showStars showFOV showEnvironment showGrid showMyStars showConstellations constellationLines={[]}
        showTelescope sunPlaces={PLACES} fov={60} onFOVChange={vi.fn()} onSelectSource={vi.fn()}
        onRightClickSource={vi.fn()} selectedTargetId="" slewRequestId={0} onCenterChange={vi.fn()}
      />,
    );
    runFrame();
    expect(lastDrawnTime() - EQUINOX_MS).toBeLessThan(1000);

    fireEvent.change(container.querySelector('input[type="range"]') as HTMLInputElement, { target: { value: '360' } });
    for (let frame = 0; frame < 5; frame++) runFrame();
    expect(lastDrawnTime() - EQUINOX_MS).toBeGreaterThanOrEqual(6 * HOUR_MS);
    expect(lastDrawnTime() - EQUINOX_MS).toBeLessThan(6 * HOUR_MS + 1000);
  });
});
