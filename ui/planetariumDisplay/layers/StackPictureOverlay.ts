/**
 * @module StackPictureOverlay
 * @fileoverview Draws each target's stack picture on the Planetarium sky (the Images layer).
 *
 * The backend gives, for each picture, where a regular grid of picture points lies on the
 * sky (worked out from the stack's plate solution, distortion included). Each grid cell is
 * split into two triangles. Every triangle's three corners go through the sky map's own
 * projection, and the picture is drawn into the triangle with the one flat (affine) mapping
 * that sends the picture triangle onto the screen triangle. So the picture follows zoom, pan
 * and sky rotation, and stays right near the pole, with no projection math of its own.
 *
 * To keep a drag smooth, a picture outside the view is skipped before any of its points is
 * projected, and only the points the mesh needs are projected: fewer while the view moves, and
 * fewer for a picture that is small on screen.
 *
 * It is drawn on the 2D canvas after the background and before the grid, constellation lines,
 * markers and labels, and the star field (which is on its own canvas above), so all of those
 * stay on top of it.
 */

import type { StackSkyPicture } from '../../common/types/planetariumTypes';
import type { PlanetariumOverlay, ProjectionContext } from './overlayTypes';
import type { PictureDrawable } from '../hooks/useStackPictures';
import { pixelsPerDegree } from '../utils/projectionMath';
import { capAround, unitVectorFromRaDec, type SkyCap, type UnitVector } from '../utils/viewCull';

/** A projected grid point: its screen position, or null when it is off the visible side of the sky. */
type ScreenPoint = { x: number; y: number } | null;

/** One triangle of the mesh: three picture points and the three screen points they land on. */
export interface MeshTriangle {
  /** Picture points, in pixels of the full picture from its top-left corner. */
  source: [[number, number], [number, number], [number, number]];
  /** Screen points, in canvas pixels. */
  target: [[number, number], [number, number], [number, number]];
}

/**
 * A view this many times wider than the picture, or less, draws the full-size picture; a
 * wider view draws the smaller copy, which looks the same there and uses far less memory.
 */
const FULL_PICTURE_VIEW_RATIO = 3;

/**
 * Pixels each triangle is grown by when clipped, so neighbouring triangles overlap instead of
 * leaving an anti-aliased hairline between them. One pixel hides the seam at every zoom.
 */
const SEAM_OVERLAP_PX = 1.0;

/**
 * How far off the canvas, in canvas sizes, a projected point may lie and still be used. The
 * map's projection marks a point "not visible" once it is 100 px past the edge, but a triangle
 * reaching past the edge still has to be drawn, so its far corners are kept. Points much
 * further out are near the back of the sky, where the projection is no longer usable.
 */
const USABLE_POINT_CANVAS_SIZES = 20;

/**
 * While the user pans or zooms, each picture is drawn with about this many cells along each
 * side, not the full grid. A 4 by 4 mesh (32 triangles) is a fraction of the full mesh, and
 * a picture that moves for a fraction of a second shows no flaw from its slightly straighter
 * edges. The full grid is drawn again as soon as the view stops.
 */
export const COARSE_MESH_CELLS_PER_SIDE = 4;

/**
 * A standing picture whose side is at most this many pixels on screen is drawn with the coarse
 * mesh, and one up to twice that with twice as many cells; a larger one with its full grid. A cell
 * is then at most 32 pixels, across which the map's projection bends by far less than a pixel. A
 * full mesh is 512 triangles, each a separate clip and draw on the canvas, and at a wide view
 * dozens of pictures are on screen, each a few pixels across.
 */
export const COARSE_PICTURE_SIDE_PX = 128;

/**
 * Picks how many grid cells to merge into one while the view is moving.
 *
 * The step must divide the cell count, so the coarse cells still end exactly on the picture's
 * far edge. It is the smallest divisor that leaves at most the wanted number of cells.
 *
 * @param {number} cellsPerSide The picture's grid cells along one side.
 * @param {number} [maximumCells] The most mesh cells wanted along a side.
 * @returns {number} The step, 1 when the grid is already coarse.
 */
export function coarseMeshStride(cellsPerSide: number, maximumCells: number = COARSE_MESH_CELLS_PER_SIDE): number {
  for (let stride = 1; stride < cellsPerSide; stride += 1) {
    if (cellsPerSide % stride === 0 && cellsPerSide / stride <= maximumCells) return stride;
  }
  return Math.max(1, cellsPerSide);
}

/**
 * Picks how many grid cells to merge into one for a picture of a given size on screen.
 *
 * @param {number} cellsPerSide The picture's grid cells along one side.
 * @param {number} sidePx The length of the picture's side on screen, in pixels.
 * @param {boolean} viewInMotion Whether the view is being panned or zoomed.
 * @returns {number} The step between the grid points to use.
 */
export function meshStride(cellsPerSide: number, sidePx: number, viewInMotion: boolean): number {
  if (viewInMotion || sidePx <= COARSE_PICTURE_SIDE_PX) return coarseMeshStride(cellsPerSide);
  if (sidePx <= 2 * COARSE_PICTURE_SIDE_PX) return coarseMeshStride(cellsPerSide, 2 * COARSE_MESH_CELLS_PER_SIDE);
  return 1;
}

/** What is worked out once for a picture's grid: each point's direction and a circle around them. */
export interface GridGeometry {
  directions: UnitVector[];
  cap: SkyCap;
}

/** The geometry of each grid seen so far; a new picture list brings new grids. */
const gridGeometries = new WeakMap<StackSkyPicture['grid'], GridGeometry>();

/**
 * Gives where a picture's grid points are in the sky, working it out the first time only.
 *
 * @param {StackSkyPicture} picture The picture and its sky grid.
 * @returns {GridGeometry} The directions of the points and the patch of sky they cover.
 */
export function gridGeometry(picture: StackSkyPicture): GridGeometry {
  let geometry = gridGeometries.get(picture.grid);
  if (!geometry) {
    const directions = picture.grid.map(([ra, dec]) => unitVectorFromRaDec(ra, dec));
    geometry = { directions, cap: capAround(directions[Math.floor(directions.length / 2)], directions) };
    gridGeometries.set(picture.grid, geometry);
  }
  return geometry;
}

/** How projectGrid may save work. */
export interface GridProjectionOptions {
  /** Project only every stride-th point of every stride-th row, the ones a coarse mesh uses. */
  stride?: number;
  /** The map's projection of directions, which needs no trigonometry (see ProjectionContext). */
  projectDirection?: ProjectionContext['projectDirection'];
}

/**
 * Projects the grid points of a picture.
 *
 * @param {StackSkyPicture} picture The picture and its sky grid.
 * @param {ProjectionContext['projectCoords']} projectCoords The sky map's projection.
 * @param {number} [width] The canvas width, to judge how far out a point may be.
 * @param {number} [height] The canvas height.
 * @param {GridProjectionOptions} [options] How to save work.
 * @returns {ScreenPoint[]} One screen point per grid point, in grid order; null for a point
 *   toward the back of the sky, and for one the stride leaves out.
 */
export function projectGrid(
  picture: StackSkyPicture,
  projectCoords: ProjectionContext['projectCoords'],
  width: number = Infinity,
  height: number = Infinity,
  { stride = 1, projectDirection }: GridProjectionOptions = {},
): ScreenPoint[] {
  const reach = USABLE_POINT_CANVAS_SIZES * Math.max(width, height);
  const size = picture.grid_size;
  const directions = projectDirection ? gridGeometry(picture).directions : null;
  const screen: ScreenPoint[] = new Array(picture.grid.length).fill(null);
  for (let index = 0; index < screen.length; index += 1) {
    if (stride > 1 && (index % size % stride !== 0 || Math.floor(index / size) % stride !== 0)) continue;
    const point = directions && projectDirection
      ? projectDirection(directions[index])
      : projectCoords(picture.grid[index][0], picture.grid[index][1]);
    if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) continue;
    // Off-screen points are kept (a triangle reaching past the edge needs them) unless they
    // are so far out that they lie toward the back of the sky.
    if (!point.visible && (Math.abs(point.x) > reach || Math.abs(point.y) > reach)) continue;
    screen[index] = { x: point.x, y: point.y };
  }
  return screen;
}

/**
 * Whether a triangle lies wholly outside the canvas: all three corners beyond the same edge.
 * A triangle that only reaches past an edge is kept, so the picture is not cut at the edges.
 *
 * @param {MeshTriangle['target']} corners The screen corners.
 * @param {number} width The canvas width.
 * @param {number} height The canvas height.
 * @returns {boolean} True when nothing of the triangle can be on the canvas.
 */
export function isTriangleOffCanvas(corners: MeshTriangle['target'], width: number, height: number): boolean {
  return corners.every(([x]) => x < 0) || corners.every(([x]) => x > width)
    || corners.every(([, y]) => y < 0) || corners.every(([, y]) => y > height);
}

/**
 * Builds the triangle mesh of a picture from its projected grid.
 *
 * Each grid cell gives two triangles, which share their edges exactly (the same grid points),
 * so the mesh has no gaps. A triangle with a corner toward the back of the sky is left out.
 *
 * @param {StackSkyPicture} picture The picture and its grid size.
 * @param {ScreenPoint[]} screen The projected grid points (see projectGrid).
 * @param {number} [stride] Grid cells merged into one mesh cell; 1 uses every grid point. It
 *   must divide the number of cells along a side (see coarseMeshStride).
 * @returns {MeshTriangle[]} The triangles to draw.
 */
export function buildMesh(picture: StackSkyPicture, screen: ScreenPoint[], stride: number = 1): MeshTriangle[] {
  const size = picture.grid_size;
  const cell = size - 1;
  const pictureX = (column: number) => (column / cell) * picture.width;
  const pictureY = (row: number) => (row / cell) * picture.height;
  const triangles: MeshTriangle[] = [];
  for (let row = 0; row < cell; row += stride) {
    for (let column = 0; column < cell; column += stride) {
      const topLeft = screen[row * size + column];
      const topRight = screen[row * size + column + stride];
      const bottomLeft = screen[(row + stride) * size + column];
      const bottomRight = screen[(row + stride) * size + column + stride];
      const sourceTopLeft: [number, number] = [pictureX(column), pictureY(row)];
      const sourceTopRight: [number, number] = [pictureX(column + stride), pictureY(row)];
      const sourceBottomLeft: [number, number] = [pictureX(column), pictureY(row + stride)];
      const sourceBottomRight: [number, number] = [pictureX(column + stride), pictureY(row + stride)];
      if (topLeft && topRight && bottomLeft) {
        triangles.push({
          source: [sourceTopLeft, sourceTopRight, sourceBottomLeft],
          target: [[topLeft.x, topLeft.y], [topRight.x, topRight.y], [bottomLeft.x, bottomLeft.y]],
        });
      }
      if (topRight && bottomRight && bottomLeft) {
        triangles.push({
          source: [sourceTopRight, sourceBottomRight, sourceBottomLeft],
          target: [[topRight.x, topRight.y], [bottomRight.x, bottomRight.y], [bottomLeft.x, bottomLeft.y]],
        });
      }
    }
  }
  return triangles;
}

/**
 * Whether any part of the projected grid can be on the canvas.
 *
 * @param {ScreenPoint[]} screen The projected grid points.
 * @param {number} width The canvas width.
 * @param {number} height The canvas height.
 * @returns {boolean} True when the grid's screen box overlaps the canvas.
 */
export function isGridInView(screen: ScreenPoint[], width: number, height: number): boolean {
  let left = Infinity;
  let right = -Infinity;
  let top = Infinity;
  let bottom = -Infinity;
  for (const point of screen) {
    if (!point) continue;
    left = Math.min(left, point.x);
    right = Math.max(right, point.x);
    top = Math.min(top, point.y);
    bottom = Math.max(bottom, point.y);
  }
  return right >= 0 && left <= width && bottom >= 0 && top <= height;
}

/**
 * Draws one triangle of a picture: clips to the screen triangle and draws the picture with
 * the affine mapping that sends the picture triangle onto it.
 *
 * @param {CanvasRenderingContext2D} context The canvas.
 * @param {PictureDrawable} drawable The loaded picture (full or smaller copy).
 * @param {number} drawableScale The copy's size divided by the full picture's size.
 * @param {MeshTriangle} triangle The triangle.
 * @returns {void}
 */
function drawTriangle(
  context: CanvasRenderingContext2D,
  drawable: PictureDrawable,
  drawableScale: number,
  triangle: MeshTriangle,
): void {
  const [[u0, v0], [u1, v1], [u2, v2]] = triangle.source.map(([u, v]) => [u * drawableScale, v * drawableScale]);
  const [[x0, y0], [x1, y1], [x2, y2]] = triangle.target;
  const determinant = (u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0);
  if (Math.abs(determinant) < 1e-9) return;
  // The affine map (u, v) -> (x, y) through the three corner pairs.
  const a = ((x1 - x0) * (v2 - v0) - (x2 - x0) * (v1 - v0)) / determinant;
  const b = ((y1 - y0) * (v2 - v0) - (y2 - y0) * (v1 - v0)) / determinant;
  const c = ((x2 - x0) * (u1 - u0) - (x1 - x0) * (u2 - u0)) / determinant;
  const d = ((y2 - y0) * (u1 - u0) - (y1 - y0) * (u2 - u0)) / determinant;
  const e = x0 - a * u0 - c * v0;
  const f = y0 - b * u0 - d * v0;

  // Grow the clip triangle a little from its center, so neighbours overlap instead of leaving a seam.
  const centerX = (x0 + x1 + x2) / 3;
  const centerY = (y0 + y1 + y2) / 3;
  const grow = (x: number, y: number): [number, number] => {
    const length = Math.hypot(x - centerX, y - centerY) || 1;
    return [x + ((x - centerX) / length) * SEAM_OVERLAP_PX, y + ((y - centerY) / length) * SEAM_OVERLAP_PX];
  };

  context.save();
  context.beginPath();
  context.moveTo(...grow(x0, y0));
  context.lineTo(...grow(x1, y1));
  context.lineTo(...grow(x2, y2));
  context.closePath();
  context.clip();
  context.transform(a, b, c, d, e, f);
  context.drawImage(drawable, 0, 0);
  context.restore();
}

/**
 * Smaller copies of pictures, each half the size of the one before, kept per picture.
 *
 * Stars in a stack picture are point-like. Drawn straight from the full picture at a small
 * size, each screen pixel takes only a few of the picture's pixels (bilinear sampling skips
 * the rest). As the sky moves by fractions of a pixel, a star's few pixels are picked up and
 * dropped in turn, so the star flickers: it twinkles. A copy that is already close to the
 * on-screen size has been averaged properly, once, so every pixel counts and nothing flickers.
 */
const reducedCopies = new WeakMap<object, HTMLCanvasElement[]>();

/**
 * Picks the reduced copy to draw: the smallest one that is still at least as big as it is
 * drawn on screen, so drawing it shrinks it by less than a factor of two.
 *
 * The copy changes only when the zoom crosses a factor of two, never from the slow motion of
 * the sky, so the copy in use stays the same from one frame to the next.
 *
 * @param {PictureDrawable} drawable The loaded picture (full or smaller copy).
 * @param {number} screenScale Screen pixels per picture pixel of the drawable.
 * @returns {{ drawable: PictureDrawable, factor: number }} The drawable to use, and its size
 *   divided by the original's size (1 for the original).
 */
export function pickReducedCopy(
  drawable: PictureDrawable,
  screenScale: number,
): { drawable: PictureDrawable; factor: number } {
  const levels = Number.isFinite(screenScale) && screenScale > 0 ? Math.floor(Math.log2(1 / screenScale)) : 0;
  if (levels < 1) return { drawable, factor: 1 };
  const copies = reducedCopies.get(drawable) ?? [];
  reducedCopies.set(drawable, copies);
  let source: PictureDrawable = drawable;
  for (let level = 1; level <= Math.min(levels, MAX_REDUCTION_LEVELS); level += 1) {
    if (!copies[level]) {
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(drawableWidth(drawable) / 2 ** level));
      canvas.height = Math.max(1, Math.round(drawableHeight(drawable) / 2 ** level));
      const copyContext = canvas.getContext('2d');
      if (!copyContext) return { drawable: source, factor: source === drawable ? 1 : 2 ** -(level - 1) };
      copyContext.imageSmoothingEnabled = true;
      copyContext.imageSmoothingQuality = 'high';
      copyContext.drawImage(source, 0, 0, canvas.width, canvas.height);
      copies[level] = canvas;
    }
    source = copies[level];
  }
  const used = Math.min(levels, MAX_REDUCTION_LEVELS);
  return { drawable: source, factor: 2 ** -used };
}

/** The most times a picture is halved: 2 ** 6 = 64 times smaller is far below any useful size. */
const MAX_REDUCTION_LEVELS = 6;

/**
 * The height of a drawable in pixels.
 *
 * @param {PictureDrawable} drawable The picture or copy.
 * @returns {number} Its height.
 */
function drawableHeight(drawable: PictureDrawable): number {
  return 'naturalHeight' in drawable ? drawable.naturalHeight : drawable.height;
}

/**
 * Screen pixels per picture pixel of a mesh triangle, from the areas of its two corner sets.
 *
 * @param {MeshTriangle} triangle The triangle.
 * @returns {number} The linear scale, 0 when the triangle has no area.
 */
export function triangleScreenScale(triangle: MeshTriangle): number {
  const area = ([[x0, y0], [x1, y1], [x2, y2]]: MeshTriangle['source']) => Math.abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0));
  const sourceArea = area(triangle.source);
  return sourceArea > 0 ? Math.sqrt(area(triangle.target) / sourceArea) : 0;
}

/**
 * The width of a drawable in pixels.
 *
 * @param {PictureDrawable} drawable The picture or copy.
 * @returns {number} Its width.
 */
function drawableWidth(drawable: PictureDrawable): number {
  return 'naturalWidth' in drawable ? drawable.naturalWidth : drawable.width;
}

/**
 * The Images layer: draws each target's stack picture where it lies on the sky.
 */
export class StackPictureOverlay implements PlanetariumOverlay {
  id = 'stack-pictures';
  name = 'Stack Pictures';

  /**
   * Draws every picture in view, if the Images layer is on.
   *
   * @param {CanvasRenderingContext2D} context The 2D canvas.
   * @param {ProjectionContext} projectionContext The projection and the layer's pictures.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    const layer = projectionContext.stackPictures;
    if (!layer || !layer.show || layer.pictures.length === 0) return;

    // The triangles overlap a little at their edges. Drawn straight onto the sky at part
    // opacity, each overlap strip would be painted twice and show as a light line. So the
    // pictures are drawn at full strength on a separate canvas, which is then faded once.
    const width = context.canvas?.width ?? projectionContext.width;
    const height = context.canvas?.height ?? projectionContext.height;
    const scratch = this.getScratch(width, height);
    if (!scratch) return;
    scratch.setTransform(1, 0, 0, 1, 0, 0);
    scratch.clearRect(0, 0, width, height);
    scratch.setTransform(context.getTransform());
    this.drawPictures(scratch, projectionContext);

    context.save();
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.globalAlpha = layer.opacity;
    context.drawImage(scratch.canvas, 0, 0);
    context.restore();
  }

  /** The separate canvas the pictures are drawn on before they are faded onto the sky. */
  private scratch: CanvasRenderingContext2D | null = null;

  /**
   * Makes the overlay.
   *
   * @param {(width: number, height: number) => CanvasRenderingContext2D | null} [createScratch]
   *   Makes the separate canvas; tests pass a stand-in. By default a new page canvas is made.
   */
  constructor(
    private readonly createScratch: (width: number, height: number) => CanvasRenderingContext2D | null = (width, height) => {
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      return canvas.getContext('2d');
    },
  ) {}

  /**
   * The separate canvas, sized to the sky canvas.
   *
   * @param {number} width The sky canvas width in device pixels.
   * @param {number} height The sky canvas height in device pixels.
   * @returns {CanvasRenderingContext2D | null} Its 2D context, or null when none can be made.
   */
  private getScratch(width: number, height: number): CanvasRenderingContext2D | null {
    const canvas = this.scratch?.canvas;
    if (this.scratch && canvas && (canvas.width !== width || canvas.height !== height)) {
      canvas.width = width;
      canvas.height = height;
    }
    if (!this.scratch) this.scratch = this.createScratch(width, height);
    return this.scratch;
  }

  /**
   * Draws every picture in view at full strength.
   *
   * @param {CanvasRenderingContext2D} context The canvas to draw on.
   * @param {ProjectionContext} projectionContext The projection and the layer's pictures.
   * @returns {void}
   */
  private drawPictures(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void {
    const layer = projectionContext.stackPictures;
    if (!layer) return;
    context.save();
    context.imageSmoothingEnabled = true;
    // High quality smoothing averages the picture's pixels when it is drawn smaller; the
    // default (low) quality just blends the nearest four and aliases point-like stars.
    context.imageSmoothingQuality = 'high';
    const pixelRatio = context.getTransform?.().a || 1;
    const { width, height, fov, projectCoords, projectDirection, isSkyPatchOnScreen, viewInMotion } = projectionContext;
    const scalePxPerDeg = pixelsPerDegree(width, height, fov);
    for (const picture of layer.pictures) {
      const { cap } = gridGeometry(picture);
      if (isSkyPatchOnScreen && !isSkyPatchOnScreen(cap)) continue;
      // The patch reaches from the middle to the corners, half a diagonal; a side is that times the root of 2.
      const sidePx = ((cap.radius * 180) / Math.PI) * Math.SQRT2 * scalePxPerDeg;
      const stride = meshStride(picture.grid_size - 1, sidePx, !!viewInMotion);
      const screen = projectGrid(picture, projectCoords, width, height, { stride, projectDirection });
      if (!isGridInView(screen, width, height)) continue;
      const center = picture.grid[Math.floor(picture.grid.length / 2)];
      const corner = picture.grid[0];
      // The picture's size on the sky, roughly, from its center to a corner and back.
      const pictureSpanDeg = 2 * Math.hypot(
        (center[0] - corner[0]) * Math.cos((center[1] * Math.PI) / 180),
        center[1] - corner[1],
      );
      const wantFull = projectionContext.fov <= pictureSpanDeg * FULL_PICTURE_VIEW_RATIO;
      const drawable = layer.getDrawable(picture, wantFull);
      if (!drawable) continue;
      const baseScale = drawableWidth(drawable) / picture.width;
      const triangles = buildMesh(picture, screen, stride);
      // On-screen size of one drawable pixel, from the first triangle (the picture is drawn
      // at one scale; the zoom changes it, the slow sky motion does not change the copy).
      const onScreen = triangles.length > 0 ? (triangleScreenScale(triangles[0]) * pixelRatio) / baseScale : 0;
      const reduced = pickReducedCopy(drawable, onScreen);
      const scale = baseScale * reduced.factor;
      for (const triangle of triangles) {
        if (isTriangleOffCanvas(triangle.target, projectionContext.width, projectionContext.height)) continue;
        drawTriangle(context, reduced.drawable, scale, triangle);
      }
    }
    context.restore();
  }
}
