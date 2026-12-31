/**
 * @module AlignmentOverlay
 * @fileoverview Renders the Sync markers (where the telescope pointed on the chosen night) and the
 * KStars/Ekos Polar Alignment Assistant (PAA) projections on the Planetarium canvas. How well each
 * target was tracked is told by the numbers in its card, not drawn on the sky.
 */

import { PlanetariumOverlay, ProjectionContext } from './overlayTypes';
import { PolarAlignmentStatus } from '../../common/types/backendTypes';
import { ALIGNMENT_RETICLE_RADIUS_PX as RETICLE_RADIUS_PX, ALIGNMENT_ARROW_HEAD_PX as ARROW_HEAD_PX } from './constants';

/**
 * Normalizes RA from hours (0..24) or degrees to decimal degrees (0..360).
 *
 * @param {number | null | undefined} ra - RA in hours or degrees.
 * @returns {number} RA in decimal degrees.
 */
function normalizeRaDeg(ra: number | null | undefined): number {
  if (ra === null || ra === undefined || isNaN(ra)) return 0;
  return ((ra % 360.0) + 360.0) % 360.0;
}

/**
 * Returns error-magnitude color coding.
 *
 * @param {number} errorArcsec - Total error in arcseconds.
 * @param {string} status - Attempt status string.
 * @returns {string} CSS rgba color string.
 */
function getErrorColor(errorArcsec: number, status: string): string {
  if (status === 'failed') return 'rgba(239, 68, 68, 0.95)'; // Red
  if (errorArcsec <= 30.0 || status === 'aligned') return 'rgba(16, 185, 129, 0.95)'; // Emerald
  if (errorArcsec <= 180.0 || status === 'warning') return 'rgba(245, 158, 11, 0.95)'; // Amber
  return 'rgba(239, 68, 68, 0.95)'; // Red
}

/**
 * AlignmentOverlay Class
 *
 * Implements PlanetariumOverlay to project the Sync markers and the polar alignment assistant
 * measurements onto the celestial sphere.
 */
export class AlignmentOverlay implements PlanetariumOverlay {
  id = 'alignment_overlay';
  name = 'Sync Markers & Polar Alignment';

  /**
   * Main draw method called by CelestialSkyMap.
   *
   * @param {CanvasRenderingContext2D} context - Canvas 2D context.
   * @param {ProjectionContext} projectionContext - Projection viewport context.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    context.save();

    // 1. Where the telescope pointed, only when chosen under Layers.
    if (projectionContext.showSyncMarkers) this.drawSyncMarkers(context, projectionContext);

    // 2. Draw Polar Alignment Assistant (PAA) Vectors & Pole Reticle
    this.drawPolarAlignment(context, projectionContext);

    context.restore();
  }

  /**
   * Draws one marker for each place the telescope pointed, and an arrow for a large first error.
   * The markers carry no text, so they never cover the names on the sky.
   *
   * @param {CanvasRenderingContext2D} context - Canvas 2D context.
   * @param {ProjectionContext} projectionContext - Projection viewport context.
   * @returns {void}
   */
  private drawSyncMarkers(
    context: CanvasRenderingContext2D,
    projectionContext: ProjectionContext
  ): void {
    (projectionContext.alignmentTargets || []).forEach((cluster) => {
      const screenPt = projectionContext.projectCoords(cluster.mean_ra_deg, cluster.mean_dec_deg);
      if (!screenPt.visible) return;

      const isTracked = cluster.frame_count > 1;
      const color = getErrorColor(
        isTracked ? cluster.rms_total_arcsec : cluster.initial_error_arcsec,
        isTracked ? 'aligned' : 'warning',
      );
      context.strokeStyle = color;
      context.fillStyle = color;
      context.lineWidth = 1.5;

      context.beginPath();
      context.moveTo(screenPt.x, screenPt.y - RETICLE_RADIUS_PX);
      context.lineTo(screenPt.x + RETICLE_RADIUS_PX, screenPt.y);
      context.lineTo(screenPt.x, screenPt.y + RETICLE_RADIUS_PX);
      context.lineTo(screenPt.x - RETICLE_RADIUS_PX, screenPt.y);
      context.closePath();
      context.stroke();

      context.beginPath();
      context.arc(screenPt.x, screenPt.y, 2, 0, 2 * Math.PI);
      context.fill();

      // The error right after the slew, when it is large (> 30").
      if (cluster.initial_error_arcsec <= 30.0) return;
      const first = cluster.time_series?.[0];
      const dRa = first?.delta_ra_arcsec || 0;
      const dDec = first?.delta_dec_arcsec || 0;
      const lengthPx = Math.min(55, Math.max(16, Math.sqrt(cluster.initial_error_arcsec) * 2.8));
      const angle = Math.atan2(-dDec, dRa);

      const tipX = screenPt.x + Math.cos(angle) * lengthPx;
      const tipY = screenPt.y + Math.sin(angle) * lengthPx;

      context.strokeStyle = 'rgba(239, 68, 68, 0.85)';
      context.fillStyle = 'rgba(239, 68, 68, 0.85)';

      context.beginPath();
      context.moveTo(screenPt.x, screenPt.y);
      context.lineTo(tipX, tipY);
      context.stroke();

      context.beginPath();
      context.moveTo(tipX, tipY);
      context.lineTo(
        tipX - ARROW_HEAD_PX * Math.cos(angle - Math.PI / 6),
        tipY - ARROW_HEAD_PX * Math.sin(angle - Math.PI / 6)
      );
      context.lineTo(
        tipX - ARROW_HEAD_PX * Math.cos(angle + Math.PI / 6),
        tipY - ARROW_HEAD_PX * Math.sin(angle + Math.PI / 6)
      );
      context.closePath();
      context.fill();
    });
  }

  /**
   * Draws True Pole reticle, Mount RA Axis pole, and PAA error vector.
   */
  private drawPolarAlignment(
    context: CanvasRenderingContext2D,
    projectionContext: ProjectionContext
  ): void {
    const isNorth = projectionContext.observerLat >= 0;
    const truePoleDec = isNorth ? 90.0 : -90.0;
    const truePolePt = projectionContext.projectCoords(0.0, truePoleDec);
    const polarStatus: PolarAlignmentStatus | null = projectionContext.polarAlignment ?? null;

    // If Polar Alignment Assistant telemetry is available
    if (polarStatus && polarStatus.total_error_arcsec !== null && polarStatus.total_error_arcsec !== undefined) {
      const poleRa = polarStatus.pole_ra !== null && polarStatus.pole_ra !== undefined
        ? normalizeRaDeg(polarStatus.pole_ra)
        : 0.0;
      const poleDec = polarStatus.pole_dec !== null && polarStatus.pole_dec !== undefined
        ? polarStatus.pole_dec
        : truePoleDec;

      const mountPolePt = projectionContext.projectCoords(poleRa, poleDec);

      if (mountPolePt.visible) {
        // Mount Axis Reticle (Cyan)
        context.strokeStyle = 'rgba(6, 182, 212, 0.95)';
        context.fillStyle = 'rgba(6, 182, 212, 0.95)';
        context.lineWidth = 1.5;

        context.beginPath();
        context.arc(mountPolePt.x, mountPolePt.y, 10, 0, 2 * Math.PI);
        context.stroke();

        context.beginPath();
        context.arc(mountPolePt.x, mountPolePt.y, 2, 0, 2 * Math.PI);
        context.fill();

        context.font = '10px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
        context.fillText('Mount RA Axis', mountPolePt.x + 14, mountPolePt.y + 12);

        // Vector from Mount Pole to True Pole
        if (truePolePt.visible) {
          context.strokeStyle = 'rgba(239, 68, 68, 0.9)';
          context.lineWidth = 2;
          context.setLineDash([3, 3]);

          context.beginPath();
          context.moveTo(mountPolePt.x, mountPolePt.y);
          context.lineTo(truePolePt.x, truePolePt.y);
          context.stroke();
          context.setLineDash([]);
        }
      }

      // Draw PAA measurement points along rotation arc
      if (polarStatus.paa_points && polarStatus.paa_points.length > 0) {
        context.strokeStyle = 'rgba(168, 85, 247, 0.7)';
        context.fillStyle = 'rgba(168, 85, 247, 0.9)';
        context.lineWidth = 1;

        polarStatus.paa_points.forEach((pt, idx) => {
          const ptScreen = projectionContext.projectCoords(normalizeRaDeg(pt.ra), pt.dec);
          if (ptScreen.visible) {
            context.beginPath();
            context.arc(ptScreen.x, ptScreen.y, 5, 0, 2 * Math.PI);
            context.stroke();
            context.fill();
            context.font = '9px monospace';
            context.fillText(`PAA #${idx + 1}`, ptScreen.x + 7, ptScreen.y - 4);
          }
        });
      }
    }
  }
}
