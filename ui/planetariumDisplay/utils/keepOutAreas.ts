/**
 * @module keepOutAreas
 * @fileoverview Joins the cells of the backend's sky map into the areas the Planetarium fills and
 * the lines around the blocked ones. The backend decides what each cell is; this only joins
 * cells that look the same. With no scan running only two looks are left: blocked sky and sky nothing
 * is known of. Sky below the minimum altitude, measured blocked, assumed blocked or blocked but in
 * doubt is all blocked sky; sky through twigs is usable, so it counts as clear. While a scan runs,
 * sky through twigs and doubtful cells keep their own look. The one exception to "the backend
 * decides" is `withCells`, for a backend that sends no cells.
 *
 * The sky is cut into columns at every azimuth where a cell starts or ends; each column then
 * holds a few ranges of height, and lines are drawn only where blocked sky meets sky that is not.
 */

import type { HorizonZone, SkyCell, SkylineMapAnswer } from '../../common/types/backendTypes';
import type { SkylineView } from '../hooks/useSkylineMap';

/**
 * How an area is filled. ``unknown`` is sky nothing is known of. ``thin`` (sky seen through twigs)
 * is used only while a scan runs.
 */
export type SkyPaint = 'blocked' | 'thin' | 'unknown';

/**
 * A patch of sky between two azimuths and two altitudes, in degrees. It runs eastward from
 * ``start``. A line along the sky is a patch with no height or no width.
 */
export interface SkyBox {
  start: number;
  width: number;
  low: number;
  high: number;
}

/** A patch to fill. */
export interface SkyArea extends SkyBox {
  paint: SkyPaint;
  /** True for a cell that may not be right while a scan runs; it is hatched. */
  doubtful: boolean;
}

/** What to draw. */
export interface SkyAreas {
  areas: SkyArea[];
  /** The outline of the blocked sky. */
  edges: SkyBox[];
}

/** Heights and azimuths this close are the same: rounding. In degrees. */
const SAME_DEG = 1e-6;

/** A range of height in one column. */
interface Range {
  low: number;
  high: number;
  paint: SkyPaint;
  doubtful: boolean;
}

/**
 * Gives an azimuth from 0 up to 360.
 *
 * @param {number} azimuth - The azimuth, in degrees.
 * @returns {number} The same direction.
 */
export const wrapAzimuth = (azimuth: number): number => ((azimuth % 360) + 360) % 360;

/**
 * Gives the patch of sky a spot of the map stands for: its grid cell around it.
 *
 * @param {{ azimuth_deg: number; height_deg: number }} spot - The spot.
 * @param {number} azimuthStep - How wide a cell is.
 * @param {number} heightStep - How tall a cell is.
 * @returns {SkyBox} The patch.
 */
export function spotBox(
  spot: { azimuth_deg: number; height_deg: number },
  azimuthStep: number,
  heightStep: number,
): SkyBox {
  return {
    start: wrapAzimuth(spot.azimuth_deg - azimuthStep / 2),
    width: azimuthStep,
    low: Math.max(0, spot.height_deg - heightStep / 2),
    high: Math.min(90, spot.height_deg + heightStep / 2),
  };
}

/**
 * Stands in for the backend while a backend that was not restarted since the cells were added
 * sends none: the scan's readings, the stored keep-out zones where there is no reading, and the
 * minimum altitude. Without this the zones would not be shown until that restart.
 *
 * @param {SkylineView | null} view - The map as read, if one was.
 * @param {readonly HorizonZone[]} zones - The stored zones.
 * @param {number} lowestDeg - The minimum altitude in force; 0 for none.
 * @returns {SkylineView | null} The same view when it has cells, else one with these.
 */
export function withCells(
  view: SkylineView | null, zones: readonly HorizonZone[], lowestDeg: number,
): SkylineView | null {
  if (view?.map.cells || (!view && zones.length === 0 && lowestDeg <= 0)) return view;
  const map = view?.map ?? {
    version: '', scanning: false, azimuth_step_deg: 10, height_step_deg: 5, spots: [], planned: [], current: null,
  };
  const step = map.azimuth_step_deg;
  const readings = new Map(map.spots.map((spot) => [`${spot.azimuth_deg}/${spot.height_deg}`, spot]));
  const cells: SkyCell[] = [];
  // The columns lie around the scan's spots: from 5 degrees in steps of 10, or from 0 in steps of 5.
  for (let azimuth = step === 10 ? 5 : 0; azimuth < 360; azimuth += step) {
    const top = Math.max(0, ...zones.filter((zone) => {
      const span = zone.azimuth_end_deg - zone.azimuth_start_deg;
      return wrapAzimuth(azimuth - zone.azimuth_start_deg) < (span > 0 ? span : wrapAzimuth(span));
    }).map((zone) => zone.min_clear_altitude_deg));
    for (let height = 0; height <= 90; height += map.height_step_deg) {
      const spot = readings.get(`${azimuth}/${height}`);
      const known = { azimuth_deg: azimuth, height_deg: height, loss: null, assumed: false };
      if (spot && spot.state !== 'not_measured') {
        cells.push({ ...known, state: spot.state, doubtful: spot.doubtful, source: 'measured' });
      } else if (height < top) {
        cells.push({ ...known, state: 'blocked', doubtful: false, source: 'zone' });
      }
    }
  }
  return { map: { ...map, cells, min_altitude_deg: lowestDeg }, decisions: view?.decisions ?? [] };
}

/**
 * Gives the parts of ranges that are in one list and not in the other.
 *
 * @param {Range[]} first - Ranges that do not overlap, lowest first.
 * @param {Range[]} second - The same.
 * @returns {Array<[number, number]>} The heights where exactly one of them is, lowest first.
 */
function onlyOne(first: Range[], second: Range[]): Array<[number, number]> {
  const levels = [...first, ...second].flatMap((range) => [range.low, range.high]).sort((a, b) => a - b);
  const found: Array<[number, number]> = [];
  for (let level = 1; level < levels.length; level++) {
    const [low, high] = [levels[level - 1], levels[level]];
    if (high - low < SAME_DEG) continue;
    const middle = (low + high) / 2;
    const isIn = (ranges: Range[]): boolean => ranges.some((range) => range.low < middle && middle < range.high);
    if (isIn(first) === isIn(second)) continue;
    const last = found[found.length - 1];
    if (last && low - last[1] < SAME_DEG) last[1] = high;
    else found.push([low, high]);
  }
  return found;
}

/**
 * Joins touching ranges that look the same.
 *
 * @param {Range[]} ranges - Ranges, lowest first.
 * @returns {Range[]} The same height covered with as few ranges as can be.
 */
function joined(ranges: Range[]): Range[] {
  const result: Range[] = [];
  for (const range of ranges) {
    const last = result[result.length - 1];
    if (last && last.paint === range.paint && last.doubtful === range.doubtful && range.low - last.high < SAME_DEG) {
      last.high = Math.max(last.high, range.high);
    } else {
      result.push({ ...range });
    }
  }
  return result;
}

/**
 * Joins the cells of the sky map and the strip below the minimum altitude, which is blocked all
 * around and reaches exactly to the limit, also where that is inside a cell. While a scan runs,
 * unknown sky is left as it is, so the outlines of what is still to come stay clear.
 *
 * @param {SkylineMapAnswer | null} map - The sky map, if there is one.
 * @returns {SkyAreas} The areas to fill and the outline of the blocked sky.
 */
export function mergeSky(map: SkylineMapAnswer | null): SkyAreas {
  const lowest = map?.min_altitude_deg ?? 0;
  const isScanning = !!map?.scanning;
  const cellBoxes = (map?.cells ?? []).flatMap((cell) => {
    const { state } = cell;
    // Sky through twigs is drawn only while a scan runs, unknown sky only while none does.
    if (state === 'clear' || state === 'below_limit' || state === (isScanning ? 'unknown' : 'thin')) return [];
    const box = spotBox(cell, map!.azimuth_step_deg, map!.height_step_deg);
    const low = Math.max(box.low, lowest);
    if (box.high - low < SAME_DEG) return [];
    return [{ ...box, low, paint: state, doubtful: isScanning && cell.doubtful }];
  });
  const strip: SkyArea[] = lowest > 0
    ? [{ start: 0, width: 360, low: 0, high: lowest, paint: 'blocked', doubtful: false }]
    : [];
  const boxes = [...strip, ...cellBoxes].sort((a, b) => a.low - b.low);

  const breaks = boxes
    .flatMap((box) => [box.start, wrapAzimuth(box.start + box.width)])
    .sort((a, b) => a - b)
    .filter((azimuth, index, all) => index === 0 || azimuth - all[index - 1] > SAME_DEG);

  const areas: SkyArea[] = [];
  const edges: SkyBox[] = [];
  const blockedByColumn = breaks.map((start, index) => {
    const width = (index + 1 < breaks.length ? breaks[index + 1] : breaks[0] + 360) - start;
    const covers = (box: SkyBox): boolean => wrapAzimuth(start + width / 2 - box.start) < box.width;
    const ranges: Range[] = boxes.filter(covers).map(({ low, high, paint, doubtful }) => ({ low, high, paint, doubtful }));
    for (const range of joined(ranges)) areas.push({ start, width, ...range });

    const blocked = joined(
      ranges.filter((range) => range.paint === 'blocked').map((range) => ({ ...range, doubtful: false })),
    );
    for (const { low, high } of blocked) {
      if (high < 90 - SAME_DEG) edges.push({ start, width, low: high, high });
      // Nothing is open below the horizon, so no line runs along it.
      if (low > SAME_DEG) edges.push({ start, width, low, high: low });
    }
    return blocked;
  });

  // The sides: where a column is blocked and the one west of it is not, or the other way round.
  if (breaks.length > 1) {
    blockedByColumn.forEach((blocked, index) => {
      const west = blockedByColumn[(index + blockedByColumn.length - 1) % blockedByColumn.length];
      for (const [low, high] of onlyOne(west, blocked)) edges.push({ start: breaks[index], width: 0, low, high });
    });
  }
  return { areas, edges };
}
