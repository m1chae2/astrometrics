/**
 * @module SunOverlay
 * @fileoverview Draws the Sun on the sky map: a disk of its true size, never smaller than can
 * be seen, with its name in the badge the named targets have.
 *
 * Below the horizon it is treated as the other objects are: the ground, drawn later, covers it.
 */

import { readThemeToken } from '../../common/utils/themeToken';
import { pixelsPerDegree } from '../utils/projectionMath';
import { sunAt } from '../utils/sunPlace';
import { shouldOccludeBelowHorizon } from './overlayShared';
import type { PlanetariumOverlay, ProjectionContext } from './overlayTypes';
import { chooseTargetLabels } from './targetLabels';
import { drawTargetLabels, readLabelStyle } from './TargetOverlay';

/** Half the Sun's width on the sky, in degrees. */
const SUN_RADIUS_DEG = 0.266;
/** The smallest radius the disk is drawn with, in pixels. */
export const SUN_MIN_RADIUS_PX = 7;

/**
 * SunOverlay Class
 *
 * Draws the Sun where it is at the shown time.
 */
export class SunOverlay implements PlanetariumOverlay {
  id = 'sun';
  name = 'Sun';

  /**
   * Draws the disk and the name, when the Sun is on the canvas.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - View, projection, shown time and the Sun's places.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    const { sunPlaces, timeMs, width, height, fov, centerAlt, showEnvironment } = projectionContext;
    if (!sunPlaces?.length || timeMs === undefined) return;
    const sun = sunAt(sunPlaces, timeMs);
    if (!sun) return;
    const point = projectionContext.projectCoords(sun.ra, sun.dec);
    const radiusPx = Math.max(SUN_MIN_RADIUS_PX, SUN_RADIUS_DEG * pixelsPerDegree(width, height, fov));
    if (
      point.x + radiusPx < 0 || point.x - radiusPx > width ||
      point.y + radiusPx < 0 || point.y - radiusPx > height
    ) return;

    context.save();
    context.setLineDash([]);
    // The color of a G star, which the Sun is.
    context.fillStyle = readThemeToken('--star-color-g', '#ffe98a');
    context.beginPath();
    context.arc(point.x, point.y, radiusPx, 0, 2 * Math.PI);
    context.fill();

    // A name must not stick up out of the ground that hides its disk.
    if (!shouldOccludeBelowHorizon(showEnvironment, centerAlt, fov, point.alt)) {
      const style = readLabelStyle();
      context.font = style.font;
      const marker = { kind: 'ring' as const, x: point.x, y: point.y, radiusPx };
      drawTargetLabels(context, chooseTargetLabels(
        [{ id: this.id, name: this.name, marker }], width, height, new Map(),
        (name) => context.measureText(name).width,
      ), style);
    }
    context.restore();
  }
}
