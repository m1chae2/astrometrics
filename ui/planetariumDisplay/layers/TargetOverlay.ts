/**
 * @module TargetOverlay
 * @fileoverview Draws the library target markers on the Planetarium sky.
 *
 * Which marker each target gets (none, a small ring, corner brackets or an ellipse) is decided
 * in `targetMarkers.ts`. A target whose stack picture is drawn gets the same marker and label,
 * drawn above the picture (this layer is after the Images layer in the map's draw order), and
 * the selected one also gets a thin outline of the picture's edge. The colors are the `--sky-target-marker`
 * (faint) and `--sky-target-marker-selected` (bright) theme tokens. A target also gets a name
 * label that looks like the FITS viewer's Astrometry label for a galaxy or nebula (see
 * `targetLabels.ts`): its id, as in the list and on its card. The selected target's label comes first and has the color of its marker.
 *
 * When the Galaxies chip is on, the galaxies astrometry saw on the library's stacks are drawn the
 * same way (ellipse and label, in the FITS viewer's green) once the view is
 * `DETECTED_GALAXY_MAX_FOV_DEG` wide or less. A small galaxy is drawn at the smallest marker size,
 * keeping its shape. Its label shows from `DETECTED_GALAXY_LABEL_MAX_FOV_DEG`, or at any zoom when
 * its true outline is large enough (see `detectedGalaxies.ts`).
 */

import type { PlanetariumTarget, StackSkyPicture } from '../../common/types/planetariumTypes';
import { PlanetariumOverlay, ProjectionContext } from './overlayTypes';
import { pixelsPerDegree } from '../utils/projectionMath';
import { readThemeToken, readThemeTokenNumber } from '../../common/utils/themeToken';
import { SMALL_MARKER_RADIUS_PX, chooseFootprintOutline, chooseTargetMarker } from './targetMarkers';
import type { ScreenPoint, TargetMarker, TargetMarkerInput } from './targetMarkers';
import { chooseTargetLabels } from './targetLabels';
import { LABEL_TEXT_INSET_PX } from './targetLabels';
import type { LabelCandidate, PlacedTargetLabel } from './targetLabels';
import type { ObjectLabelSide } from '../../common/fitsViewer/utils/fieldObjectLayout';
import { isGridInView, projectGrid } from './StackPictureOverlay';
import {
  DETECTED_GALAXY_ID_PREFIX, DETECTED_GALAXY_LABEL_MAX_FOV_DEG, DETECTED_GALAXY_LABEL_MIN_SEMI_MAJOR_PX,
  DETECTED_GALAXY_MAX_FOV_DEG,
} from './detectedGalaxies';

/** Line width of a marker on a target that is not selected, in pixels. */
const MARKER_LINE_PX = 1;

/** The marker color used when a theme token has no value, as in tests, which load no stylesheet. */
export const MISSING_MARKER_COLOR = '#ffffff';

/** Line width of the selected target's marker, in pixels. */
const SELECTED_MARKER_LINE_PX = 2;

/** Line width of the selected target's picture outline, in pixels (thin, so the picture shows). */
const FOOTPRINT_LINE_PX = 1;

/**
 * Lists the Images layer's pictures by target id, or none when the layer is off.
 *
 * @param {ProjectionContext} projectionContext The projection and the Images layer.
 * @returns {Map<string, StackSkyPicture>} The pictures, by target id.
 */
export function picturesByTarget(projectionContext: ProjectionContext): Map<string, StackSkyPicture> {
  const byTarget = new Map<string, StackSkyPicture>();
  const layer = projectionContext.stackPictures;
  if (!layer || !layer.show) return byTarget;
  for (const picture of layer.pictures) byTarget.set(picture.target_id, picture);
  return byTarget;
}

/**
 * Finds the target's picture when the Images layer draws it right now. A picture counts only
 * once it has loaded; until then (or when it fails) its target keeps its marker.
 *
 * Only a picture in view is asked about, since asking starts its load: one whose target is
 * on screen, or the selected target's when any of its edge is on screen.
 *
 * @param {PlanetariumTarget} target The target.
 * @param {boolean} isSelected Whether it is the selected target.
 * @param {ProjectionContext} projectionContext The projection and the Images layer.
 * @param {Map<string, StackSkyPicture>} pictures The layer's pictures (see picturesByTarget).
 * @returns {StackSkyPicture | null} The drawn picture, or null.
 */
export function shownPictureFor(
  target: PlanetariumTarget,
  isSelected: boolean,
  projectionContext: ProjectionContext,
  pictures: Map<string, StackSkyPicture>,
): StackSkyPicture | null {
  const picture = pictures.get(target.id);
  const layer = projectionContext.stackPictures;
  if (!picture || !layer) return null;
  const { width, height, projectCoords } = projectionContext;
  const inView = projectCoords(target.ra, target.dec).visible
    || (isSelected && isGridInView(projectGrid(picture, projectCoords, width, height), width, height));
  if (!inView) return null;
  return layer.getDrawable(picture, false) ? picture : null;
}

/**
 * Strokes the edge outline of a selected target's picture, lifting the pen where a point is
 * toward the back of the sky.
 *
 * @param {CanvasRenderingContext2D} context The canvas.
 * @param {ScreenPoint[]} outline The outline points.
 * @returns {void}
 */
function strokeOutline(context: CanvasRenderingContext2D, outline: ScreenPoint[]): void {
  context.beginPath();
  let drawing = false;
  for (const point of outline) {
    if (!point) {
      drawing = false;
      continue;
    }
    if (drawing) context.lineTo(point.x, point.y);
    else context.moveTo(point.x, point.y);
    drawing = true;
  }
  context.stroke();
}

/**
 * Strokes one marker.
 *
 * @param {CanvasRenderingContext2D} context The canvas.
 * @param {TargetMarker} marker The marker.
 * @returns {void}
 */
function strokeMarker(context: CanvasRenderingContext2D, marker: TargetMarker): void {
  context.beginPath();
  switch (marker.kind) {
    case 'none':
      return;
    case 'ring':
      context.arc(marker.x, marker.y, marker.radiusPx, 0, 2 * Math.PI);
      break;
    case 'ellipse':
      context.ellipse(marker.x, marker.y, marker.semiMajorPx, marker.semiMinorPx, marker.rotationRad, 0, 2 * Math.PI);
      break;
    case 'brackets': {
      const { x, y, halfSizePx: half, armPx: arm } = marker;
      for (const [signX, signY] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        const cornerX = x + signX * half;
        const cornerY = y + signY * half;
        context.moveTo(cornerX - signX * arm, cornerY);
        context.lineTo(cornerX, cornerY);
        context.lineTo(cornerX, cornerY - signY * arm);
      }
      break;
    }
  }
  context.stroke();
}

/** Corner radius of a label badge, in pixels (the viewer's badge uses 5). */
const LABEL_RADIUS_PX = 5;

/** Share of the badge fill that shows through, as in the viewer's badge (`--term-bg-dark` at 88 percent). */
const LABEL_FILL_OPACITY = 0.88;

/** The colors and font the labels take from the theme, read once per draw. */
export interface LabelStyle {
  fill: string;
  edge: string;
  selectedEdge: string;
  text: string;
  font: string;
}

/**
 * Reads the labels' colors and font from the theme.
 *
 * @param {string} [selectedEdge] The edge of the selected object's label; the usual edge when absent.
 * @returns {LabelStyle} The colors and font.
 */
export function readLabelStyle(selectedEdge?: string): LabelStyle {
  const family = readThemeToken('--font-family-base', 'sans-serif');
  const size = readThemeTokenNumber('--small-font-size', 11);
  const edge = readThemeToken('--field-object-marker', '#8ae234');
  return {
    fill: readThemeToken('--term-bg-dark', '#181818'),
    edge,
    selectedEdge: selectedEdge ?? edge,
    text: readThemeToken('--text-primary', MISSING_MARKER_COLOR),
    font: `600 ${size}px ${family}`,
  };
}

/**
 * Draws the name labels: a dark rounded badge with a green edge and a short green line to the
 * marker, as the FITS viewer draws a galaxy or nebula label. The selected target's edge and line
 * have the color of its marker.
 *
 * @param {CanvasRenderingContext2D} context The canvas.
 * @param {PlacedTargetLabel[]} labels The labels to draw.
 * @param {LabelStyle} style The colors and font.
 * @returns {void}
 */
export function drawTargetLabels(context: CanvasRenderingContext2D, labels: PlacedTargetLabel[], style: LabelStyle): void {
  context.lineWidth = 1;
  context.font = style.font;
  context.textBaseline = 'middle';
  for (const { badge, leader, name, isSelected } of labels) {
    const edge = isSelected ? style.selectedEdge : style.edge;
    if (leader) {
      context.strokeStyle = edge;
      context.beginPath();
      context.moveTo(leader.x1, leader.y1);
      context.lineTo(leader.x2, leader.y2);
      context.stroke();
    }
    context.save();
    context.shadowColor = 'rgba(0, 0, 0, 0.5)';
    context.shadowBlur = 5;
    context.shadowOffsetY = 2;
    context.globalAlpha = LABEL_FILL_OPACITY;
    context.fillStyle = style.fill;
    context.beginPath();
    if (typeof context.roundRect === 'function') {
      context.roundRect(badge.left, badge.top, badge.width, badge.height, LABEL_RADIUS_PX);
    } else {
      context.rect(badge.left, badge.top, badge.width, badge.height);
    }
    context.fill();
    context.restore();
    context.strokeStyle = edge;
    context.stroke();
    context.fillStyle = style.text;
    context.fillText(name, badge.left + LABEL_TEXT_INSET_PX, badge.top + badge.height / 2);
  }
}

/**
 * The library targets layer.
 */
export class TargetOverlay implements PlanetariumOverlay {
  id = 'targets';
  name = 'Library Targets';

  /** The side of each label drawn last frame, by target id, so labels stay put while the map pans. */
  private previousSides = new Map<string, ObjectLabelSide>();

  /** The labels drawn last frame, kept so a click can be matched to a label. */
  private placedLabels: PlacedTargetLabel[] = [];

  /**
   * Finds the target whose label badge is under a point of the map.
   *
   * @param {number} x - The point's x in map pixels.
   * @param {number} y - The point's y in map pixels.
   * @returns {string | null} The target's id, or null when no label is there. A detected
   *   galaxy's label is not a target, so it is never found.
   */
  findLabelAt(x: number, y: number): string | null {
    const hit = this.placedLabels.find(({ id, badge }) => (
      !id.startsWith(DETECTED_GALAXY_ID_PREFIX)
      && x >= badge.left && x <= badge.left + badge.width && y >= badge.top && y <= badge.top + badge.height
    ));
    return hit ? hit.id : null;
  }

  /** The zoom and map size the remembered sides were chosen at; a change starts the choice over. */
  private previousViewKey = '';

  /**
   * Draws a marker for every library target in view, if the catalog layer is on.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - Projection context.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    this.placedLabels = [];
    if (!projectionContext.showMyStars) {
      this.previousSides.clear();
      return;
    }
    const targets = projectionContext.targets.filter(target => !(target.ra === 0 && target.dec === 0));
    const detectedGalaxies = projectionContext.fov <= DETECTED_GALAXY_MAX_FOV_DEG
      ? (projectionContext.detectedGalaxies ?? [])
      : [];
    if (targets.length === 0 && detectedGalaxies.length === 0) return;

    const pictures = picturesByTarget(projectionContext);
    const scale = pixelsPerDegree(projectionContext.width, projectionContext.height, projectionContext.fov);
    const faintColor = readThemeToken('--sky-target-marker', MISSING_MARKER_COLOR);
    const selectedColor = readThemeToken('--sky-target-marker-selected', MISSING_MARKER_COLOR);

    const candidates: LabelCandidate[] = [];
    context.save();
    context.setLineDash([]);
    for (const target of targets) {
      const isSelected = !!projectionContext.selectedTargetId && target.id === projectionContext.selectedTargetId;
      const markerInput: TargetMarkerInput = {
        target,
        isSelected,
        shownPicture: shownPictureFor(target, isSelected, projectionContext, pictures),
        projectCoords: projectionContext.projectCoords,
        pixelsPerDeg: scale,
        width: projectionContext.width,
        height: projectionContext.height,
      };
      const marker = chooseTargetMarker(markerInput);
      const outline = chooseFootprintOutline(markerInput);
      if (outline) {
        context.strokeStyle = selectedColor;
        context.lineWidth = FOOTPRINT_LINE_PX;
        strokeOutline(context, outline);
      }
      if (marker.kind === 'none') continue;
      context.strokeStyle = isSelected ? selectedColor : faintColor;
      context.lineWidth = isSelected ? SELECTED_MARKER_LINE_PX : MARKER_LINE_PX;
      strokeMarker(context, marker);
      // The framing panels have names of their own where the selected target's would be.
      const isFramed = isSelected && (projectionContext.framingPanels?.length ?? 0) > 0;
      if (!isFramed) candidates.push({ id: target.id, name: target.id, marker, isSelected });
    }
    // Each detected galaxy's outline, in the same green as its label (the FITS viewer's galaxy style).
    const galaxyColor = readThemeToken('--field-object-marker', MISSING_MARKER_COLOR);
    for (const galaxy of detectedGalaxies) {
      const marker = chooseTargetMarker({
        target: galaxy,
        isSelected: false,
        shownPicture: null,
        projectCoords: projectionContext.projectCoords,
        pixelsPerDeg: scale,
        width: projectionContext.width,
        height: projectionContext.height,
      });
      if (marker.kind !== 'ellipse') continue;
      context.strokeStyle = galaxyColor;
      context.lineWidth = MARKER_LINE_PX;
      strokeMarker(context, marker);
      // A marker grown to the smallest size is named only in the closer view, so names do not pile up.
      const isGrown = marker.semiMajorPx <= SMALL_MARKER_RADIUS_PX;
      const isNamed = projectionContext.fov <= DETECTED_GALAXY_LABEL_MAX_FOV_DEG
        || (!isGrown && marker.semiMajorPx >= DETECTED_GALAXY_LABEL_MIN_SEMI_MAJOR_PX);
      if (isNamed) candidates.push({ id: galaxy.id, name: galaxy.common_name || galaxy.id, marker });
    }
    const viewKey = `${scale}|${projectionContext.width}|${projectionContext.height}`;
    if (viewKey !== this.previousViewKey) this.previousSides.clear();
    this.previousViewKey = viewKey;
    // The badge is as wide as the name drawn in the label's own font, so set that font before measuring.
    const style = readLabelStyle(selectedColor);
    context.font = style.font;
    const labels = chooseTargetLabels(
      candidates, projectionContext.width, projectionContext.height, this.previousSides,
      (name) => context.measureText(name).width,
    );
    this.previousSides = new Map(labels.map((label) => [label.id, label.side]));
    this.placedLabels = labels;
    if (labels.length > 0) {
      drawTargetLabels(context, labels, style);
    }
    context.restore();
  }
}
