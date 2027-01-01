/**
 * @module KeepOutZonesOverlay
 * @fileoverview Draws where the sky is blocked: the cells of the backend's sky map and everything
 * below the telescope's minimum altitude (see `utils/keepOutAreas`). There are two looks: blocked
 * sky is a faint red with a thin outline, and sky nothing is known of a very faint gray. While a
 * scan runs there is more detail: sky through twigs is a paler red, a doubtful cell is hatched, the
 * spots still to come are outlined like mosaic panels, and there is no gray.
 *
 * All of it is fixed to the local horizon, so it does not depend on the time. Every patch is
 * sampled finely, because straight lines between far-apart corners would leave the curved
 * projection, and a patch behind the viewer would fill the wrong side. Cells of one kind are
 * filled as one path, so patches that touch get no seam.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import type { SkylineDecision, SkylineView } from '../hooks/useSkylineMap';
import { mergeSky, spotBox, type SkyBox } from '../utils/keepOutAreas';
import { createHorizontalProjector } from '../utils/projectionMath';
import { capAround, capReachesView, viewCullCosine, type SkyCap, type UnitVector } from '../utils/viewCull';
import type { PlanetariumOverlay, ProjectionContext } from './overlayTypes';

/** How much of the red shows in blocked sky: faint, so the stars and grid behind stay clear. */
const BLOCKED_OPACITY = 0.15;
/** Sky through twigs is clearly paler. */
const THIN_OPACITY = 0.06;
/** How much of the gray shows in sky nobody measured: enough to tell it from open sky. */
const UNKNOWN_OPACITY = 0.1;
/** How much of the red shows in the outline: clearly weaker than the telescope's cross. */
const EDGE_OPACITY = 0.5;
const HATCH_OPACITY = 0.3;
const HATCH_SPACING_PX = 8;
/** Outlines of spots still to come, and of those the scan cannot look at. */
const PLANNED_OPACITY = 0.5;
const UNREACHABLE_OPACITY = 0.2;
const CURRENT_LINE_PX = 2.5;

/** How long a new decision stands out, in milliseconds. */
export const DECISION_MS = 1000;
/** The red added to a newly blocked spot at its start; it fades to the usual tone. */
const DECISION_OPACITY = 0.5;

/** Widest step between two sampled azimuths, in degrees. */
export const ZONE_AZIMUTH_STEP_DEG = 1.5;
/** Tallest step between two sampled altitudes, in degrees. */
const ZONE_ALTITUDE_STEP_DEG = 5;

/**
 * A point farther than this from the view center is never on screen at any field of view, and
 * near the point opposite the center the projection runs off to infinity. Such cells are left
 * out. In degrees.
 */
const FARTHEST_DRAWN_DEG = 150;
/** The same limit as a distance on the stereographic plane, in degrees of view scale. */
const FARTHEST_DRAWN_RADIUS_DEG = (180 / Math.PI) * 2 * Math.tan((FARTHEST_DRAWN_DEG * Math.PI) / 360);

/** Sample points on the sky, and room for where they fall on the screen. */
interface Shape {
  azimuths: number[];
  altitudes: number[];
  /** Points in one column of a filled patch, column by column; 1 for a line. */
  rows: number;
  /** Each point's direction toward north, east and up, three numbers per point. */
  directions: Float64Array;
  /** The patch of the local sky the points cover, to skip a shape that is out of view. */
  cap: SkyCap;
  /** Screen positions. NaN for a point too far from the view. */
  x: Float64Array;
  y: Float64Array;
}

/** The camera of one frame, in the observer's own frame. */
interface Camera {
  project: (north: number, east: number, up: number) => { x: number; y: number };
  /** The direction of the view's center, and how far from it the view reaches, in radians. */
  middle: UnitVector;
  viewRadius: number;
}

/**
 * Gives the direction of a place in the observer's own frame: x toward north, y toward east, z up.
 *
 * @param {number} altitude - Altitude in degrees.
 * @param {number} azimuth - Azimuth in degrees.
 * @returns {UnitVector} The direction.
 */
function horizontalDirection(altitude: number, azimuth: number): UnitVector {
  const altitudeRad = (altitude * Math.PI) / 180;
  const azimuthRad = (azimuth * Math.PI) / 180;
  const level = Math.cos(altitudeRad);
  return { x: level * Math.cos(azimuthRad), y: level * Math.sin(azimuthRad), z: Math.sin(altitudeRad) };
}

/** Everything to draw, sampled once for a map. */
interface Prepared {
  unknown: Shape[];
  blocked: Shape[];
  thin: Shape[];
  doubtful: Shape[];
  edges: Shape[];
  planned: Shape[];
  unreachable: Shape[];
  current: { area: Shape; ring: Shape } | null;
  decisions: Array<{ decision: SkylineDecision; area: Shape; ring: Shape }>;
}

/**
 * Gives evenly spaced values from one end to the other.
 *
 * @param {number} from - The first value.
 * @param {number} length - How far it goes.
 * @param {number} step - The longest step.
 * @returns {number[]} The values; just the first one for no length.
 */
function steps(from: number, length: number, step: number): number[] {
  const count = Math.ceil(length / step - 1e-9);
  return Array.from({ length: count + 1 }, (_, index) => (count === 0 ? from : from + (length * index) / count));
}

/**
 * Gives the altitudes the patches of one map are sampled at: every height where one starts or ends,
 * and more between two of them that are farther apart than the tallest step. Patches side by side
 * then share the points of their common side, so no hairline shows between them.
 *
 * @param {number[]} ends - Where the patches start and end, in any order.
 * @returns {number[]} The altitudes, lowest first.
 */
export function sampleAltitudes(ends: number[]): number[] {
  const levels = [...ends].sort((a, b) => a - b).filter((level, index, all) => index === 0 || level - all[index - 1] > 1e-6);
  return levels.flatMap((level, index) => (
    index === 0 ? [level] : steps(levels[index - 1], level - levels[index - 1], ZONE_ALTITUDE_STEP_DEG).slice(1)
  ));
}

/**
 * Makes the sample points of a list of places.
 *
 * @param {number[]} azimuths - Azimuth of each point.
 * @param {number[]} altitudes - Altitude of each point.
 * @param {number} rows - Points in one column.
 * @returns {Shape} The shape.
 */
const shapeOf = (azimuths: number[], altitudes: number[], rows: number): Shape => {
  const points = azimuths.map((azimuth, index) => horizontalDirection(altitudes[index], azimuth));
  const directions = new Float64Array(points.length * 3);
  points.forEach(({ x, y, z }, index) => directions.set([x, y, z], index * 3));
  return {
    azimuths, altitudes, rows, directions, cap: capAround(points[Math.floor(points.length / 2)], points),
    x: new Float64Array(azimuths.length), y: new Float64Array(azimuths.length),
  };
};

/**
 * Samples a patch as a grid to fill, or a patch with no width or height as a line.
 *
 * @param {SkyBox} box - The patch.
 * @param {number[]} [altitudes] - The heights to sample the map's patches at (see sampleAltitudes);
 *   the patch's own when absent.
 * @returns {Shape} Its points, column by column from the start, each from the bottom up.
 */
export function gridShape(box: SkyBox, altitudes: number[] = sampleAltitudes([box.low, box.high])): Shape {
  const columns = steps(box.start, box.width, ZONE_AZIMUTH_STEP_DEG);
  const rows = altitudes.filter((altitude) => altitude > box.low - 1e-6 && altitude < box.high + 1e-6);
  return shapeOf(
    columns.flatMap((azimuth) => rows.map(() => azimuth)),
    columns.flatMap(() => rows),
    rows.length,
  );
}

/**
 * Samples the closed line around a patch.
 *
 * @param {SkyBox} box - The patch.
 * @returns {Shape} The points: along the bottom, up, along the top and down again.
 */
function ringShape(box: SkyBox): Shape {
  const along = steps(box.start, box.width, ZONE_AZIMUTH_STEP_DEG);
  const up = steps(box.low, box.high - box.low, ZONE_ALTITUDE_STEP_DEG);
  const end = along[along.length - 1];
  return shapeOf(
    [...along, ...up.map(() => end), ...[...along].reverse(), ...up.map(() => box.start)],
    [...along.map(() => box.low), ...up, ...along.map(() => box.high), ...[...up].reverse()],
    1,
  );
}

/**
 * Joins the map's cells and samples the result.
 *
 * @param {SkylineView | null} view - The sky map and new decisions.
 * @returns {Prepared} What to draw.
 */
function prepare(view: SkylineView | null): Prepared {
  const map = view?.map ?? null;
  const { areas, edges } = mergeSky(map);
  const boxOf = (spot: { azimuth_deg: number; height_deg: number }): SkyBox => (
    spotBox(spot, map!.azimuth_step_deg, map!.height_step_deg)
  );
  const areaAndRing = (box: SkyBox) => ({ area: gridShape(box), ring: ringShape(box) });
  const isScanning = !!map?.scanning;
  const altitudes = sampleAltitudes([...areas, ...edges].flatMap(({ low, high }) => [low, high]));
  const sampled = (box: SkyBox): Shape => gridShape(box, altitudes);
  return {
    unknown: areas.filter((area) => area.paint === 'unknown').map(sampled),
    blocked: areas.filter((area) => area.paint === 'blocked').map(sampled),
    thin: areas.filter((area) => area.paint === 'thin').map(sampled),
    doubtful: areas.filter((area) => area.doubtful).map(sampled),
    edges: edges.map(sampled),
    planned: isScanning ? map.planned.map((spot) => ringShape(boxOf(spot))) : [],
    unreachable: isScanning
      ? map.spots.filter((spot) => spot.state === 'not_measured').map((spot) => ringShape(boxOf(spot)))
      : [],
    current: isScanning && map.current ? areaAndRing(boxOf(map.current)) : null,
    decisions: (view?.decisions ?? []).map((decision) => ({ decision, ...areaAndRing(boxOf(decision)) })),
  };
}

/**
 * KeepOutZonesOverlay Class
 *
 * Draws the blocked sky, under the telescope marker and the ground.
 */
export class KeepOutZonesOverlay implements PlanetariumOverlay {
  id = 'keep_out_zones';
  name = 'Keep-out Zones';

  private view: SkylineView | null | undefined;
  private prepared: Prepared | null = null;
  /** The camera of the frame being drawn. */
  private camera: Camera | null = null;

  /**
   * Says whether a new decision is still standing out, so the map should go on drawing.
   *
   * @param {ProjectionContext} projectionContext - The layer switch and the map.
   * @returns {boolean} True while something fades.
   */
  wantsAnotherFrame(projectionContext: ProjectionContext): boolean {
    const { showKeepOutZones, skylineMap } = projectionContext;
    const now = performance.now();
    return !!showKeepOutZones && !!skylineMap?.decisions.some((decision) => now - decision.atMs < DECISION_MS);
  }

  /**
   * Draws the areas, their outline and, while a scan runs, what it has still to do.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - View, projection and map.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    const { showKeepOutZones, skylineMap } = projectionContext;
    const hasMap = !!skylineMap && (
      !!skylineMap.map.cells?.length || skylineMap.map.scanning || skylineMap.map.min_altitude_deg > 0
    );
    if (!showKeepOutZones || !hasMap) return;
    if (!this.prepared || skylineMap !== this.view) {
      this.view = skylineMap;
      this.prepared = prepare(skylineMap);
    }
    const prepared = this.prepared;
    const red = readThemeToken('--danger-red', '#e01b24');
    const { width, height, fov, centerAlt, centerAz } = projectionContext;
    this.camera = {
      project: createHorizontalProjector(centerAlt, centerAz, fov, width, height),
      middle: horizontalDirection(centerAlt, centerAz),
      viewRadius: Math.acos(viewCullCosine(width, height, fov)),
    };

    context.save();
    context.lineJoin = 'round';
    this.fill(context, prepared.unknown, readThemeToken('--sky-unknown', '#9c9c9c'), UNKNOWN_OPACITY, projectionContext);
    this.fill(context, prepared.thin, red, THIN_OPACITY, projectionContext);
    this.fill(context, prepared.blocked, red, BLOCKED_OPACITY, projectionContext);
    this.hatch(context, prepared.doubtful, red, HATCH_OPACITY, projectionContext);
    this.stroke(context, prepared.edges, red, EDGE_OPACITY, 1, projectionContext);
    this.drawScan(context, prepared, projectionContext);
    this.drawDecisions(context, prepared, red, projectionContext);
    context.restore();
  }

  /**
   * Outlines what a running scan has still to look at, and highlights where it is.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Prepared} prepared - What to draw.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private drawScan(
    context: CanvasRenderingContext2D, prepared: Prepared, projectionContext: ProjectionContext,
  ): void {
    if (!prepared.planned.length && !prepared.unreachable.length && !prepared.current) return;
    // The colors of the mosaic panels.
    const outline = readThemeToken('--framing-outline', 'currentColor');
    this.stroke(context, prepared.unreachable, outline, UNREACHABLE_OPACITY, 1, projectionContext);
    this.stroke(context, prepared.planned, outline, PLANNED_OPACITY, 1, projectionContext);
    if (prepared.current) {
      this.fill(context, [prepared.current.area], readThemeToken('--framing-fill', 'transparent'), 1, projectionContext);
      this.stroke(context, [prepared.current.ring], outline, 1, CURRENT_LINE_PX, projectionContext);
    }
  }

  /**
   * Draws the decisions still standing out: a blocked or thin spot starts strong and settles,
   * a clear one flashes its outline once.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Prepared} prepared - What to draw.
   * @param {string} red - The color of blocked sky.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private drawDecisions(
    context: CanvasRenderingContext2D, prepared: Prepared, red: string, projectionContext: ProjectionContext,
  ): void {
    const now = performance.now();
    for (const { decision, area, ring } of prepared.decisions) {
      const left = 1 - (now - decision.atMs) / DECISION_MS;
      if (left <= 0) continue;
      if (decision.state === 'clear') {
        const outline = readThemeToken('--framing-outline', 'currentColor');
        this.stroke(context, [ring], outline, left, CURRENT_LINE_PX, projectionContext);
      } else {
        const strength = decision.state === 'thin' ? DECISION_OPACITY / 2 : DECISION_OPACITY;
        this.fill(context, [area], red, strength * left, projectionContext);
      }
    }
  }

  /**
   * Fills patches as one path.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape[]} shapes - The patches.
   * @param {string} color - The color.
   * @param {number} opacity - How much of it shows.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private fill(
    context: CanvasRenderingContext2D, shapes: Shape[], color: string, opacity: number,
    projectionContext: ProjectionContext,
  ): void {
    if (!shapes.length) return;
    context.fillStyle = color;
    context.globalAlpha = opacity;
    context.beginPath();
    shapes.forEach((shape) => this.addCells(context, shape, projectionContext));
    context.fill();
  }

  /**
   * Draws lines as one path.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape[]} shapes - The lines.
   * @param {string} color - The color.
   * @param {number} opacity - How much of it shows.
   * @param {number} widthPx - Line width.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private stroke(
    context: CanvasRenderingContext2D, shapes: Shape[], color: string, opacity: number, widthPx: number,
    projectionContext: ProjectionContext,
  ): void {
    if (!shapes.length) return;
    context.strokeStyle = color;
    context.globalAlpha = opacity;
    context.lineWidth = widthPx;
    context.beginPath();
    shapes.forEach((shape) => this.addLine(context, shape, projectionContext));
    context.stroke();
  }

  /**
   * Draws slanted lines across patches.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape[]} shapes - The patches.
   * @param {string} color - The color of the lines.
   * @param {number} opacity - How much of it shows.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private hatch(
    context: CanvasRenderingContext2D, shapes: Shape[], color: string, opacity: number,
    projectionContext: ProjectionContext,
  ): void {
    if (!shapes.length) return;
    const { width, height } = projectionContext;
    context.save();
    context.beginPath();
    shapes.forEach((shape) => this.addCells(context, shape, projectionContext));
    context.clip();
    context.strokeStyle = color;
    context.globalAlpha = opacity;
    context.lineWidth = 1;
    context.beginPath();
    for (let offset = -height; offset < width; offset += HATCH_SPACING_PX) {
      context.moveTo(offset, height);
      context.lineTo(offset + height, 0);
    }
    context.stroke();
    context.restore();
  }

  /**
   * Works out where the points of a shape fall on the screen.
   *
   * @param {Shape} shape - The shape.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {boolean} False when the whole shape is out of view, so nothing was worked out.
   */
  private project(shape: Shape, projectionContext: ProjectionContext): boolean {
    const camera = this.camera!;
    if (!capReachesView(shape.cap, camera.middle, camera.viewRadius)) return false;
    const { width, height, fov } = projectionContext;
    const farthest = (Math.min(width, height) / fov) * FARTHEST_DRAWN_RADIUS_DEG;
    const { directions } = shape;
    for (let index = 0; index < shape.azimuths.length; index++) {
      const point = camera.project(directions[index * 3], directions[index * 3 + 1], directions[index * 3 + 2]);
      const isNear = Math.hypot(point.x - width / 2, point.y - height / 2) <= farthest;
      shape.x[index] = isNear ? point.x : Number.NaN;
      shape.y[index] = isNear ? point.y : Number.NaN;
    }
    return true;
  }

  /**
   * Adds the cells of a patch that reach the canvas to the path. A cell counts by the box
   * around its corners, so one that covers the whole zoomed-in view is kept although every
   * corner is off screen.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape} shape - The patch.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private addCells(context: CanvasRenderingContext2D, shape: Shape, projectionContext: ProjectionContext): void {
    if (!this.project(shape, projectionContext)) return;
    const { width, height } = projectionContext;
    const { x, y, rows } = shape;
    for (let lowLeft = 0; lowLeft + rows + 1 < x.length; lowLeft++) {
      if (lowLeft % rows === rows - 1) continue;
      const highLeft = lowLeft + 1;
      const lowRight = lowLeft + rows;
      const highRight = lowRight + 1;
      // NaN (a point too far away) makes every comparison false, so the cell is left out.
      const left = Math.min(x[lowLeft], x[highLeft], x[lowRight], x[highRight]);
      const right = Math.max(x[lowLeft], x[highLeft], x[lowRight], x[highRight]);
      const upper = Math.min(y[lowLeft], y[highLeft], y[lowRight], y[highRight]);
      const lower = Math.max(y[lowLeft], y[highLeft], y[lowRight], y[highRight]);
      if (!(right >= 0 && left <= width && lower >= 0 && upper <= height)) continue;
      context.moveTo(x[lowLeft], y[lowLeft]);
      context.lineTo(x[highLeft], y[highLeft]);
      context.lineTo(x[highRight], y[highRight]);
      context.lineTo(x[lowRight], y[lowRight]);
      context.closePath();
    }
  }

  /**
   * Adds the pieces of a line that can reach the canvas to the path.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape} shape - The line.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private addLine(context: CanvasRenderingContext2D, shape: Shape, projectionContext: ProjectionContext): void {
    if (!this.project(shape, projectionContext)) return;
    const { width, height } = projectionContext;
    const { x, y } = shape;
    for (let from = 0; from + 1 < x.length; from++) {
      const to = from + 1;
      // NaN makes the comparisons false.
      const reachesCanvas =
        Math.max(x[from], x[to]) >= 0 && Math.min(x[from], x[to]) <= width &&
        Math.max(y[from], y[to]) >= 0 && Math.min(y[from], y[to]) <= height;
      if (!reachesCanvas) continue;
      context.moveTo(x[from], y[from]);
      context.lineTo(x[to], y[to]);
    }
  }
}
