/**
 * @module targetLabels
 * @fileoverview Works out the name labels of the library targets on the Planetarium sky.
 *
 * A label looks like the one the FITS viewer's Astrometry overlay gives a galaxy or nebula: a
 * rounded dark badge with a green edge and the name, beside the object's marker, with a short
 * line to the marker when the badge does not touch it. The placement rules are the viewer's own
 * (`ui/common/fitsViewer/utils/fieldObjectLayout.ts`): the largest objects first, up to a cap that
 * grows with the map's area, and each badge on the first side (above, below, right, left) that
 * does not touch a badge already placed. An object with no free side gets no label. Only the
 * placement is here; `TargetOverlay` draws the result.
 */

import {
  estimateObjectBadgeWidthForName, objectBadgeRect, objectLeaderLine, OBJECT_LABEL_SIDES,
} from '../../common/fitsViewer/utils/fieldObjectLayout';
import type { ObjectBadgeRect, ObjectLabelPlacement, ObjectLabelSide, ObjectScreenEllipse } from '../../common/fitsViewer/utils/fieldObjectLayout';
import { LABEL_GAP_PX, labelBudgetForView } from '../../common/fitsViewer/utils/starOverlayLayout';
import type { ScreenBox, StarScreenTransform } from '../../common/fitsViewer/utils/starOverlayLayout';
import type { TargetMarker } from './targetMarkers';

/** The space between a label's edge and its text, on each side, in pixels. */
export const LABEL_TEXT_INSET_PX = 8;

/**
 * Gives the badge width for a name: the measured text width plus the same inset on both sides.
 *
 * @param {number} textWidthPx The width of the name drawn in the label's font, in pixels.
 * @returns {number} The badge width in pixels.
 */
export function badgeWidthForText(textWidthPx: number): number {
  return textWidthPx + 2 * LABEL_TEXT_INSET_PX;
}

/** One target that may get a label. */
export interface LabelCandidate {
  /** The target's id. */
  id: string;
  /** The name the badge shows. */
  name: string;
  /** The target's marker. */
  marker: TargetMarker;
  /** True for the selected target: it is named before all others. */
  isSelected?: boolean;
}

/** A label that was placed. */
export interface PlacedTargetLabel extends ObjectLabelPlacement {
  /** The target's id. */
  id: string;
  /** The name the badge shows. */
  name: string;
  /** True for the selected target. */
  isSelected: boolean;
  /** The side of the marker the badge is on; pass it back as `previousSides` on the next frame. */
  side: ObjectLabelSide;
}

/**
 * Gives a marker's ellipse on screen, in the form the shared label helpers use.
 *
 * @param {TargetMarker} marker The marker.
 * @returns {ObjectScreenEllipse | null} The ellipse, or null for a marker that gets no label.
 */
function markerEllipse(marker: TargetMarker): ObjectScreenEllipse | null {
  if (marker.kind === 'ring') {
    const { x, y, radiusPx } = marker;
    return {
      x, y, radiusX: radiusPx, radiusY: radiusPx, rotationRad: 0, ring: true,
      box: { left: x - radiusPx, right: x + radiusPx, top: y - radiusPx, bottom: y + radiusPx },
    };
  }
  if (marker.kind === 'ellipse') {
    const { x, y, semiMajorPx, semiMinorPx, rotationRad } = marker;
    const reachX = Math.hypot(semiMajorPx * Math.cos(rotationRad), semiMinorPx * Math.sin(rotationRad));
    const reachY = Math.hypot(semiMajorPx * Math.sin(rotationRad), semiMinorPx * Math.cos(rotationRad));
    return {
      x, y, radiusX: semiMajorPx, radiusY: semiMinorPx, rotationRad, ring: false,
      box: { left: x - reachX, right: x + reachX, top: y - reachY, bottom: y + reachY },
    };
  }
  if (marker.kind === 'brackets') {
    const { x, y, halfSizePx } = marker;
    return {
      x, y, radiusX: halfSizePx, radiusY: halfSizePx, rotationRad: 0, ring: true,
      box: { left: x - halfSizePx, right: x + halfSizePx, top: y - halfSizePx, bottom: y + halfSizePx },
    };
  }
  return null;
}

/**
 * Tells whether two screen boxes share any area.
 *
 * @param {ScreenBox} a One box.
 * @param {ScreenBox} b The other box.
 * @returns {boolean} True when they overlap.
 */
function boxesOverlap(a: ScreenBox, b: ScreenBox): boolean {
  return Math.min(a.right, b.right) > Math.max(a.left, b.left) && Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top);
}

/**
 * Snaps a badge to whole pixels, so its text does not shimmer as the map pans.
 *
 * @param {ObjectBadgeRect} badge The badge.
 * @returns {ObjectBadgeRect} The badge with whole-pixel edges.
 */
function snapBadge(badge: ObjectBadgeRect): ObjectBadgeRect {
  return { left: Math.round(badge.left), top: Math.round(badge.top), width: Math.round(badge.width), height: Math.round(badge.height) };
}

/**
 * Chooses which targets get a label and where it goes.
 *
 * Panning must not make labels flicker, so the choice keeps the last frame's result while it still
 * holds: a target that had a label is placed first (so a newcomer cannot take its place under the
 * cap), and it tries its old side first. It changes side only when that side is blocked, and loses
 * its label only when every side is blocked. The selected target comes before all of them. Ties in size are broken by id, and badges sit on whole pixels.
 * The caller starts over (passes no `previousSides`) when the zoom changes.
 *
 * @param {LabelCandidate[]} candidates The targets in view with their markers.
 * @param {number} width The map's width in pixels.
 * @param {number} height The map's height in pixels.
 * @param {ReadonlyMap<string, ObjectLabelSide>} [previousSides] The side of each label placed last frame, by id.
 * @param {(name: string) => number} [measureText] Gives a name's width in the label's font, in pixels. The badge is
 *   that width plus the inset on both sides. Without it the width is estimated from the number of letters.
 * @returns {PlacedTargetLabel[]} The labels: those kept from last frame first, then new ones, the largest first in each group.
 */
export function chooseTargetLabels(
  candidates: LabelCandidate[],
  width: number,
  height: number,
  previousSides: ReadonlyMap<string, ObjectLabelSide> = new Map(),
  measureText?: (name: string) => number,
): PlacedTargetLabel[] {
  const transform: StarScreenTransform = { scaleX: 1, scaleY: 1, panX: 0, panY: 0, viewWidth: width, viewHeight: height };
  const budget = labelBudgetForView(transform);
  const ranked = candidates
    .map((candidate) => ({ candidate, ellipse: markerEllipse(candidate.marker) }))
    .filter((entry): entry is { candidate: LabelCandidate; ellipse: ObjectScreenEllipse } => entry.ellipse !== null)
    .filter(({ ellipse }) => ellipse.box.right >= 0 && ellipse.box.bottom >= 0 && ellipse.box.left <= width && ellipse.box.top <= height)
    .sort((a, b) => b.ellipse.radiusX - a.ellipse.radiusX
      || (a.candidate.id < b.candidate.id ? -1 : a.candidate.id > b.candidate.id ? 1 : 0));
  const selected = ranked.filter(({ candidate }) => candidate.isSelected);
  const others = ranked.filter(({ candidate }) => !candidate.isSelected);
  const kept = others.filter(({ candidate }) => previousSides.has(candidate.id));
  const fresh = others.filter(({ candidate }) => !previousSides.has(candidate.id));

  const placed: PlacedTargetLabel[] = [];
  const taken: ScreenBox[] = [];
  const gap = LABEL_GAP_PX / 2;
  const badgeWidth = (name: string): number => (
    measureText ? badgeWidthForText(measureText(name)) : estimateObjectBadgeWidthForName(name)
  );
  for (const { candidate, ellipse } of [...selected, ...kept, ...fresh]) {
    if (placed.length >= budget) break;
    const wanted = previousSides.get(candidate.id);
    const sides = wanted ? [wanted, ...OBJECT_LABEL_SIDES.filter((side) => side !== wanted)] : OBJECT_LABEL_SIDES;
    for (const side of sides) {
      const badge = snapBadge(objectBadgeRect(ellipse.box, badgeWidth(candidate.name), transform, side));
      const box = {
        left: badge.left - gap, right: badge.left + badge.width + gap,
        top: badge.top - gap, bottom: badge.top + badge.height + gap,
      };
      if (taken.some((other) => boxesOverlap(box, other))) continue;
      taken.push(box);
      placed.push({
        id: candidate.id, name: candidate.name, isSelected: candidate.isSelected === true,
        side, badge, leader: objectLeaderLine(ellipse, badge),
      });
      break;
    }
  }
  return placed;
}
