/**
 * @module TelescopeOverlay
 * @fileoverview Marks where the telescope points on the Planetarium canvas: a reticle of fixed
 * screen size when zoomed out, and the camera's field outline once that is the larger of the two.
 */

import { tangentPlaneToSky } from '../../common/fitsViewer/wcs';
import { PlanetariumOverlay, ProjectionContext } from './overlayTypes';
import { pixelsPerDegree } from '../utils/projectionMath';

/** Inner circle radius for the telescope pointing crosshair, in pixels. */
const TELESCOPE_INNER_RADIUS_PX = 8;

/** Outer circle radius for the telescope pointing crosshair, in pixels. */
const TELESCOPE_OUTER_RADIUS_PX = 18;

/** Half-length of each crosshair arm extending beyond the outer circle, in pixels. */
const TELESCOPE_CROSSHAIR_ARM_PX = 30;

/** Color of the marker, bright enough to stand out from the grid and the stars. */
const TELESCOPE_COLOR = 'rgba(255, 82, 82, 0.95)';

/**
 * TelescopeOverlay Class
 *
 * Renders the current pointing position of the telescope when connected.
 */
export class TelescopeOverlay implements PlanetariumOverlay {
  id = 'telescope_pointer';
  name = 'Telescope Pointer';

  /**
   * Draws the marker at the telescope's RA and Dec.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - Projection context.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    const { telescopeRa: ra, telescopeDec: dec } = projectionContext;
    if (!projectionContext.showTelescope || !projectionContext.telescopeConnected || ra == null || dec == null) {
      return;
    }

    const point = projectionContext.projectCoords(ra, dec);
    if (!point.visible) return;

    context.save();
    context.strokeStyle = TELESCOPE_COLOR;
    context.lineWidth = 2;

    const { sensorFovWidthDeg: widthDeg, sensorFovHeightDeg: heightDeg } = projectionContext;
    const scale = pixelsPerDegree(projectionContext.width, projectionContext.height, projectionContext.fov);
    if (widthDeg && heightDeg && Math.min(widthDeg, heightDeg) * scale > 2 * TELESCOPE_OUTER_RADIUS_PX) {
      this.drawCameraField(context, projectionContext, { ra, dec }, widthDeg, heightDeg);
    } else {
      this.drawReticle(context, point);
    }
    context.restore();
  }

  /**
   * Outlines the camera's field around the pointing position, with north up.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - Projection context.
   * @param {{ra: number, dec: number}} center - The pointing position in degrees.
   * @param {number} widthDeg - Field width in degrees.
   * @param {number} heightDeg - Field height in degrees.
   * @returns {void}
   */
  private drawCameraField(
    context: CanvasRenderingContext2D, projectionContext: ProjectionContext,
    center: { ra: number; dec: number }, widthDeg: number, heightDeg: number,
  ): void {
    const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => {
      const corner = tangentPlaneToSky(center.ra, center.dec, (x * widthDeg) / 2, (y * heightDeg) / 2);
      return projectionContext.projectCoords(corner.raDegrees, corner.decDegrees);
    });
    context.beginPath();
    corners.forEach((corner, index) => {
      if (index === 0) context.moveTo(corner.x, corner.y);
      else context.lineTo(corner.x, corner.y);
    });
    context.closePath();
    context.stroke();
  }

  /**
   * Draws two circles with cross arms, the same size at every zoom.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {{x: number, y: number}} point - The pointing position on screen.
   * @returns {void}
   */
  private drawReticle(context: CanvasRenderingContext2D, point: { x: number; y: number }): void {
    for (const radius of [TELESCOPE_INNER_RADIUS_PX, TELESCOPE_OUTER_RADIUS_PX]) {
      context.beginPath();
      context.arc(point.x, point.y, radius, 0, 2 * Math.PI);
      context.stroke();
    }
    context.beginPath();
    for (const [x, y] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) {
      context.moveTo(point.x + x * TELESCOPE_INNER_RADIUS_PX, point.y + y * TELESCOPE_INNER_RADIUS_PX);
      context.lineTo(point.x + x * TELESCOPE_CROSSHAIR_ARM_PX, point.y + y * TELESCOPE_CROSSHAIR_ARM_PX);
    }
    context.stroke();
  }
}
