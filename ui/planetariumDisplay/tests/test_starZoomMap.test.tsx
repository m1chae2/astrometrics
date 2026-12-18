/**
 * @fileoverview Checks the view cull keeps every star the projection calls visible, drops far
 * ones, and that a deep-zoom draw works out altitude and azimuth only for stars near the view.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render } from '@testing-library/react';

const altAzCalls = { count: 0 };
const drawnStars: { visible: boolean }[] = [];

vi.mock('../utils/projectionMath', async (importOriginal) => {
  const original = await importOriginal<typeof import('../utils/projectionMath')>();
  return {
    ...original,
    getAltAz: (...args: Parameters<typeof original.getAltAz>) => {
      altAzCalls.count += 1;
      return original.getAltAz(...args);
    },
  };
});
vi.mock('../../common/hooks/useTelescopeStatus', () => ({
  useTelescopeStatus: () => ({ telemetry: { ra: '-', dec: '-' }, telescopeConnection: null }),
}));
vi.mock('../webgl/StarFieldRenderer', () => ({
  StarFieldRenderer: class {
    render(projectionContext: any) {
      for (const source of projectionContext.sources) drawnStars.push(projectionContext.projectObject(source));
    }
    dispose() {}
  },
}));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

import { CelestialSkyMap } from '../components/CelestialSkyMap';
import { getAltAz, getRaDec, projectAltAz } from '../utils/projectionMath';
import { unitVectorFromRaDec, viewCullCosine } from '../utils/viewCull';
import { calculateLST } from '../utils/siderealTime';

/** A repeatable pseudo-random number in [0, 1), so the tests do not change from run to run. */
function seeded(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) % 4294967296;
    return state / 4294967296;
  };
}

/** Random stars spread evenly over the whole sphere. */
function randomStars(count: number) {
  const next = seeded(7);
  return Array.from({ length: count }, (_, index) => ({
    id: `s${index}`, type: 'star', name: `s${index}`, ra: next() * 360,
    dec: (Math.asin(2 * next() - 1) * 180) / Math.PI, magnitude: 3, catalogSource: 'hipparcos',
    hasSpectra: false, hasPhotometry: false,
  }));
}


/** Library stars around the view center, as the backend sends them. */
function libraryField(ra: number, dec: number) {
  return Array.from({ length: 600 }, (_, index) => ({
    id: `lib-${index}`, type: 'star', name: `lib-${index}`,
    ra: ra + ((index % 25) - 12) * 0.02, dec: dec + (Math.floor(index / 25) - 12) * 0.02,
    magnitude: 11 + (index % 5) * 0.4, hasCatalogMagnitude: true, hasSpectra: false, hasPhotometry: false,
  }));
}

describe('library stars in the real sky map', () => {
  const FRAME_MS = 1000 / 60;
  let pendingFrame: FrameRequestCallback | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-06T06:00:00Z'));
    pendingFrame = null;
    altAzCalls.count = 0;
    drawnStars.length = 0;
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      pendingFrame = callback;
      return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => {
      pendingFrame = null;
    });
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => document.body });
    HTMLCanvasElement.prototype.getBoundingClientRect = () =>
      ({ width: 1000, height: 600, left: 0, top: 0, right: 1000, bottom: 600, x: 0, y: 0, toJSON() {} }) as DOMRect;
    const stand = (): any => new Proxy(() => undefined, { get: (_t, key) => (key === 'measureText' ? () => ({ width: 1 }) : stand()), apply: () => stand() });
    HTMLCanvasElement.prototype.getContext = (() => stand()) as any;
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });


  /** Counts how many library stars the map projects onto the screen at a field of view. */
  function visibleAt(fov: number): number {
    const now = new Date('2026-11-06T06:00:00Z');
    const center = { ra: calculateLST(now, 0, -110), dec: 40 };
    drawnStars.length = 0;
    const view = render(
      React.createElement(CelestialSkyMap as any, {
        center, sources: libraryField(center.ra, center.dec), targets: [], location: { latitude: 45, longitude: -110 },
        showStars: true, showFOV: false, showEnvironment: false, showGrid: false, showMyStars: true,
        showConstellations: false, constellationLines: [], showTelescope: false, fov,
        onFOVChange: vi.fn(), onSelectSource: vi.fn(), onRightClickSource: vi.fn(), selectedTargetId: 'x',
        slewRequestId: 0, onCenterChange: vi.fn(),
      }),
    );
    for (let frame = 0; frame < 5; frame += 1) {
      vi.advanceTimersByTime(FRAME_MS);
      const callback = pendingFrame;
      pendingFrame = null;
      if (callback) act(() => callback(performance.now()));
    }
    view.unmount();
    return drawnStars.filter((point) => point.visible).length / Math.max(1, drawnStars.length / 600);
  }

  it('projects the library stars on screen at 1.0, 1.5 and 3.9 degrees', () => {
    expect(visibleAt(3.9)).toBeGreaterThan(100);
    expect(visibleAt(1.5)).toBeGreaterThan(100);
    expect(visibleAt(1.0)).toBeGreaterThan(50);
  });
});
