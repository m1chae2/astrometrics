/**
 * @module hitTesting
 * @fileoverview Spatial hit-testing utilities for the Planetarium canvas viewport.
 *
 * Provides findNearestSource(), which finds the closest visible celestial object
 * to a pixel click position by projecting each source into screen space and
 * computing Euclidean distance. Extracted from CelestialSkyMap to keep the
 * engine component free of overlay-specific sizing knowledge (reticle radii, etc.).
 */

import { firstOffsetOf } from './alignmentMatch';
import { PlanetariumSource, PlanetariumTarget } from '../../common/types/planetariumTypes';
import { getAltAz, projectAltAz, pixelsPerDegree } from './projectionMath';
import { shouldOccludeBelowHorizon, targetExtentDegrees } from '../layers/overlayShared';
import { isDisplayableStar, computeLimitingMagnitude } from '../layers/StarOverlay';
import { TARGET_MARKER_MIN_PX } from '../layers/targetMarkers';
import { ALIGNMENT_HIT_RADIUS_PX, STAR_HIT_RADIUS_PX, TARGET_HIT_MARGIN_PX } from '../layers/constants';
import { dropCatalogStarsOnLibraryStars } from './starDedupe';

/**
 * Parameters required to perform a spatial hit-test against the visible source list.
 */
export interface HitTestParams {
  /** Click position in canvas-local pixels. */
  clickX: number;
  clickY: number;
  /** All visible star sources to test against. */
  sources: PlanetariumSource[];
  /** All visible target sources to test against. */
  targets: PlanetariumTarget[];
  /** Overlay visibility toggles (used to filter which sources are active). */
  showStars: boolean;
  showMyStars: boolean;
  /** Whether the ground/horizon overlay is showing; below-horizon sources are hidden beneath it. */
  showEnvironment: boolean;
  /** Viewport dimensions in pixels. */
  canvasWidth: number;
  canvasHeight: number;
  /** Current field of view in degrees. */
  fov: number;
  /** Current viewport centre in Alt/Az degrees. */
  centerAlt: number;
  centerAz: number;
  /** Local Sidereal Time in degrees for coordinate conversion. */
  lst: number;
  /** Observer latitude in degrees. */
  observerLat: number;
  /** Whether the Sync markers are drawn; a marker that is not drawn cannot be clicked. */
  showSyncMarkers?: boolean;
  /** Plate solves grouped by target (from the library) to hit test against. */
  alignmentTargets?: import('../../common/types/planetariumTypes').PlacedAlignment[];
}

/**
 * Finds the nearest visible celestial source or alignment sync point to a pixel click position.
 *
 * A drawn Sync marker takes highest priority when the click is close to it.
 * Stars are matched within a fixed 18px radius. Targets use a radius from
 * their catalog size (else a default size), with a minimum of 16px,
 * plus an 8px hit-box margin. When both a star and a target are within range, the
 * star is preferred. Sources below the horizon are excluded whenever the ground
 * overlay is showing, since they are visually hidden beneath it.
 *
 * @param {HitTestParams} params - Hit-test configuration.
 * @returns {PlanetariumSource | null} The nearest matching source, or null if nothing is in range.
 */
export function findNearestSource(params: HitTestParams): PlanetariumSource | null {
  const {
    clickX, clickY,
    sources, targets,
    showStars, showMyStars, showEnvironment,
    showSyncMarkers = false, alignmentTargets = [],
    canvasWidth, canvasHeight, fov, centerAlt, centerAz, lst, observerLat,
  } = params;

  // 1. Highest priority: the Sync markers, if they are drawn
  if (showSyncMarkers && alignmentTargets.length > 0) {
    const clusters = alignmentTargets;
    let nearestAlignment: PlanetariumSource | null = null;
    let minAlignDist = ALIGNMENT_HIT_RADIUS_PX;

    clusters.forEach((cluster) => {
      const { alt, az } = getAltAz(cluster.mean_ra_deg, cluster.mean_dec_deg, lst, observerLat);
      if (shouldOccludeBelowHorizon(showEnvironment, centerAlt, fov, alt)) return;
      const point = projectAltAz(alt, az, centerAlt, centerAz, fov, canvasWidth, canvasHeight);
      if (!point.visible) return;

      const distance = Math.hypot(point.x - clickX, point.y - clickY);
      if (distance < minAlignDist) {
        minAlignDist = distance;
        const nameStr = cluster.target_name.startsWith('Sync') ? cluster.target_name : `Sync: ${cluster.target_name}`;
        nearestAlignment = {
          id: cluster.id,
          ra: cluster.mean_ra_deg,
          dec: cluster.mean_dec_deg,
          name: nameStr,
          has_spectra: false,
          has_photometry: false,
          type: 'alignment',
          altitude: alt,
          azimuth: az,
          alignmentAttempt: firstOffsetOf(cluster),
          alignmentSession: cluster,
        };
      }
    });

    if (nearestAlignment) {
      return nearestAlignment;
    }
  }

  // Merge and filter to currently visible sources, routing by catalogSource.
  // Stars route through the shared isDisplayableStar rule (same as StarOverlay/
  // StarFieldRenderer); targets have no catalogSource routing and are gated
  // purely by showMyStars (matches TargetOverlay).
  const limitingMagnitude = computeLimitingMagnitude(fov);
  const combined = [...sources, ...(targets as unknown as PlanetariumSource[])];
  // A catalog star under a drawn library star is not drawn, so it cannot be clicked either.
  const activeSources = dropCatalogStarsOnLibraryStars(combined.filter(source => {
    if (source.ra === 0 && source.dec === 0) return false;
    if (source.type === 'star') return isDisplayableStar(source, showStars, showMyStars, limitingMagnitude, fov);
    return showMyStars;
  }));

  let nearestStar: PlanetariumSource | null = null;
  let minStarDist = STAR_HIT_RADIUS_PX;

  let nearestTarget: PlanetariumSource | null = null;
  let minTargetDist = Infinity;

  activeSources.forEach(source => {
    const { alt, az } = getAltAz(source.ra, source.dec, lst, observerLat);
    if (shouldOccludeBelowHorizon(showEnvironment, centerAlt, fov, alt)) return;
    const point = projectAltAz(alt, az, centerAlt, centerAz, fov, canvasWidth, canvasHeight);
    if (!point.visible) return;

    const distance = Math.sqrt(Math.pow(point.x - clickX, 2) + Math.pow(point.y - clickY, 2));

    if (source.type === 'target') {
      // The hit area is the size the marker is drawn at: the catalog size, else a
      // default size, never smaller than the smallest selected marker.
      const extentDeg = targetExtentDegrees(source as unknown as PlanetariumTarget);
      const scale = pixelsPerDegree(canvasWidth, canvasHeight, fov);
      const sizePx = extentDeg * scale;
      const targetRadius = Math.max(TARGET_MARKER_MIN_PX, sizePx) / 2;

      if (distance <= targetRadius + TARGET_HIT_MARGIN_PX && distance < minTargetDist) {
        minTargetDist = distance;
        nearestTarget = source;
      }
    } else {
      if (distance < minStarDist) {
        minStarDist = distance;
        nearestStar = source;
      }
    }
  });

  // Stars take priority over targets when both are in range
  return nearestStar || nearestTarget;
}
