/**
 * @fileoverview Tests of the Planetarium's library target markers: which marker a target
 * gets (the same marker with or without a drawn picture, plus a picture outline for the
 * selected one; a small ring or corner brackets without a catalog size, an ellipse from a catalog shape), that the ellipse points the right way under
 * a turned sky, the picture outline built from the sky grid, the marker colors read from the
 * theme tokens, and that a click on a large marker still picks its target.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  chooseTargetMarker,
  footprintOutline,
  chooseFootprintOutline,
  offsetOnSky,
  SMALL_MARKER_RADIUS_PX,
  TARGET_MARKER_MIN_PX,
  type TargetMarkerInput,
} from '../layers/targetMarkers';
import { MISSING_MARKER_COLOR, TargetOverlay, shownPictureFor, picturesByTarget } from '../layers/TargetOverlay';
import { targetExtentDegrees } from '../layers/overlayShared';
import { clearThemeTokens, readThemeToken } from '../../common/utils/themeToken';
import { findNearestSource } from '../utils/hitTesting';
import type { PlanetariumTarget, StackSkyPicture } from '../../common/types/planetariumTypes';
import type { ProjectionContext } from '../layers/overlayTypes';

/** Pixels per degree of the stand-in projection. */
const SCALE = 100;

/**
 * A flat stand-in projection around RA 10, Dec 20: north up and east to the left, as on the
 * sky, turned on screen by `turnDeg` (clockwise).
 *
 * @param {number} turnDeg How far the sky is turned on screen, in degrees.
 * @param {number} scale Pixels per degree.
 * @returns {ProjectionContext['projectCoords']} The projection.
 */
function flatProjection(turnDeg = 0, scale = SCALE): ProjectionContext['projectCoords'] {
  const turn = (turnDeg * Math.PI) / 180;
  return (ra: number, dec: number) => {
    const east = (ra - 10) * Math.cos((20 * Math.PI) / 180);
    const north = dec - 20;
    // Unturned: east is -x, north is -y.
    const x0 = -east * scale;
    const y0 = -north * scale;
    return {
      x: 200 + x0 * Math.cos(turn) - y0 * Math.sin(turn),
      y: 150 + x0 * Math.sin(turn) + y0 * Math.cos(turn),
      visible: true,
      alt: 45,
    };
  };
}

/** A 3 x 3 grid picture one degree across around RA 10, Dec 20. */
const picture: StackSkyPicture = {
  target_id: 'M 81',
  picture_path: '/stacks/M_81_preview.jpg',
  picture_version: '',
  width: 200,
  height: 100,
  grid_size: 3,
  grid: [0, 1, 2].flatMap((row) => [0, 1, 2].map((column) => [10.5 - column * 0.5, 20.25 - row * 0.25] as [number, number])),
};

/**
 * Builds the marker input for a target with the stand-in projection.
 *
 * @param {Partial<PlanetariumTarget>} target Target fields to set.
 * @param {Partial<TargetMarkerInput>} rest Other inputs to set.
 * @returns {TargetMarkerInput} The input.
 */
function input(target: Partial<PlanetariumTarget>, rest: Partial<TargetMarkerInput> = {}): TargetMarkerInput {
  return {
    target: { id: 'M 81', ra: 10, dec: 20, ...target },
    isSelected: false,
    shownPicture: null,
    projectCoords: flatProjection(),
    pixelsPerDeg: SCALE,
    width: 400,
    height: 300,
    ...rest,
  };
}

describe('target marker choice', () => {
  /** A drawn picture does not change the marker; only the selected target's picture gets an outline. */
  it('keeps the marker for a target with a shown picture, and adds the outline when selected', () => {
    expect(chooseTargetMarker(input({}, { shownPicture: picture }))).toEqual(chooseTargetMarker(input({})));
    expect(chooseTargetMarker(input({}, { shownPicture: picture })).kind).toBe('ring');
    expect(chooseTargetMarker(input({ major_axis_arcmin: 30 }, { shownPicture: picture })).kind).toBe('ellipse');
    const selected = input({}, { shownPicture: picture, isSelected: true });
    expect(chooseTargetMarker(selected)).toEqual(chooseTargetMarker(input({}, { isSelected: true })));
    expect(chooseFootprintOutline(selected)?.length).toBeGreaterThan(0);
    expect(chooseFootprintOutline(input({}, { shownPicture: picture }))).toBeNull();
    expect(chooseFootprintOutline(input({}, { isSelected: true }))).toBeNull();
  });

  /** Without a picture or a catalog size: a small ring of fixed size, or brackets around the object when selected. */
  it('draws a small ring, or corner brackets around the object when selected', () => {
    expect(chooseTargetMarker(input({}))).toEqual({
      kind: 'ring', x: 200, y: 150, radiusPx: SMALL_MARKER_RADIUS_PX,
    });
    const brackets = chooseTargetMarker(input({}, { isSelected: true }));
    expect(brackets).toMatchObject({ kind: 'brackets', x: 200, y: 150, halfSizePx: 15 });
  });

  /** Zoomed far out, the selected brackets keep their smallest size. */
  it('keeps the selected brackets at least the smallest size', () => {
    const brackets = chooseTargetMarker(input({}, { isSelected: true, pixelsPerDeg: 1 }));
    expect(brackets).toMatchObject({ kind: 'brackets', halfSizePx: TARGET_MARKER_MIN_PX / 2 });
  });

  /** A target without a catalog size is drawn at the default size. */
  it('sizes a target without a catalog size at 18 arcminutes', () => {
    expect(targetExtentDegrees({ id: 'A', ra: 1, dec: 1, major_axis_arcmin: 12 })).toBeCloseTo(0.2);
    expect(targetExtentDegrees({ id: 'A', ra: 1, dec: 1, major_axis_arcmin: null })).toBeCloseTo(18 / 60);
  });

  /** A target off the visible side of the sky gets no marker. */
  it('draws nothing for a target that is not visible', () => {
    const hidden: ProjectionContext['projectCoords'] = () => ({ x: 0, y: 0, visible: false, alt: -10 });
    expect(chooseTargetMarker(input({}, { projectCoords: hidden, isSelected: true }))).toEqual({ kind: 'none' });
  });
});

describe('catalog shape ellipse', () => {
  const galaxy = { major_axis_arcmin: 30, minor_axis_arcmin: 12, position_angle_deg: 0 };

  /** Position angle 0 points north, which is up on an unturned sky. */
  it('points a position angle of 0 north', () => {
    const marker = chooseTargetMarker(input(galaxy, { isSelected: true }));
    expect(marker.kind).toBe('ellipse');
    if (marker.kind !== 'ellipse') return;
    expect(marker.semiMajorPx).toBeCloseTo(25, 0);
    expect(marker.semiMinorPx).toBeCloseTo(10, 0);
    expect(marker.rotationRad).toBeCloseTo(-Math.PI / 2, 2);
  });

  /** Position angle 90 points east, which is left on an unturned sky. */
  it('points a position angle of 90 east', () => {
    const marker = chooseTargetMarker(input({ ...galaxy, position_angle_deg: 90 }));
    if (marker.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${marker.kind}`);
    expect(Math.abs(marker.rotationRad)).toBeCloseTo(Math.PI, 2);
  });

  /** When the sky turns on screen, the ellipse turns with it. */
  it('turns with the sky', () => {
    const marker = chooseTargetMarker(input(galaxy, { projectCoords: flatProjection(30) }));
    if (marker.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${marker.kind}`);
    expect(marker.rotationRad).toBeCloseTo(-Math.PI / 2 + Math.PI / 6, 2);
  });

  /** A tiny ellipse keeps its shape at the smallest size that shows; a selected one is larger. */
  it('grows a tiny ellipse to the smallest size, keeping its shape', () => {
    const tiny = { major_axis_arcmin: 1, minor_axis_arcmin: 0.5, position_angle_deg: 45 };
    const faint = chooseTargetMarker(input(tiny));
    if (faint.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${faint.kind}`);
    expect(faint.semiMajorPx).toBeCloseTo(SMALL_MARKER_RADIUS_PX, 3);
    expect(faint.semiMinorPx).toBeCloseTo(SMALL_MARKER_RADIUS_PX / 2, 3);
    const grown = chooseTargetMarker(input(tiny, { isSelected: true }));
    if (grown.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${grown.kind}`);
    expect(grown.semiMajorPx).toBeCloseTo(TARGET_MARKER_MIN_PX / 2, 3);
    expect(grown.semiMinorPx).toBeCloseTo(TARGET_MARKER_MIN_PX / 4, 3);
  });

  /** With only a major axis the marker is a circle of that size, like the Image Processing overlay's. */
  it('draws a circle of the major axis when the minor axis and angle are missing', () => {
    const marker = chooseTargetMarker(input({ major_axis_arcmin: 30 }));
    if (marker.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${marker.kind}`);
    expect(marker.semiMajorPx).toBeCloseTo(25, 0);
    expect(marker.semiMinorPx).toBeCloseTo(marker.semiMajorPx, 6);
  });

  /** A width without an angle has no direction, so it is a circle too. */
  it('draws a circle when only the angle is missing', () => {
    const marker = chooseTargetMarker(input({ major_axis_arcmin: 30, minor_axis_arcmin: 12 }));
    if (marker.kind !== 'ellipse') throw new Error(`expected an ellipse, got ${marker.kind}`);
    expect(marker.semiMinorPx).toBeCloseTo(marker.semiMajorPx, 6);
  });

  /** An unselected target with a size gets its ellipse, not the fixed ring. */
  it('draws an unselected target with a size as an ellipse', () => {
    expect(chooseTargetMarker(input({ major_axis_arcmin: 30 })).kind).toBe('ellipse');
    expect(chooseTargetMarker(input({ major_axis_arcmin: null })).kind).toBe('ring');
  });

  /** The ellipse grows in step with the zoom (pixels per degree). */
  it('scales the radii with the zoom', () => {
    const near = chooseTargetMarker(input(galaxy));
    const far = chooseTargetMarker(input(galaxy, { projectCoords: flatProjection(0, SCALE * 2) }));
    if (near.kind !== 'ellipse' || far.kind !== 'ellipse') throw new Error('expected ellipses');
    expect(far.semiMajorPx).toBeCloseTo(near.semiMajorPx * 2, 3);
    expect(far.semiMinorPx).toBeCloseTo(near.semiMinorPx * 2, 3);
  });

  /** The step along the position angle lands in the right direction on the sky. */
  it('steps north and east on the sky', () => {
    const north = offsetOnSky(10, 20, 0, 1);
    expect(north.dec).toBeCloseTo(21, 6);
    expect(north.ra).toBeCloseTo(10, 6);
    const east = offsetOnSky(10, 20, 90, 1);
    expect(east.ra).toBeGreaterThan(10);
  });
});

describe('picture outline', () => {
  /** The outline walks the grid's outer points once around and closes at its start. */
  it('follows the grid edge through the projection', () => {
    const projection = flatProjection();
    const outline = footprintOutline(picture, projection);
    expect(outline).toHaveLength(4 * (picture.grid_size - 1) + 1);
    const expectedIndices = [0, 1, 2, 5, 8, 7, 6, 3, 0];
    expectedIndices.forEach((gridIndex, position) => {
      const [ra, dec] = picture.grid[gridIndex];
      const point = projection(ra, dec);
      expect(outline[position]?.x).toBeCloseTo(point.x, 6);
      expect(outline[position]?.y).toBeCloseTo(point.y, 6);
    });
  });
});

describe('shown picture check', () => {
  /**
   * Builds a projection context with the Images layer.
   *
   * @param {boolean} show Whether the layer is on.
   * @param {boolean} loaded Whether the picture has loaded.
   * @returns {ProjectionContext} The context.
   */
  function layerContext(show: boolean, loaded: boolean): ProjectionContext {
    return {
      width: 400,
      height: 300,
      projectCoords: flatProjection(),
      stackPictures: { show, opacity: 1, pictures: [picture], getDrawable: () => (loaded ? ({} as HTMLCanvasElement) : null) },
    } as unknown as ProjectionContext;
  }
  const target: PlanetariumTarget = { id: 'M 81', ra: 10, dec: 20 };

  /** A picture counts only when the layer is on and the picture has loaded. */
  it('counts a picture only when it is on and loaded', () => {
    const on = layerContext(true, true);
    expect(shownPictureFor(target, false, on, picturesByTarget(on))).toBe(picture);
    const loading = layerContext(true, false);
    expect(shownPictureFor(target, false, loading, picturesByTarget(loading))).toBeNull();
    const off = layerContext(false, true);
    expect(shownPictureFor(target, false, off, picturesByTarget(off))).toBeNull();
  });
});

describe('marker colors', () => {
  afterEach(() => {
    document.documentElement.style.removeProperty('--sky-target-marker');
    document.documentElement.style.removeProperty('--sky-target-marker-selected');
    clearThemeTokens();
  });

  /** The overlay strokes the faint token for an unselected target and the bright one for the selected. */
  it('reads the marker colors from the theme tokens', () => {
    clearThemeTokens();
    expect(readThemeToken('--sky-target-marker', MISSING_MARKER_COLOR)).toBe(MISSING_MARKER_COLOR);
    document.documentElement.style.setProperty('--sky-target-marker', 'rgb(1, 2, 3)');
    document.documentElement.style.setProperty('--sky-target-marker-selected', 'rgb(4, 5, 6)');

    const strokes: string[] = [];
    const context = {
      save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), arc: vi.fn(),
      moveTo: vi.fn(), lineTo: vi.fn(), ellipse: vi.fn(), lineWidth: 1, strokeStyle: '',
      rect: vi.fn(), fill: vi.fn(), fillText: vi.fn(), measureText: (text: string) => ({ width: text.length * 6 }),
      stroke: vi.fn(function (this: { strokeStyle: string }) { strokes.push(this.strokeStyle); }),
    };
    const projectionContext = {
      width: 400, height: 300, fov: 4, showMyStars: true, selectedTargetId: 'M 81',
      projectCoords: flatProjection(),
      targets: [{ id: 'M 81', ra: 10, dec: 20 }, { id: 'M 82', ra: 10.2, dec: 20.1 }],
    } as unknown as ProjectionContext;

    new TargetOverlay().draw(context as unknown as CanvasRenderingContext2D, projectionContext);

    // The first two strokes are the two markers; the names' edges follow, the selected target's in its color.
    expect(strokes.slice(0, 2)).toEqual(['rgb(4, 5, 6)', 'rgb(1, 2, 3)']);
    expect(strokes.slice(2)).toContain('rgb(4, 5, 6)');
    expect(context.fillText.mock.calls.map(([name]) => name)).toEqual(['M 81', 'M 82']);
    expect(context.arc).toHaveBeenCalledTimes(1);
  });
});

describe('target click test', () => {
  /** A click inside a large target's marker, away from its center, still picks it. */
  it('picks a target anywhere inside its catalog size', () => {
    const target = { id: 'M 31', ra: 10.68, dec: 41.27, major_axis_arcmin: 180, type: 'target' } as unknown as PlanetariumTarget;
    const base = {
      sources: [], targets: [target], showStars: true, showMyStars: true, showEnvironment: false,
      canvasWidth: 800, canvasHeight: 600, fov: 10, lst: 10.68, observerLat: 41.27, centerAlt: 90, centerAz: 0,
    };
    expect(findNearestSource({ ...base, clickX: 400, clickY: 300 })?.id).toBe('M 31');
    const smaller = { ...target, major_axis_arcmin: undefined };
    const farClick = { ...base, clickX: 400 + 80, clickY: 300 };
    expect(findNearestSource({ ...farClick })?.id).toBe('M 31');
    expect(findNearestSource({ ...farClick, targets: [smaller] })).toBeNull();
  });
});
