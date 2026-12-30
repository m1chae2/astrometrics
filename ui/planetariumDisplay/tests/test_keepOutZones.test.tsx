/**
 * @fileoverview Tests of the Planetarium's blocked sky: the cells of the backend's sky map joined
 * into areas, where they are drawn (across north, up to the zenith, zoomed in, behind the viewer),
 * how each state is painted (measured, assumed, thin and unknown sky), the minimum altitude, what a
 * running scan shows, how a new decision stands out, the check box in the Layers menu, reading the
 * map again, and showing the stored zones while the backend does not send cells.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({
  callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/components/PlanningTimeIndicator', () => ({ PlanningTimeIndicator: () => null }));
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

/** Counts the frames the real sky map draws. */
const drawn = { frames: 0 };
vi.mock('../layers/CompassOverlay', () => ({
  CompassOverlay: class {
    id = 'compass';
    draw() {
      drawn.frames += 1;
    }
  },
}));

import { CelestialSkyMap } from '../components/CelestialSkyMap';
import { PlanetariumToolbar } from '../components/PlanetariumToolbar';
import { useOverlayToggles } from '../hooks/useOverlayToggles';
import { useKeepOutZones } from '../hooks/useKeepOutZones';
import { newDecisions, useSkylineMap, type SkylineDecision, type SkylineView } from '../hooks/useSkylineMap';
import { DECISION_MS, gridShape, KeepOutZonesOverlay, ZONE_AZIMUTH_STEP_DEG } from '../layers/KeepOutZonesOverlay';
import { mergeSky, withCells, type SkyArea, type SkyBox } from '../utils/keepOutAreas';
import { createAltAzProjector, unprojectAltAz } from '../utils/projectionMath';
import { socketClient } from '../../common/utils/socketClient';
import type { HorizonZone, SkyCell, SkylineMapAnswer, SkylineSpot } from '../../common/types/backendTypes';
import type { ProjectionContext } from '../layers/overlayTypes';

const WIDTH = 800;
const HEIGHT = 600;

/**
 * Makes a spot of the scan's map.
 * @param azimuth Its azimuth.
 * @param height Its height.
 * @param state What the scan saw.
 * @param doubtful Whether the pictures disagreed.
 * @returns The spot.
 */
const spot = (azimuth: number, height: number, state: SkylineSpot['state'], doubtful = false): SkylineSpot => (
  { azimuth_deg: azimuth, height_deg: height, state, doubtful }
);

/**
 * Makes a cell of the sky map.
 * @param azimuth Its azimuth.
 * @param height Its height.
 * @param state What the backend says of it.
 * @param doubtful Whether it may not be right.
 * @param assumed Whether nobody measured it.
 * @returns The cell.
 */
const cell = (
  azimuth: number, height: number, state: SkyCell['state'], doubtful = false, assumed = false,
): SkyCell => (
  { azimuth_deg: azimuth, height_deg: height, state, doubtful, loss: null, source: 'measured', assumed }
);

/**
 * Makes a stored keep-out zone.
 * @param start Start azimuth.
 * @param end End azimuth.
 * @param altitude The altitude an object must be above.
 * @returns The zone.
 */
const zone = (start: number, end: number, altitude: number): HorizonZone => (
  { azimuth_start_deg: start, azimuth_end_deg: end, min_clear_altitude_deg: altitude }
);

/**
 * Makes a map answer with cells 10 by 5 degrees.
 * @param cells Its cells.
 * @param changes Other parts of the answer.
 * @returns The answer.
 */
const answer = (cells: SkyCell[], changes: Partial<SkylineMapAnswer> = {}): SkylineMapAnswer => ({
  version: '1', scanning: false, azimuth_step_deg: 10, height_step_deg: 5, cells, min_altitude_deg: 0, spots: [],
  planned: [], current: null, ...changes,
});

/**
 * Makes the map as the sky view takes it.
 * @param cells Its cells.
 * @param changes Other parts of the answer.
 * @param decisions Newly decided spots.
 * @returns The view.
 */
const mapView = (
  cells: SkyCell[], changes: Partial<SkylineMapAnswer> = {}, decisions: SkylineDecision[] = [],
): SkylineView => ({ map: answer(cells, changes), decisions });

/**
 * Makes a map of one blocked patch from the horizon up, 10 degrees wide.
 * @param azimuth Its middle.
 * @param top Its height.
 * @returns The view.
 */
const wall = (azimuth: number, top: number): SkylineView => (
  mapView([cell(azimuth, top / 2, 'blocked')], { height_step_deg: top })
);

/** One fill or stroke of the fake canvas. */
interface Paint {
  shapes: number[][][];
  color: string;
  alpha: number;
  width: number;
}

/**
 * Draws through the map's real projection onto a fake canvas.
 * @param skylineMap The sky map.
 * @param view The camera.
 * @param show The layer switch.
 * @returns What was filled, stroked and clipped, and the fake canvas.
 */
function draw(
  skylineMap: SkylineView | null | undefined,
  view: { alt: number; az: number; fov: number },
  show = true,
) {
  const fills: Paint[] = [];
  const strokes: Paint[] = [];
  let path: number[][][] = [];
  const paint = (color: unknown): Paint => (
    { shapes: path, color: String(color), alpha: context.globalAlpha, width: context.lineWidth }
  );
  const context = {
    save: vi.fn(), restore: vi.fn(), clip: vi.fn(),
    beginPath: vi.fn(() => { path = []; }),
    closePath: vi.fn(),
    setLineDash: vi.fn(),
    moveTo: (x: number, y: number) => { path.push([[x, y]]); },
    lineTo: (x: number, y: number) => { path[path.length - 1].push([x, y]); },
    fill: vi.fn(() => { fills.push(paint(context.fillStyle)); }),
    stroke: vi.fn(() => { strokes.push(paint(context.strokeStyle)); }),
    globalAlpha: 1,
    lineWidth: 1,
  } as unknown as CanvasRenderingContext2D;
  const projectionContext = {
    width: WIDTH,
    height: HEIGHT,
    fov: view.fov,
    showKeepOutZones: show,
    skylineMap,
    projectAltAz: createAltAzProjector(view.alt, view.az, view.fov, WIDTH, HEIGHT),
  } as unknown as ProjectionContext;
  const overlay = new KeepOutZonesOverlay();
  overlay.draw(context, projectionContext);
  return {
    fills, strokes, context, overlay, projectionContext,
    cells: fills.flatMap((fill) => fill.shapes),
    lines: strokes.flatMap((stroke) => stroke.shapes),
  };
}

/**
 * Finds where in the sky each drawn corner is.
 * @param shapes The drawn shapes.
 * @param view The camera.
 * @returns Altitude and azimuth of every corner.
 */
const skyOf = (shapes: number[][][], view: { alt: number; az: number; fov: number }) => shapes.flat().map(
  ([x, y]) => unprojectAltAz({ x, y }, view.alt, view.az, view.fov, WIDTH, HEIGHT),
);

/**
 * Tells whether a point of the canvas is inside one of the filled shapes.
 * @param shapes The filled shapes.
 * @param x Pixels from the left.
 * @param y Pixels from the top.
 * @returns True when a shape covers the point.
 */
const isFilled = (shapes: number[][][], x: number, y: number): boolean => shapes.some((shape) => {
  let inside = false;
  for (let i = 0, j = shape.length - 1; i < shape.length; j = i++) {
    const [x1, y1] = shape[i];
    const [x2, y2] = shape[j];
    if ((y1 > y) !== (y2 > y) && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) inside = !inside;
  }
  return inside;
});

/**
 * Gives where a point of the sky falls on the canvas, a hair off the cell borders.
 * @param view The camera.
 * @param alt Altitude.
 * @param az Azimuth.
 * @returns Pixel position.
 */
const at = (view: { alt: number; az: number; fov: number }, alt: number, az: number) => {
  const point = createAltAzProjector(view.alt, view.az, view.fov, WIDTH, HEIGHT)(alt, az);
  return { x: point.x + 0.3, y: point.y + 0.3 };
};

/**
 * Gives the area a point of the sky lies in.
 * @param areas The merged areas.
 * @param az Azimuth.
 * @param alt Altitude.
 * @returns The area, or undefined for open sky.
 */
const areaAt = (areas: SkyArea[], az: number, alt: number) => areas.find(
  (area) => (((az - area.start) % 360) + 360) % 360 < area.width && area.low < alt && alt < area.high,
);

/**
 * Tells whether a line runs through a point of the sky.
 * @param edges The merged outline.
 * @param az Azimuth.
 * @param alt Altitude.
 * @returns True when an edge passes there.
 */
const isEdge = (edges: SkyBox[], az: number, alt: number) => edges.some((edge) => (edge.width === 0
  ? Math.abs(edge.start - az) < 1e-6 && edge.low < alt && alt < edge.high
  : Math.abs(edge.low - alt) < 1e-6 && (((az - edge.start) % 360) + 360) % 360 < edge.width));

describe('mergeSky', () => {
  /** Blocked, thin and unknown are filled; clear is not; only blocked sky is outlined. */
  it('takes each state of a cell', () => {
    const { areas, edges } = mergeSky(answer([
      cell(205, 40, 'blocked'), cell(215, 40, 'thin'), cell(225, 40, 'clear'), cell(235, 40, 'unknown'),
      cell(245, 40, 'blocked', true),
    ]));
    expect(areaAt(areas, 205, 40)).toMatchObject({ paint: 'blocked', doubtful: false });
    expect(areaAt(areas, 215, 40)?.paint).toBe('thin');
    expect(areaAt(areas, 225, 40)).toBeUndefined();
    expect(areaAt(areas, 235, 40)?.paint).toBe('unknown');
    expect(areaAt(areas, 245, 40)).toMatchObject({ paint: 'blocked', doubtful: true });
    expect([isEdge(edges, 235, 42.5), isEdge(edges, 230, 40), isEdge(edges, 240, 40)]).toEqual([false, false, true]);
  });

  /** Neighbor cells of one state are one area, with no line inside it. */
  it('draws no line inside blocked or unknown sky', () => {
    const map = answer([255, 265].flatMap((az) => [
      cell(az, 30, 'blocked'), cell(az, 35, 'blocked'), cell(az, 60, 'unknown'), cell(az, 65, 'unknown'),
    ]));
    const { areas, edges } = mergeSky(map);
    expect(areas.map((area) => [area.low, area.high])).toEqual([
      [27.5, 37.5], [57.5, 67.5], [27.5, 37.5], [57.5, 67.5],
    ]);
    expect(isEdge(edges, 260, 32)).toBe(false);
    expect(isEdge(edges, 255, 32.5)).toBe(false);
    expect([isEdge(edges, 250, 32), isEdge(edges, 270, 32)]).toEqual([true, true]);
    expect([isEdge(edges, 255, 37.5), isEdge(edges, 265, 27.5)]).toEqual([true, true]);
    expect([isEdge(edges, 250, 62), isEdge(edges, 255, 67.5)]).toEqual([false, false]);
  });

  /** While a scan runs nothing is grayed, so the outlines of what is to come stay clear. */
  it('leaves unknown sky alone while a scan runs', () => {
    const { areas } = mergeSky(answer([cell(205, 40, 'blocked'), cell(215, 40, 'unknown')], { scanning: true }));
    expect(areas.map((area) => area.paint)).toEqual(['blocked']);
  });

  /** Cells meet across north. */
  it('joins across north', () => {
    const { areas, edges } = mergeSky(answer([cell(355, 30, 'blocked'), cell(5, 30, 'blocked')]));
    expect(areaAt(areas, 357, 30)?.paint).toBe('blocked');
    expect(areaAt(areas, 2, 30)?.paint).toBe('blocked');
    expect(isEdge(edges, 0, 30)).toBe(false);
    expect([isEdge(edges, 350, 30), isEdge(edges, 10, 30)]).toEqual([true, true]);
  });

  /** A patch is sampled no wider than 1.5 degrees, and a line is one row or one column. */
  it('samples patches finely', () => {
    const area = gridShape({ start: 100, width: 10, low: 0, high: 32 });
    const columns = area.azimuths.length / area.rows;
    expect(10 / (columns - 1)).toBeLessThanOrEqual(ZONE_AZIMUTH_STEP_DEG);
    expect([Math.min(...area.altitudes), Math.max(...area.altitudes)]).toEqual([0, 32]);
    expect(gridShape({ start: 100, width: 10, low: 20, high: 20 }).rows).toBe(1);
    expect(new Set(gridShape({ start: 100, width: 0, low: 0, high: 20 }).azimuths)).toEqual(new Set([100]));
  });
});

describe('KeepOutZonesOverlay', () => {
  /** With no map or no cells, or the layer off, the canvas is not touched. */
  it('draws nothing without a map or with the layer off', () => {
    const view = { alt: 20, az: 0, fov: 90 };
    const nothings = [draw(null, view), draw(undefined, view), draw(mapView([]), view), draw(wall(0, 30), view, false)];
    for (const nothing of nothings) {
      expect(nothing.context.save).not.toHaveBeenCalled();
      expect(nothing.cells).toEqual([]);
      expect(nothing.lines).toEqual([]);
    }
  });

  /** Across north, every corner lies in the patch and its middle is filled. */
  it('draws a patch across north between its azimuths and up to its top', () => {
    const view = { alt: 20, az: 0, fov: 90 };
    const { cells, lines } = draw(wall(0, 30), view);
    for (const point of skyOf(cells, view)) {
      expect(point.alt).toBeGreaterThan(-1e-6);
      expect(point.alt).toBeLessThan(30 + 1e-6);
      expect(point.az >= 355 - 1e-6 || point.az <= 5 + 1e-6).toBe(true);
    }
    const middle = at(view, 15, 0);
    expect(isFilled(cells, middle.x, middle.y)).toBe(true);
    const above = at(view, 33, 0);
    expect(isFilled(cells, above.x, above.y)).toBe(false);
    const beside = at(view, 15, 8);
    expect(isFilled(cells, beside.x, beside.y)).toBe(false);
    // The upper edge follows the curve, not one straight line.
    const top = skyOf(lines, view).filter((point) => Math.abs(point.alt - 30) < 1e-6);
    expect(top.length).toBeGreaterThan(8);
  });

  /** Patches that reach 90 close over the zenith with finite corners. */
  it('draws a patch that reaches the zenith', () => {
    const view = { alt: 90, az: 0, fov: 100 };
    const { cells } = draw(wall(5, 90), view);
    expect(cells.length).toBeGreaterThan(0);
    expect(cells.flat(2).every(Number.isFinite)).toBe(true);
    const nearZenith = at(view, 80, 5);
    expect(isFilled(cells, nearZenith.x, nearZenith.y)).toBe(true);
  });

  /** A tight view inside a patch is filled although every cell corner is off screen. */
  it('fills the whole view when zoomed into a patch', () => {
    const view = { alt: 12.3, az: 0.4, fov: 0.05 };
    const { cells } = draw(wall(0, 30), view);
    for (const [x, y] of [[1, 1], [WIDTH - 1, 1], [400, 300], [1, HEIGHT - 1], [WIDTH - 1, HEIGHT - 1]]) {
      expect(isFilled(cells, x, y)).toBe(true);
    }
    // Only the cell or two around the view are drawn.
    expect(cells.length).toBeLessThan(5);
  });

  /** A patch behind the viewer, up to the point opposite, is not smeared over the view. */
  it('draws nothing of a patch behind the viewer', () => {
    const view = { alt: 0, az: 180, fov: 135 };
    const { cells, lines } = draw(wall(0, 30), view);
    expect(cells).toEqual([]);
    expect(lines).toEqual([]);
  });

  /** Faint red for blocked sky, paler for thin, very faint gray for unknown, a hatch for doubtful. */
  it('colors the cells by their state', () => {
    const view = { alt: 40, az: 225, fov: 80 };
    const skylineMap = mapView([
      cell(205, 40, 'blocked'), cell(215, 40, 'thin'), cell(225, 40, 'clear'), cell(235, 40, 'unknown'),
      cell(245, 40, 'blocked', true),
    ]);
    const { fills, strokes, context } = draw(skylineMap, view);
    const fillOf = (az: number) => fills.filter((fill) => {
      const point = at(view, 40, az);
      return isFilled(fill.shapes, point.x, point.y);
    }).map((fill) => [fill.color, fill.alpha]);
    expect(fillOf(205)).toEqual([['#e01b24', 0.15]]);
    expect(fillOf(215)).toEqual([['#e01b24', 0.06]]);
    expect(fillOf(225)).toEqual([]);
    expect(fillOf(235)).toEqual([['#9c9c9c', 0.1]]);
    // The hatch is cut to the doubtful cell.
    expect(context.clip).toHaveBeenCalledTimes(1);
    expect(strokes.map((stroke) => stroke.alpha)).toContain(0.3);
    // The outline is weaker than the telescope's cross.
    expect(strokes.some((stroke) => stroke.alpha === 0.5 && stroke.width === 1)).toBe(true);
  });

  /** Sky only assumed to be blocked is paler and dotted, with no outline of its own. */
  it('paints assumed blocked sky unlike measured', () => {
    const view = { alt: 40, az: 225, fov: 80 };
    const assumed = cell(225, 40, 'blocked', false, true);
    expect(mergeSky(answer([assumed])).areas.map((area) => area.paint)).toEqual(['assumed']);
    expect(mergeSky(answer([assumed])).edges).toEqual([]);
    const { fills, strokes, context } = draw(mapView([assumed]), view);
    expect(fills.map((fill) => [fill.color, fill.alpha])).toEqual([['#e01b24', 0.06]]);
    expect(context.setLineDash).toHaveBeenCalledWith([1.5, 7.5]);
    expect(context.clip).toHaveBeenCalledTimes(1);
    expect(strokes.map((stroke) => stroke.alpha)).toEqual([0.35]);
    // Assumed clear sky looks like clear sky.
    expect(draw(mapView([cell(225, 40, 'clear', false, true)]), view).fills).toEqual([]);
  });

  /** Under the minimum altitude is an orange hatch and a line, and no red or gray. */
  it('draws the minimum altitude instead of what stands under it', () => {
    const view = { alt: 20, az: 0, fov: 90 };
    const skylineMap = mapView(
      [cell(5, 5, 'below_limit'), cell(5, 15, 'blocked'), cell(355, 0, 'unknown')], { min_altitude_deg: 15 },
    );
    const { areas, edges } = mergeSky(skylineMap.map);
    expect(areas.map((area) => [area.paint, area.low, area.high])).toEqual([['blocked', 15, 17.5]]);
    expect(isEdge(edges, 5, 15)).toBe(false);

    const { fills, strokes, context } = draw(skylineMap, view);
    for (const point of skyOf(fills.flatMap((fill) => fill.shapes), view)) {
      expect(point.alt).toBeGreaterThan(15 - 1e-6);
    }
    const orange = strokes.filter((stroke) => stroke.color === '#ff9800');
    expect(orange.map((stroke) => stroke.alpha)).toEqual([0.2, 0.7]);
    // The hatch falls from the upper left; the hatch of doubtful cells rises.
    const [from, to] = orange[0].shapes[0];
    expect(to[0]).toBeGreaterThan(from[0]);
    expect(to[1]).toBeGreaterThan(from[1]);
    for (const point of skyOf(orange[1].shapes, view)) expect(point.alt).toBeCloseTo(15, 5);
    expect(context.clip).toHaveBeenCalledTimes(1);
  });

  /** With no skyline the limit is still drawn; with the limit off there is no strip. */
  it('draws the limit with no skyline, and nothing with the limit off', () => {
    const view = { alt: 20, az: 0, fov: 90 };
    expect(draw(mapView([], { min_altitude_deg: 15 }), view).strokes).toHaveLength(2);
    expect(draw(mapView([], { min_altitude_deg: 0 }), view).strokes).toEqual([]);
  });

  /** Only a running scan shows what is to come, where it is, and what it cannot look at. */
  it('outlines the scan only while it runs', () => {
    const view = { alt: 40, az: 275, fov: 80 };
    const parts = {
      planned: [{ azimuth_deg: 265, height_deg: 40 }, { azimuth_deg: 255, height_deg: 40 }],
      current: { azimuth_deg: 265, height_deg: 40 },
    };
    const spots = [spot(285, 40, 'not_measured'), spot(295, 40, 'clear')];
    const cells = [cell(285, 40, 'unknown'), cell(295, 40, 'clear')];
    const running = draw(mapView(cells, { ...parts, spots, scanning: true }), view);
    expect(running.strokes.map((stroke) => [stroke.alpha, stroke.width])).toEqual([[0.2, 1], [0.5, 1], [1, 2.5]]);
    expect(running.fills).toHaveLength(1); // the spot being looked at
    const planned = skyOf(running.strokes[1].shapes, view);
    expect(Math.min(...planned.map((point) => point.az))).toBeCloseTo(250, 5);
    expect(Math.max(...planned.map((point) => point.alt))).toBeCloseTo(42.5, 5);
    const stopped = draw(mapView(cells, { ...parts, spots }), view);
    expect(stopped.strokes).toEqual([]);
    expect(stopped.fills.map((fill) => fill.alpha)).toEqual([0.1]);
  });

  /** A newly blocked spot starts strong and settles; a newly clear one flashes its outline. */
  it('lets a new decision stand out for a second', () => {
    const view = { alt: 40, az: 210, fov: 60 };
    const now = vi.spyOn(performance, 'now').mockReturnValue(5000);
    const decisions: SkylineDecision[] = [
      { azimuth_deg: 205, height_deg: 40, state: 'blocked', atMs: 5000 },
      { azimuth_deg: 215, height_deg: 40, state: 'clear', atMs: 5000 },
    ];
    const skylineMap = mapView([cell(205, 40, 'blocked'), cell(215, 40, 'clear')], {}, decisions);
    const fresh = draw(skylineMap, view);
    expect(fresh.fills.map((fill) => fill.alpha)).toEqual([0.15, 0.5]);
    expect(fresh.strokes.some((stroke) => stroke.alpha === 1 && stroke.width === 2.5)).toBe(true);
    expect(fresh.overlay.wantsAnotherFrame(fresh.projectionContext)).toBe(true);
    now.mockReturnValue(5000 + DECISION_MS);
    const settled = draw(skylineMap, view);
    expect(settled.fills.map((fill) => fill.alpha)).toEqual([0.15]);
    expect(settled.strokes.some((stroke) => stroke.width === 2.5)).toBe(false);
    expect(settled.overlay.wantsAnotherFrame(settled.projectionContext)).toBe(false);
    now.mockRestore();
  });
});

describe('the sky map while a spot settles', () => {
  let pendingFrame: FrameRequestCallback | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-30T17:00:00Z'));
    drawn.frames = 0;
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

  /** Runs animation frames, 20 ms apart. */
  const runFrames = (count: number): void => {
    for (let frame = 0; frame < count; frame++) {
      vi.advanceTimersByTime(20);
      const callback = pendingFrame;
      pendingFrame = null;
      if (callback) act(() => callback(performance.now()));
    }
  };

  /** The map draws every frame while the spot fades, then rests again. */
  it('draws through the second and then stops', () => {
    const skylineMap = mapView([cell(205, 40, 'blocked')], {}, [
      { azimuth_deg: 205, height_deg: 40, state: 'blocked', atMs: performance.now() },
    ]);
    render(
      <CelestialSkyMap
        center={null} sources={[]} targets={[]} location={{ latitude: 40.0, longitude: -105.0 } as any}
        showStars showFOV showEnvironment showGrid showMyStars showConstellations constellationLines={[]}
        showTelescope showKeepOutZones skylineMap={skylineMap} fov={60} onFOVChange={vi.fn()} onSelectSource={vi.fn()}
        onRightClickSource={vi.fn()} selectedTargetId="" slewRequestId={0} onCenterChange={vi.fn()}
      />,
    );
    runFrames(30);
    expect(drawn.frames).toBeGreaterThan(20);
    runFrames(40);
    const afterSettle = drawn.frames;
    runFrames(100);
    expect(drawn.frames - afterSettle).toBeLessThanOrEqual(2);
  });
});

describe('Keep-out Zones check box', () => {
  /**
   * Renders the toolbar.
   * @param onToggle The handler of the zones box, given only while there is something to show.
   */
  const renderToolbar = (onToggle?: (value: boolean) => void) => {
    const noop = (): void => undefined;
    render(
      <PlanetariumToolbar
        showStars onToggleStars={noop} showFOV onToggleFOV={noop} showEnvironment onToggleEnvironment={noop}
        showKeepOutZones onToggleKeepOutZones={onToggle}
        showGrid onToggleGrid={noop} showMyStars onToggleMyStars={noop} showConstellations onToggleConstellations={noop}
        showTelescope onToggleTelescope={noop} currentFOV={10}
      />,
    );
  };

  /** With a skyline the box is in the menu, checked, and turns the layer off. */
  it('switches the layer', async () => {
    const user = userEvent.setup();
    const onToggle = vi.fn();
    renderToolbar(onToggle);
    await user.click(screen.getByRole('button', { name: /Layers/ }));
    const box = screen.getByRole('checkbox', { name: 'Keep-out Zones' }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    await user.click(box);
    expect(onToggle).toHaveBeenCalledWith(false);
  });

  /** With nothing to show the menu has no such box. */
  it('is left out with no skyline', async () => {
    const user = userEvent.setup();
    renderToolbar(undefined);
    await user.click(screen.getByRole('button', { name: /Layers/ }));
    expect(screen.queryByRole('checkbox', { name: 'Keep-out Zones' })).toBeNull();
  });

  /** The layer starts on, and a switch off is kept across a reload. */
  it('is on by default and remembers being switched off', () => {
    localStorage.clear();
    const first = renderHook(() => useOverlayToggles());
    expect(first.result.current.showKeepOutZones).toBe(true);
    act(() => first.result.current.setShowKeepOutZones(false));
    first.unmount();
    expect(renderHook(() => useOverlayToggles()).result.current.showKeepOutZones).toBe(false);
    localStorage.clear();
  });
});

describe('a backend that sends no cells', () => {
  /** The stored zones and the limit are shown with no telescope and no scan. */
  it('still shows the stored zones', () => {
    const view = withCells(null, [zone(0, 10, 52.5), zone(350, 360, 47.5)], 15)!;
    const { areas } = mergeSky(view.map);
    expect(areaAt(areas, 5, 30)?.paint).toBe('blocked');
    expect(areaAt(areas, 355, 45)?.paint).toBe('blocked');
    expect(areaAt(areas, 5, 54)).toBeUndefined();
    expect(areaAt(areas, 5, 10)).toBeUndefined();
    expect(view.map.min_altitude_deg).toBe(15);
    expect(draw(view, { alt: 30, az: 0, fov: 90 }).fills).not.toEqual([]);
  });

  /** A reading of the scan counts over the zone there, and zones run across north. */
  it('lets the scan count over the zones', () => {
    const map = answer([], { cells: undefined, spots: [spot(5, 30, 'clear'), spot(355, 30, 'not_measured')] });
    const { areas } = mergeSky(withCells({ map, decisions: [] }, [zone(-10, 10, 40)], 0)!.map);
    expect(areaAt(areas, 5, 30)).toBeUndefined();
    expect(areaAt(areas, 355, 30)?.paint).toBe('blocked');
    expect(areaAt(areas, 5, 20)?.paint).toBe('blocked');
  });

  /** With the backend's cells, or with nothing saved, nothing is put together here. */
  it('leaves a map with cells alone', () => {
    const view = mapView([cell(5, 30, 'unknown')]);
    expect(withCells(view, [zone(0, 10, 40)], 15)).toBe(view);
    expect(withCells(null, [], 0)).toBeNull();
  });
});

describe('useKeepOutZones', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
  });

  /** Gives the answers of the two reads. */
  const settings = (zones: HorizonZone[], altitude: number, enabled = true): void => {
    callBackendMock.mockImplementation(async (method: string) => (method === 'observatory:get_horizon_zones'
      ? zones
      : { altitude_limits_enabled: enabled, min_altitude_deg: altitude }));
  };

  /** Saved settings are read at first and again after one changes; no telescope is needed. */
  it('reads the zones and the limit, and reads them again after a setting changes', async () => {
    settings([zone(0, 10, 30)], 15);
    const { result } = renderHook(() => useKeepOutZones());
    await waitFor(() => expect(result.current).toEqual({ zones: [zone(0, 10, 30)], lowestAltitudeDeg: 15 }));

    settings([zone(0, 10, 30)], 15, false);
    act(() => { socketClient.emit('action', 'library:changed', { domain: 'settings' }); });
    await waitFor(() => expect(result.current.lowestAltitudeDeg).toBe(0));
  });

  /** A backend that cannot be reached gives nothing and no error. */
  it('has nothing when the settings cannot be read', async () => {
    callBackendMock.mockRejectedValue(new Error('Method not found'));
    const { result } = renderHook(() => useKeepOutZones());
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledTimes(2));
    expect(result.current).toEqual({ zones: [], lowestAltitudeDeg: 0 });
    expect(callBackendMock.mock.calls[0][2]).toMatchObject({ silent: true });
  });
});

describe('useSkylineMap', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
  });

  /** The event of a changed map, which a running scan causes, updates what is shown. */
  const mapChanged = () => act(async () => { socketClient.emit('action', 'skyline:map_changed', {}); });

  /** The first read animates nothing; a spot the scan then writes is marked as new. */
  it('reads the map again when it changes and marks the new spot', async () => {
    callBackendMock.mockResolvedValueOnce(answer([], { spots: [spot(205, 40, 'clear')] }));
    const { result } = renderHook(() => useSkylineMap());
    await waitFor(() => expect(result.current?.map.spots).toHaveLength(1));
    expect(result.current!.decisions).toEqual([]);
    expect(callBackendMock).toHaveBeenCalledWith('observatory:get_skyline_map', {}, expect.objectContaining({ silent: true }));

    callBackendMock.mockResolvedValueOnce(
      answer([], { spots: [spot(205, 40, 'clear'), spot(215, 40, 'blocked')], version: '2' }),
    );
    await mapChanged();
    await waitFor(() => expect(result.current!.map.version).toBe('2'));
    expect(result.current!.decisions).toMatchObject([{ azimuth_deg: 215, height_deg: 40, state: 'blocked' }]);
  });

  /** A saved setting, such as the keep-out zones, is a reason to read again; new pictures too. */
  it('reads the map again after a setting changes', async () => {
    callBackendMock.mockResolvedValueOnce(answer([]));
    const { result } = renderHook(() => useSkylineMap());
    await waitFor(() => expect(result.current).not.toBeNull());

    await act(async () => { socketClient.emit('action', 'library:changed', { domain: 'targets' }); });
    expect(callBackendMock).toHaveBeenCalledTimes(1);

    callBackendMock.mockResolvedValueOnce(answer([cell(205, 40, 'blocked')], { version: '2' }));
    await act(async () => { socketClient.emit('action', 'library:changed', { domain: 'settings' }); });
    await waitFor(() => expect(result.current!.map.cells).toHaveLength(1));
  });

  /** With no file the map is empty; a read that fails keeps what is shown. */
  it('keeps the last map when a read fails, and is empty with no file', async () => {
    callBackendMock.mockResolvedValueOnce(answer([], { version: '' }));
    const { result } = renderHook(() => useSkylineMap());
    await waitFor(() => expect(result.current?.map.cells).toEqual([]));
    const shown = result.current;

    callBackendMock.mockRejectedValueOnce(new Error('Method not found'));
    await mapChanged();
    callBackendMock.mockResolvedValueOnce([]);
    await mapChanged();
    expect(result.current).toBe(shown);
  });

  /** A backend without the method gives no map and no error. */
  it('has no map when there is no such call', async () => {
    callBackendMock.mockRejectedValue(new Error('Method not found'));
    const { result } = renderHook(() => useSkylineMap());
    await waitFor(() => expect(callBackendMock).toHaveBeenCalled());
    expect(result.current).toBeNull();
  });

  /** With reduced motion asked for, nothing is animated. */
  it('marks nothing with reduced motion', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    callBackendMock.mockResolvedValueOnce(answer([]));
    const { result } = renderHook(() => useSkylineMap());
    await waitFor(() => expect(result.current).not.toBeNull());
    callBackendMock.mockResolvedValueOnce(answer([], { spots: [spot(215, 40, 'blocked')], version: '2' }));
    await mapChanged();
    await waitFor(() => expect(result.current!.map.version).toBe('2'));
    expect(result.current!.decisions).toEqual([]);
    vi.unstubAllGlobals();
  });

  /** Only a changed state counts, and a whole map arriving at once is not animated. */
  it('tells new decisions from a whole new map', () => {
    const before = answer([], { spots: [spot(205, 40, 'not_measured'), spot(215, 40, 'thin')] });
    const after = answer([], { spots: [spot(205, 40, 'clear'), spot(215, 40, 'thin'), spot(225, 40, 'not_measured')] });
    expect(newDecisions(before, after, 7)).toEqual([{ azimuth_deg: 205, height_deg: 40, state: 'clear', atMs: 7 }]);
    const many = answer([], { spots: [195, 205, 215, 225, 235, 245].map((az) => spot(az, 50, 'blocked')) });
    expect(newDecisions(before, many, 7)).toEqual([]);
  });
});
