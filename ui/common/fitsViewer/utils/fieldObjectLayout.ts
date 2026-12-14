/**
 * @file fieldObjectLayout.ts
 * @description Pure helpers for the galaxies, nebulae and galaxy groups drawn on the FITS viewer's star
 * overlay: how an object turns with the picture, where its ellipse lands on screen, which objects are in
 * view, which get a name label (the largest first), where the label goes, which object the pointer is
 * in, and what the label says. Stars keep their own helpers in `starOverlayLayout.ts`.
 */
import { baseToTurned, turnedSize } from '../displayTurn';
import type { AstrometryOverlayObject } from '../../services/astronomyService';
import {
  BADGE_HEIGHT_PX, LABEL_GAP_PX, labelBudgetForView, overlayPicturePoint,
} from './starOverlayLayout';
import type { ScreenBox, StarScreenTransform } from './starOverlayLayout';

/**
 * Screen radius, in pixels, at or below which an object is drawn as a small ring and not as its ellipse.
 * The Planetarium uses the same value for its small target rings (`SMALL_MARKER_RADIUS_PX` in
 * `ui/planetariumDisplay/layers/targetMarkers.ts`); `ui/common` may not import from that folder.
 */
export const SMALL_OBJECT_RADIUS_PX = 4;

/** Extra pointer reach, in screen pixels, around a small ring, so it is easy to hover. */
const SMALL_OBJECT_HIT_MARGIN_PX = 2;

/** Gap, in screen pixels, between an object's ellipse and its label. */
const OBJECT_LABEL_OFFSET_PX = 4;

/** The ellipse of an object as it lies on screen. */
export interface ObjectScreenEllipse {
  /** Center x on screen. */
  x: number;
  /** Center y on screen. */
  y: number;
  /** Semi-axis along the major direction, in screen pixels (the ring radius for a small object). */
  radiusX: number;
  /** Semi-axis along the minor direction, in screen pixels (the ring radius for a small object). */
  radiusY: number;
  /** Angle of the major axis on screen, in radians from +x toward +y. */
  rotationRad: number;
  /** True when the object is too small for its ellipse and is drawn as a small ring. */
  ring: boolean;
  /** The smallest screen rectangle that holds the drawn shape. */
  box: ScreenBox;
}

/** A label badge on screen. */
export interface ObjectBadgeRect {
  /** Left edge, in screen pixels. */
  left: number;
  /** Top edge, in screen pixels. */
  top: number;
  /** Width, in screen pixels. */
  width: number;
  /** Height, in screen pixels. */
  height: number;
}

/**
 * Gives the key that tells one object from another.
 *
 * @param object The overlay object.
 * @returns SIMBAD's identifier, or the name when there is none.
 */
export function fieldObjectKey(object: AstrometryOverlayObject): string {
  return object.simbadId || object.name;
}

/**
 * Turns an object with the picture it is drawn on.
 *
 * The center moves as a star does (the picture turns clockwise on screen), and the major axis turns by the
 * same angle. The picture is not mirrored by a turn, so the axis lengths do not change.
 *
 * @param object The object as the backend placed it, in 1-based pixels of the picture it drew.
 * @param width Width of that picture.
 * @param height Height of that picture.
 * @param turn The turn, in degrees.
 * @returns The object placed on the turned picture; the same object for no turn.
 */
export function turnOverlayObject(
  object: AstrometryOverlayObject, width: number, height: number, turn: number
): AstrometryOverlayObject {
  if (turn === 0) return object;
  const place = baseToTurned(overlayPicturePoint(object), width, height, turn);
  const shown = turnedSize(width, height, turn);
  return {
    ...object,
    x: place.x + 1,
    y: place.y + 1,
    angleDeg: (((object.angleDeg + turn) % 360) + 360) % 360,
    referenceWidth: shown.w,
    referenceHeight: shown.h,
  };
}

/**
 * Finds where an object's ellipse lies on screen.
 *
 * Both axes use their own scale. The screen ellipse's axes come from the scaled major and minor axis
 * vectors, and its bounding box is exact for any scale.
 *
 * @param object The object, placed on the picture as it is shown.
 * @param transform The current image-to-screen mapping.
 * @returns The center, radii, rotation and bounding box on screen.
 */
export function objectScreenEllipse(object: AstrometryOverlayObject, transform: StarScreenTransform): ObjectScreenEllipse {
  const point = overlayPicturePoint(object);
  const x = transform.panX + point.x * transform.scaleX;
  const y = transform.panY + point.y * transform.scaleY;
  const angle = (object.angleDeg * Math.PI) / 180;
  const half = { major: object.majorAxisPx / 2, minor: object.minorAxisPx / 2 };
  // The two semi-axis vectors on screen.
  const majorX = half.major * Math.cos(angle) * transform.scaleX;
  const majorY = half.major * Math.sin(angle) * transform.scaleY;
  const minorX = -half.minor * Math.sin(angle) * transform.scaleX;
  const minorY = half.minor * Math.cos(angle) * transform.scaleY;
  const radiusX = Math.hypot(majorX, majorY);
  const radiusY = Math.hypot(minorX, minorY);
  if (radiusX <= SMALL_OBJECT_RADIUS_PX) {
    const reach = SMALL_OBJECT_RADIUS_PX;
    return {
      x, y, radiusX: reach, radiusY: reach, rotationRad: 0, ring: true,
      box: { left: x - reach, right: x + reach, top: y - reach, bottom: y + reach },
    };
  }
  const reachX = Math.hypot(majorX, minorX);
  const reachY = Math.hypot(majorY, minorY);
  return {
    x, y, radiusX, radiusY, rotationRad: Math.atan2(majorY, majorX), ring: false,
    box: { left: x - reachX, right: x + reachX, top: y - reachY, bottom: y + reachY },
  };
}

/**
 * Tells whether an object counts as in view: its bounding box meets the viewport, not only its center.
 *
 * @param box The object's screen bounding box.
 * @param transform The current image-to-screen mapping (for the viewport size).
 * @returns True when any part of the box is in the viewport.
 */
export function objectBoxInView(box: ScreenBox, transform: StarScreenTransform): boolean {
  return box.right >= 0 && box.bottom >= 0 && box.left <= transform.viewWidth && box.top <= transform.viewHeight;
}

/**
 * Estimates the width of an object's label badge (no arrow, so narrower than a star's).
 *
 * @param object The overlay object.
 * @returns Badge width in screen pixels.
 */
export function estimateObjectBadgeWidth(object: AstrometryOverlayObject): number {
  return Math.max(56, object.name.length * 7.6 + 18);
}

/**
 * Places an object's label just above its ellipse and keeps it inside the viewer on both axes.
 *
 * @param box The object's screen bounding box.
 * @param badgeWidth The badge width.
 * @param transform The current image-to-screen mapping (for the viewport size).
 * @returns The badge rectangle.
 */
export function objectBadgeRect(box: ScreenBox, badgeWidth: number, transform: StarScreenTransform): ObjectBadgeRect {
  const centerX = (box.left + box.right) / 2;
  const left = Math.min(Math.max(0, centerX - badgeWidth / 2), Math.max(0, transform.viewWidth - badgeWidth));
  const wanted = box.top - OBJECT_LABEL_OFFSET_PX - BADGE_HEIGHT_PX;
  const top = Math.min(Math.max(0, wanted), Math.max(0, transform.viewHeight - BADGE_HEIGHT_PX));
  return { left, top, width: badgeWidth, height: BADGE_HEIGHT_PX };
}

/** What `chooseLabeledObjects` gives back. */
export interface ObjectLabelChoice {
  /** The keys (`fieldObjectKey`) of the objects that get a label. */
  ids: Set<string>;
  /** The screen areas their badges cover, with the gap, so star labels can avoid them. */
  boxes: ScreenBox[];
}

/**
 * Chooses which objects get a label: the largest on the sky first, up to the view's label cap.
 *
 * Only objects whose bounding box meets the viewport are considered. Only the badge counts in the overlap
 * test (not the ellipse), so a label is skipped only when it would touch an already chosen badge.
 *
 * @param objects All overlay objects, placed on the picture as it is shown.
 * @param transform The current image-to-screen mapping.
 * @param budget The most labels to choose; the view's cap when omitted.
 * @returns The chosen keys and the areas their badges cover.
 */
export function chooseLabeledObjects(
  objects: readonly AstrometryOverlayObject[],
  transform: StarScreenTransform,
  budget: number = labelBudgetForView(transform)
): ObjectLabelChoice {
  const ids = new Set<string>();
  const boxes: ScreenBox[] = [];
  const candidates = objects
    .map((object, index) => ({ object, index, ellipse: objectScreenEllipse(object, transform) }))
    .filter(({ ellipse }) => objectBoxInView(ellipse.box, transform))
    .sort((a, b) => b.object.majorAxisPx - a.object.majorAxisPx || a.index - b.index);
  const gap = LABEL_GAP_PX / 2;
  for (const { object, ellipse } of candidates) {
    if (ids.size >= budget) break;
    const badge = objectBadgeRect(ellipse.box, estimateObjectBadgeWidth(object), transform);
    const box = {
      left: badge.left - gap, right: badge.left + badge.width + gap,
      top: badge.top - gap, bottom: badge.top + badge.height + gap,
    };
    const overlaps = boxes.some(
      (other) => box.left < other.right && box.right > other.left && box.top < other.bottom && box.bottom > other.top
    );
    if (overlaps) continue;
    boxes.push(box);
    ids.add(fieldObjectKey(object));
  }
  return { ids, boxes };
}

/**
 * Finds the object whose outline holds the pointer.
 *
 * @param objects All overlay objects, placed on the picture as it is shown.
 * @param transform The current image-to-screen mapping.
 * @param pointerX Pointer x in viewport pixels.
 * @param pointerY Pointer y in viewport pixels.
 * @returns The smallest object the pointer is inside, or null.
 */
export function findObjectUnderPointer(
  objects: readonly AstrometryOverlayObject[],
  transform: StarScreenTransform,
  pointerX: number,
  pointerY: number
): AstrometryOverlayObject | null {
  let best: AstrometryOverlayObject | null = null;
  let bestArea = Number.POSITIVE_INFINITY;
  for (const object of objects) {
    const ellipse = objectScreenEllipse(object, transform);
    const dx = pointerX - ellipse.x;
    const dy = pointerY - ellipse.y;
    const along = dx * Math.cos(ellipse.rotationRad) + dy * Math.sin(ellipse.rotationRad);
    const across = -dx * Math.sin(ellipse.rotationRad) + dy * Math.cos(ellipse.rotationRad);
    const margin = ellipse.ring ? SMALL_OBJECT_HIT_MARGIN_PX : 0;
    const inside = (along / (ellipse.radiusX + margin)) ** 2 + (across / (ellipse.radiusY + margin)) ** 2 <= 1;
    const area = ellipse.radiusX * ellipse.radiusY;
    if (inside && area < bestArea) {
      best = object;
      bestArea = area;
    }
  }
  return best;
}

/**
 * Names an object's kind in plain words.
 *
 * @param kind The backend's kind: `galaxy`, `nebula` or `group`.
 * @returns "Galaxy", "Nebula" or "Galaxy group"; the kind itself, capitalized, for any other.
 */
export function describeObjectKind(kind: string): string {
  if (kind === 'galaxy') return 'Galaxy';
  if (kind === 'nebula') return 'Nebula';
  if (kind === 'group') return 'Galaxy group';
  return kind ? kind.charAt(0).toUpperCase() + kind.slice(1) : 'Object';
}

/**
 * Writes the text a screen reader and the tooltip give for an object's label.
 *
 * @param object The overlay object.
 * @returns For example "NGC 7331, Galaxy, 10.5′ × 4.2′"; a group adds ", members: NGC 7317, NGC 7318A".
 */
export function describeFieldObject(object: AstrometryOverlayObject): string {
  const size = `${object.majorAxisArcmin.toFixed(1)}′ × ${object.minorAxisArcmin.toFixed(1)}′`;
  const parts = [object.name, describeObjectKind(object.kind), size];
  if (object.kind === 'group' && object.members.length > 0) parts.push(`members: ${object.members.join(', ')}`);
  return parts.join(', ');
}
