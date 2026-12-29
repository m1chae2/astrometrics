/**
 * @file fieldObjectLayout.ts
 * @description Pure helpers for the galaxies, nebulae and galaxy groups drawn on the FITS viewer's star
 * overlay: how an object turns with the picture, where its ellipse lands on screen, which objects are in
 * view, which get a name label (the largest first), where the label goes (above, below, right or left of
 * the outline, clear of other labels and other outlines), the short line from a label to its outline,
 * which object the pointer is in, and what the label says. Stars keep their own helpers in `starOverlayLayout.ts`.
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

/** Shortest line, in screen pixels, drawn from a label to its outline; a shorter one is left out. */
const LEADER_MIN_LENGTH_PX = 3;

/** The sides of an object's outline a label may go, in the order they are tried. */
export const OBJECT_LABEL_SIDES = ['above', 'below', 'right', 'left'] as const;

/** One side of an object's outline where its label may go. */
export type ObjectLabelSide = typeof OBJECT_LABEL_SIDES[number];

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
  return object.simbad_id || object.name;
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
    angle_deg: (((object.angle_deg + turn) % 360) + 360) % 360,
    reference_width: shown.w,
    reference_height: shown.h,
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
  const angle = (object.angle_deg * Math.PI) / 180;
  const half = { major: object.major_axis_px / 2, minor: object.minor_axis_px / 2 };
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
  return estimateObjectBadgeWidthForName(object.name);
}

/**
 * Estimates the width of an object label badge from the name alone, for callers (the Planetarium)
 * that have no overlay object.
 *
 * @param name The object's name.
 * @returns Badge width in screen pixels.
 */
export function estimateObjectBadgeWidthForName(name: string): number {
  return Math.max(56, name.length * 7.6 + 18);
}

/**
 * Places an object's label on one side of its ellipse and keeps it inside the viewer on both axes.
 *
 * @param box The object's screen bounding box.
 * @param badgeWidth The badge width.
 * @param transform The current image-to-screen mapping (for the viewport size).
 * @param side The side of the outline: centered above or below it, or level with its center to the right
 *   or left. Above when omitted.
 * @returns The badge rectangle.
 */
export function objectBadgeRect(
  box: ScreenBox, badgeWidth: number, transform: StarScreenTransform, side: ObjectLabelSide = 'above'
): ObjectBadgeRect {
  const centerX = (box.left + box.right) / 2;
  const centerY = (box.top + box.bottom) / 2;
  let wantedLeft = centerX - badgeWidth / 2;
  let wantedTop = box.top - OBJECT_LABEL_OFFSET_PX - BADGE_HEIGHT_PX;
  if (side === 'below') wantedTop = box.bottom + OBJECT_LABEL_OFFSET_PX;
  if (side === 'right' || side === 'left') {
    wantedTop = centerY - BADGE_HEIGHT_PX / 2;
    wantedLeft = side === 'right' ? box.right + OBJECT_LABEL_OFFSET_PX : box.left - OBJECT_LABEL_OFFSET_PX - badgeWidth;
  }
  const left = Math.min(Math.max(0, wantedLeft), Math.max(0, transform.viewWidth - badgeWidth));
  const top = Math.min(Math.max(0, wantedTop), Math.max(0, transform.viewHeight - BADGE_HEIGHT_PX));
  return { left, top, width: badgeWidth, height: BADGE_HEIGHT_PX };
}

/** A short line on screen from a label to its object's outline. */
export interface ObjectLeaderLine {
  /** Start x, on the outline. */
  x1: number;
  /** Start y, on the outline. */
  y1: number;
  /** End x, on the badge edge. */
  x2: number;
  /** End y, on the badge edge. */
  y2: number;
}

/** Where one object's label is drawn. */
export interface ObjectLabelPlacement {
  /** The badge rectangle. */
  badge: ObjectBadgeRect;
  /** The line from the outline to the badge, or null when the badge touches the outline. */
  leader: ObjectLeaderLine | null;
}

/** What `chooseLabeledObjects` gives back. */
export interface ObjectLabelChoice {
  /** The keys (`fieldObjectKey`) of the objects that get a label. */
  ids: Set<string>;
  /** The screen areas their badges cover, with the gap, so star labels can avoid them. */
  boxes: ScreenBox[];
  /** Where each labeled object's badge and line go, by key. */
  placements: Map<string, ObjectLabelPlacement>;
}

/**
 * Finds the line from an object's outline to its label.
 *
 * The line starts where the outline meets the line from the ellipse's center to the nearest point of the
 * badge, and ends at that badge point. It is left out when the badge point lies inside the outline or the
 * line would be shorter than `LEADER_MIN_LENGTH_PX`.
 *
 * @param ellipse The object's ellipse on screen.
 * @param badge The badge rectangle.
 * @returns The line, or null.
 */
export function objectLeaderLine(ellipse: ObjectScreenEllipse, badge: ObjectBadgeRect): ObjectLeaderLine | null {
  const x2 = Math.min(Math.max(ellipse.x, badge.left), badge.left + badge.width);
  const y2 = Math.min(Math.max(ellipse.y, badge.top), badge.top + badge.height);
  const dx = x2 - ellipse.x;
  const dy = y2 - ellipse.y;
  // The same direction in the ellipse's own axes; the outline is where (u / rx)^2 + (v / ry)^2 = 1.
  const along = dx * Math.cos(ellipse.rotationRad) + dy * Math.sin(ellipse.rotationRad);
  const across = -dx * Math.sin(ellipse.rotationRad) + dy * Math.cos(ellipse.rotationRad);
  const reach = Math.hypot(along / ellipse.radiusX, across / ellipse.radiusY);
  if (reach <= 1) return null;
  const x1 = ellipse.x + dx / reach;
  const y1 = ellipse.y + dy / reach;
  if (Math.hypot(x2 - x1, y2 - y1) < LEADER_MIN_LENGTH_PX) return null;
  return { x1, y1, x2, y2 };
}

/**
 * Measures how much two screen boxes overlap.
 *
 * @param a One box.
 * @param b The other box.
 * @returns The shared area in square pixels; 0 when they do not meet.
 */
function overlapArea(a: ScreenBox, b: ScreenBox): number {
  const width = Math.min(a.right, b.right) - Math.max(a.left, b.left);
  const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
  return width > 0 && height > 0 ? width * height : 0;
}

/**
 * Tells whether a screen box holds a point.
 *
 * @param box The box.
 * @param x Point x.
 * @param y Point y.
 * @returns True when the point is inside or on the edge.
 */
function boxHoldsPoint(box: ScreenBox, x: number, y: number): boolean {
  return x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
}

/**
 * Chooses which objects get a label, the largest on the sky first, up to the view's label cap, and where
 * each label goes.
 *
 * Only objects whose bounding box meets the viewport are considered. Each label tries the sides in
 * `OBJECT_LABEL_SIDES` order. A side whose badge would touch an already chosen badge is not used. Of the
 * rest, the first side whose badge stays off every other object's outline box wins, so in a tight group a
 * label does not sit inside a neighbor's outline; when every side meets one, the side that covers the
 * least of them wins. An object whose box holds this object's center (its galaxy group, or the galaxy it
 * lies in) does not count, since its members' labels must lie inside it. An object is skipped only when
 * all four sides touch a chosen badge.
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
  const placements = new Map<string, ObjectLabelPlacement>();
  const candidates = objects
    .map((object, index) => ({ object, index, ellipse: objectScreenEllipse(object, transform) }))
    .filter(({ ellipse }) => objectBoxInView(ellipse.box, transform))
    .sort((a, b) => b.object.major_axis_px - a.object.major_axis_px || a.index - b.index);
  const gap = LABEL_GAP_PX / 2;
  for (const { object, index, ellipse } of candidates) {
    if (ids.size >= budget) break;
    // The other objects' outlines a label should stay off: not this one, and not one that holds it.
    const neighbors = candidates
      .filter((other) => other.index !== index && !boxHoldsPoint(other.ellipse.box, ellipse.x, ellipse.y))
      .map((other) => other.ellipse.box);
    let best: { badge: ObjectBadgeRect; box: ScreenBox; covered: number } | null = null;
    for (const side of OBJECT_LABEL_SIDES) {
      const badge = objectBadgeRect(ellipse.box, estimateObjectBadgeWidth(object), transform, side);
      const box = {
        left: badge.left - gap, right: badge.left + badge.width + gap,
        top: badge.top - gap, bottom: badge.top + badge.height + gap,
      };
      if (boxes.some((other) => overlapArea(box, other) > 0)) continue;
      const covered = neighbors.reduce((sum, other) => sum + overlapArea(box, other), 0);
      if (!best || covered < best.covered) best = { badge, box, covered };
      if (covered === 0) break;
    }
    if (!best) continue;
    boxes.push(best.box);
    ids.add(fieldObjectKey(object));
    placements.set(fieldObjectKey(object), { badge: best.badge, leader: objectLeaderLine(ellipse, best.badge) });
  }
  return { ids, boxes, placements };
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
 * Writes the text a screen reader gives for an object's label.
 *
 * @param object The overlay object.
 * @returns For example "NGC 7331, Galaxy, 10.5′ × 4.2′"; a group adds ", members: NGC 7317, NGC 7318A".
 */
export function describeFieldObject(object: AstrometryOverlayObject): string {
  const size = `${object.major_axis_arcmin.toFixed(1)}′ × ${object.minor_axis_arcmin.toFixed(1)}′`;
  const parts = [object.name, describeObjectKind(object.kind), size];
  if (object.kind === 'group' && object.members.length > 0) parts.push(`members: ${object.members.join(', ')}`);
  return parts.join(', ');
}
