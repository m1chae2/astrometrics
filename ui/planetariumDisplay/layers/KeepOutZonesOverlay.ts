/**
 * @module KeepOutZonesOverlay
 * @fileoverview Draws where the sky is blocked by trees and houses: the cells of the backend's sky
 * map (see `utils/keepOutAreas`). Blocked sky is a faint red with a thin outline, sky through twigs
 * a paler red, sky only assumed to be blocked a paler red with dots, sky nothing is known of a very
 * faint gray, and a doubtful cell is hatched. The telescope's minimum altitude is a thin orange
 * line all around, and the sky under it is hatched faintly the other way. While a scan runs, the
 * spots still to come are outlined like mosaic panels and there is no gray.
 *
 * All of it is fixed to the local horizon, so it does not depend on the time. Every patch is
 * sampled finely, because straight lines between far-apart corners would leave the curved
 * projection, and a patch behind the viewer would fill the wrong side. Cells of one kind are
 * filled as one path, so patches that touch get no seam.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import type { SkylineDecision, SkylineView } from '../hooks/useSkylineMap';
import { mergeSky, spotBox, type SkyBox } from '../utils/keepOutAreas';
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
/** Sky only assumed to be blocked: paler than measured, and dotted so it never looks the same. */
const ASSUMED_OPACITY = 0.06;
const DOT_OPACITY = 0.35;
const DOT_SPACING_PX = 9;
const DOT_SIZE_PX = 1.5;
/** The hatch under the minimum altitude, faint enough to read the stars through, and its line. */
const LIMIT_HATCH_OPACITY = 0.2;
const LIMIT_LINE_OPACITY = 0.7;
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
  /** Screen positions. NaN for a point too far from the view. */
  x: Float64Array;
  y: Float64Array;
}

/** Everything to draw, sampled once for a map. */
interface Prepared {
  unknown: Shape[];
  blocked: Shape[];
  assumed: Shape[];
  thin: Shape[];
  /** The sky under the minimum altitude and the line at it; null with no limit. */
  limit: { strip: Shape; line: Shape } | null;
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
 * Makes the sample points of a list of places.
 *
 * @param {number[]} azimuths - Azimuth of each point.
 * @param {number[]} altitudes - Altitude of each point.
 * @param {number} rows - Points in one column.
 * @returns {Shape} The shape.
 */
const shapeOf = (azimuths: number[], altitudes: number[], rows: number): Shape => ({
  azimuths, altitudes, rows, x: new Float64Array(azimuths.length), y: new Float64Array(azimuths.length),
});

/**
 * Samples a patch as a grid to fill, or a patch with no width or height as a line.
 *
 * @param {SkyBox} box - The patch.
 * @returns {Shape} Its points, column by column from the start, each from the bottom up.
 */
export function gridShape(box: SkyBox): Shape {
  const columns = steps(box.start, box.width, ZONE_AZIMUTH_STEP_DEG);
  const rows = steps(box.low, box.high - box.low, ZONE_ALTITUDE_STEP_DEG);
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
  const lowest = map?.min_altitude_deg ?? 0;
  const around = steps(0, 360, ZONE_AZIMUTH_STEP_DEG);
  return {
    unknown: areas.filter((area) => area.paint === 'unknown').map(gridShape),
    blocked: areas.filter((area) => area.paint === 'blocked').map(gridShape),
    assumed: areas.filter((area) => area.paint === 'assumed').map(gridShape),
    thin: areas.filter((area) => area.paint === 'thin').map(gridShape),
    limit: lowest > 0
      ? {
        strip: gridShape({ start: 0, width: 360, low: 0, high: lowest }),
        line: shapeOf(around, around.map(() => lowest), 1),
      }
      : null,
    doubtful: areas.filter((area) => area.doubtful).map(gridShape),
    edges: edges.map(gridShape),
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

    context.save();
    context.lineJoin = 'round';
    this.fill(context, prepared.unknown, readThemeToken('--sky-unknown', '#9c9c9c'), UNKNOWN_OPACITY, projectionContext);
    this.fill(context, prepared.thin, red, THIN_OPACITY, projectionContext);
    this.fill(context, prepared.blocked, red, BLOCKED_OPACITY, projectionContext);
    this.fill(context, prepared.assumed, red, ASSUMED_OPACITY, projectionContext);
    this.dot(context, prepared.assumed, red, projectionContext);
    this.hatch(context, prepared.doubtful, red, HATCH_OPACITY, false, projectionContext);
    if (prepared.limit) {
      const orange = readThemeToken('--warning-orange', '#ff9800');
      this.hatch(context, [prepared.limit.strip], orange, LIMIT_HATCH_OPACITY, true, projectionContext);
      this.stroke(context, [prepared.limit.line], orange, LIMIT_LINE_OPACITY, 1, projectionContext);
    }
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
   * @param {boolean} isFalling - Lines from the upper left to the lower right, else the other way.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private hatch(
    context: CanvasRenderingContext2D, shapes: Shape[], color: string, opacity: number, isFalling: boolean,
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
      context.moveTo(offset, isFalling ? 0 : height);
      context.lineTo(offset + height, isFalling ? height : 0);
    }
    context.stroke();
    context.restore();
  }

  /**
   * Draws rows of small dots across patches: a dashed line for each row.
   *
   * @param {CanvasRenderingContext2D} context - The canvas.
   * @param {Shape[]} shapes - The patches.
   * @param {string} color - The color of the dots.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private dot(
    context: CanvasRenderingContext2D, shapes: Shape[], color: string, projectionContext: ProjectionContext,
  ): void {
    if (!shapes.length) return;
    const { width, height } = projectionContext;
    context.save();
    context.beginPath();
    shapes.forEach((shape) => this.addCells(context, shape, projectionContext));
    context.clip();
    context.strokeStyle = color;
    context.globalAlpha = DOT_OPACITY;
    context.lineWidth = DOT_SIZE_PX;
    context.setLineDash([DOT_SIZE_PX, DOT_SPACING_PX - DOT_SIZE_PX]);
    context.beginPath();
    for (let row = DOT_SPACING_PX / 2; row < height; row += DOT_SPACING_PX) {
      context.moveTo(0, row);
      context.lineTo(width, row);
    }
    context.stroke();
    context.restore();
  }

  /**
   * Works out where the points of a shape fall on the screen.
   *
   * @param {Shape} shape - The shape.
   * @param {ProjectionContext} projectionContext - The projection.
   * @returns {void}
   */
  private project(shape: Shape, projectionContext: ProjectionContext): void {
    const { width, height, fov, projectAltAz, getRaDec, projectCoords } = projectionContext;
    const farthest = (Math.min(width, height) / fov) * FARTHEST_DRAWN_RADIUS_DEG;
    for (let index = 0; index < shape.azimuths.length; index++) {
      const altitude = shape.altitudes[index];
      const azimuth = shape.azimuths[index];
      let point: { x: number; y: number };
      if (projectAltAz) {
        point = projectAltAz(altitude, azimuth);
      } else {
        const sky = getRaDec(altitude, azimuth);
        point = projectCoords(sky.ra, sky.dec);
      }
      const isNear = Math.hypot(point.x - width / 2, point.y - height / 2) <= farthest;
      shape.x[index] = isNear ? point.x : Number.NaN;
      shape.y[index] = isNear ? point.y : Number.NaN;
    }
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
    this.project(shape, projectionContext);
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
    this.project(shape, projectionContext);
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
