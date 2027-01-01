/**
 * @fileoverview Checks the view cull keeps every star the projection calls visible, drops far
 * ones, and that a deep-zoom draw projects only the stars near the view.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render } from '@testing-library/react';

const projected = { count: 0 };
const drawnStars: { visible: boolean }[] = [];

vi.mock('../utils/projectionMath', async (importOriginal) => {
  const original = await importOriginal<typeof import('../utils/projectionMath')>();
  return {
    ...original,
    createSkyProjector: (...args: Parameters<typeof original.createSkyProjector>) => {
      const project = original.createSkyProjector(...args);
      return (direction: Parameters<typeof project>[0]) => {
        projected.count += 1;
        return project(direction);
      };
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

describe('viewCullCosine', () => {
  /** Every star the projection calls visible must pass the cull, at wide, middle and tight views. */
  it('keeps every on-screen star and drops far ones', () => {
    const lst = 100;
    const latitude = 45;
    const width = 1600;
    const height = 900;
    const stars = randomStars(4000);
    for (const fov of [0.2, 2, 20, 90, 135]) {
      for (const [centerAlt, centerAz] of [[60, 30], [5, 200], [88, 10], [-20, 300]]) {
        const center = getRaDec(centerAlt, centerAz, lst, latitude);
        const centerVector = unitVectorFromRaDec(center.ra, center.dec);
        const cutoff = viewCullCosine(width, height, fov);
        let kept = 0;
        for (const star of stars) {
          const v = unitVectorFromRaDec(star.ra, star.dec);
          const passes = v.x * centerVector.x + v.y * centerVector.y + v.z * centerVector.z >= cutoff;
          const { alt, az } = getAltAz(star.ra, star.dec, lst, latitude);
          const visible = projectAltAz(alt, az, centerAlt, centerAz, fov, width, height).visible;
          if (visible) expect(passes, `fov ${fov} center ${centerAlt},${centerAz} star ${star.id}`).toBe(true);
          if (passes) kept += 1;
        }
        if (fov === 0.2) expect(kept).toBeLessThan(5);
      }
    }
  });
});

describe('deep-zoom draw', () => {
  const FRAME_MS = 1000 / 60;
  let pendingFrame: FrameRequestCallback | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-06T06:00:00Z'));
    pendingFrame = null;
    projected.count = 0;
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

  /** With 3000 stars over the sky and a 0.2 degree view, a draw projects only a handful of them. */
  it('projects only the stars near the view', () => {
    const now = new Date('2026-11-06T06:00:00Z');
    const center = { ra: calculateLST(now, 0, -110), dec: 40 };
    render(
      React.createElement(CelestialSkyMap as any, {
        center, sources: randomStars(3000), targets: [], location: { latitude: 45, longitude: -110 },
        showStars: true, showFOV: false, showEnvironment: false, showGrid: false, showMyStars: true,
        showConstellations: false, constellationLines: [], showTelescope: false, fov: 0.2,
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
    expect(drawnStars.length).toBeGreaterThanOrEqual(3000);
    // Each draw asks about all 3000 stars. Without the cull that is 3000 projections per draw.
    const draws = drawnStars.length / 3000;
    expect(projected.count / draws).toBeLessThan(100);
  });
});
