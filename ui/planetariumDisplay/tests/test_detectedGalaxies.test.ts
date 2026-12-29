/**
 * @fileoverview Tests of the galaxies astrometry saw on the library's stacks, as the Planetarium
 * draws them: which objects become markers (galaxies only, none that a library target already
 * stands for), the ellipse each one gets from its position, axes and position angle, the zoom
 * gates (outline, minimum size, label) that keep a wide view free of marks, the target shape swap, the green color, and that its label is not a click
 * target.
 */

import { describe, expect, it, vi } from 'vitest';
import { DETECTED_GALAXY_ID_PREFIX, detectedGalaxyLayers, detectedGalaxyMarkers, withDetectedGalaxyShapes } from '../layers/detectedGalaxies';
import { chooseTargetMarker } from '../layers/targetMarkers';
import { DETECTED_GALAXY_LABEL_MAX_FOV_DEG, DETECTED_GALAXY_MAX_FOV_DEG } from '../layers/detectedGalaxies';
import { SMALL_MARKER_RADIUS_PX } from '../layers/targetMarkers';
import { TargetOverlay } from '../layers/TargetOverlay';
import type { DetectedFieldObject, PlanetariumTarget } from '../../common/types/planetariumTypes';
import type { ProjectionContext } from '../layers/overlayTypes';

/**
 * Builds one detected object.
 *
 * @param {Partial<DetectedFieldObject>} changes Fields to set over the defaults.
 * @returns {DetectedFieldObject} The object, a 4 by 2 arcminute galaxy at RA 10, Dec 20.
 */
function detected(changes: Partial<DetectedFieldObject> = {}): DetectedFieldObject {
  return {
    name: 'NGC 7335', simbad_id: 'NGC  7335', kind: 'galaxy', ra: 10, dec: 20,
    major_axis_arcmin: 4, minor_axis_arcmin: 2, position_angle_deg: 90, shape_assumed: false,
    members: [], seen_in: ['NGC 7331'], ...changes,
  };
}

/**
 * A flat stand-in projection around RA 10, Dec 20 with north up and east left.
 *
 * @param {number} scale Pixels per degree.
 * @returns {ProjectionContext['projectCoords']} The projection.
 */
function flatProjection(scale: number): ProjectionContext['projectCoords'] {
  return (ra: number, dec: number) => ({
    x: 200 - (ra - 10) * Math.cos((20 * Math.PI) / 180) * scale,
    y: 150 - (dec - 20) * scale,
    visible: true,
    alt: 45,
  });
}

/**
 * Draws the target layer with a recording canvas.
 *
 * @param {PlanetariumTarget[]} detectedGalaxies The galaxies to draw.
 * @param {number} scale Pixels per degree.
 * @param {number} [fov] The view's width in degrees.
 * @returns {{ strokes: string[]; ellipse: ReturnType<typeof vi.fn>; overlay: TargetOverlay }} The colors
 *   stroked, the ellipse calls and the overlay.
 */
function drawGalaxies(detectedGalaxies: PlanetariumTarget[], scale: number, fov = 4) {
  const strokes: string[] = [];
  const context = {
    save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), arc: vi.fn(),
    moveTo: vi.fn(), lineTo: vi.fn(), ellipse: vi.fn(), lineWidth: 1, strokeStyle: '',
    rect: vi.fn(), fill: vi.fn(), fillText: vi.fn(), measureText: (text: string) => ({ width: text.length * 6 }),
    stroke: vi.fn(function (this: { strokeStyle: string }) { strokes.push(this.strokeStyle); }),
  };
  const projectionContext = {
    width: 400, height: 300, fov, showMyStars: true, selectedTargetId: '',
    projectCoords: flatProjection(scale), targets: [], detectedGalaxies,
  } as unknown as ProjectionContext;
  const overlay = new TargetOverlay();
  overlay.draw(context as unknown as CanvasRenderingContext2D, projectionContext);
  return { strokes, ellipse: context.ellipse, overlay };
}

describe('detected galaxy markers', () => {
  /** Only galaxies are drawn: a group's members are galaxies of their own, and a nebula is not one. */
  it('keeps galaxies and leaves out nebulae and groups', () => {
    const markers = detectedGalaxyMarkers(
      [detected(), detected({ name: 'M 57', simbad_id: 'M  57', kind: 'nebula' }), detected({ name: 'Quintet', simbad_id: 'Q', kind: 'group' })],
      [],
    );

    expect(markers.map((marker) => marker.common_name)).toEqual(['NGC 7335']);
    expect(markers[0].id).toBe(`${DETECTED_GALAXY_ID_PREFIX}NGC  7335`);
  });

  /** A galaxy that is a library target already has its marker, so it is not drawn twice. */
  it('leaves out a galaxy a library target stands for, by name or by position', () => {
    const byName: PlanetariumTarget = { id: 'ngc 7335', ra: 50, dec: 0 };
    const byPosition: PlanetariumTarget = { id: 'Some field', ra: 10.01, dec: 20.01 };
    const far: PlanetariumTarget = { id: 'Far', ra: 12, dec: 20 };

    expect(detectedGalaxyMarkers([detected()], [byName])).toHaveLength(0);
    expect(detectedGalaxyMarkers([detected()], [byPosition])).toHaveLength(0);
    expect(detectedGalaxyMarkers([detected()], [far])).toHaveLength(1);
  });

  /** The catalog shape reaches the marker as axes and angle; an assumed shape is a circle. */
  it('passes the axes and angle, and drops them when the shape was assumed', () => {
    const [shaped] = detectedGalaxyMarkers([detected()], []);
    const [circle] = detectedGalaxyMarkers([detected({ shape_assumed: true })], []);

    expect([shaped.major_axis_arcmin, shaped.minor_axis_arcmin, shaped.position_angle_deg]).toEqual([4, 2, 90]);
    expect([circle.major_axis_arcmin, circle.minor_axis_arcmin, circle.position_angle_deg]).toEqual([4, null, null]);
  });
});

describe('detected galaxy ellipse', () => {
  /** East is left on the stand-in sky, so a position angle of 90 puts the major axis along the screen's x axis. */
  it('sizes and turns the ellipse from the sky position, axes and position angle', () => {
    const [galaxy] = detectedGalaxyMarkers([detected()], []);

    const marker = chooseTargetMarker({
      target: galaxy, isSelected: false, shownPicture: null, projectCoords: flatProjection(1000),
      pixelsPerDeg: 1000, width: 400, height: 300,
    });

    expect(marker.kind).toBe('ellipse');
    if (marker.kind !== 'ellipse') return;
    expect([marker.x, marker.y]).toEqual([200, 150]);
    // 4 arcminutes across is 66.7 pixels at 1000 pixels per degree, so the half is 33.3.
    expect(marker.semiMajorPx).toBeCloseTo(33.33, 1);
    expect(marker.semiMinorPx).toBeCloseTo(16.67, 1);
    expect(Math.abs(Math.cos(marker.rotationRad))).toBeCloseTo(1, 2);
  });
});

describe('drawing detected galaxies', () => {
  /** Zoomed in, the outline and its label are drawn in the field-object green. */
  it('draws the outline and a label in the field-object color when zoomed in', () => {
    document.documentElement.style.setProperty('--field-object-marker', 'rgb(7, 8, 9)');
    const [galaxy] = detectedGalaxyMarkers([detected()], []);

    const { strokes, ellipse } = drawGalaxies([galaxy], 1000);

    document.documentElement.style.removeProperty('--field-object-marker');
    expect(ellipse).toHaveBeenCalled();
    expect(strokes[0]).toBe('rgb(7, 8, 9)');
  });

  /** A wider view than the gate draws nothing, so the whole sky has no marks. */
  it('draws nothing when the view is wider than the outline gate', () => {
    const [galaxy] = detectedGalaxyMarkers([detected()], []);

    const { strokes, ellipse, overlay } = drawGalaxies([galaxy], 1000, DETECTED_GALAXY_MAX_FOV_DEG + 1);

    expect(ellipse).not.toHaveBeenCalled();
    expect(strokes).toHaveLength(0);
    expect(overlay.findLabelAt(200, 150)).toBeNull();
  });

  /** A galaxy too small to see is drawn at the smallest marker size, keeping its shape ratio. */
  it('draws a small galaxy at the smallest size, keeping its shape', () => {
    const [galaxy] = detectedGalaxyMarkers([detected({ major_axis_arcmin: 1, minor_axis_arcmin: 0.5 })], []);

    const { ellipse } = drawGalaxies([galaxy], 100, 4);

    expect(ellipse).toHaveBeenCalledTimes(1);
    const [, , semiMajor, semiMinor] = ellipse.mock.calls[0];
    expect(semiMajor).toBeCloseTo(SMALL_MARKER_RADIUS_PX, 5);
    expect(semiMinor).toBeCloseTo(SMALL_MARKER_RADIUS_PX / 2, 5);
  });

  /** Names show from the closer view only, unless the true outline is large enough on screen. */
  it('names a grown galaxy only in the closer view, and a large outline at any zoom', () => {
    const small = detectedGalaxyMarkers([detected({ major_axis_arcmin: 1, minor_axis_arcmin: 0.5 })], [])[0];
    const large = detectedGalaxyMarkers([detected()], [])[0];
    const farSmall = drawGalaxies([small], 100, 4).overlay;
    const nearSmall = drawGalaxies([small], 100, DETECTED_GALAXY_LABEL_MAX_FOV_DEG).overlay;
    // 4 arcminutes at 400 pixels per degree is a 13 pixel half-length, over the label's minimum.
    const farLarge = drawGalaxies([large], 400, 4).overlay;

    expect((farSmall as unknown as { placedLabels: unknown[] }).placedLabels).toHaveLength(0);
    expect((nearSmall as unknown as { placedLabels: unknown[] }).placedLabels).toHaveLength(1);
    expect((farLarge as unknown as { placedLabels: unknown[] }).placedLabels).toHaveLength(1);
  });

  /** A detected galaxy is not a library target, so clicking its label must not pick one. */
  it('does not report its label as a target', () => {
    const [galaxy] = detectedGalaxyMarkers([detected()], []);

    const { overlay } = drawGalaxies([galaxy], 1000);

    for (let x = 0; x < 400; x += 4) expect(overlay.findLabelAt(x, 150 - 40)).toBeNull();
  });
});

describe('library targets that are detected galaxies', () => {
  /** Such a target gets the galaxy's real shape (and keeps its id, so it stays clickable). */
  it('gives the target the galaxy shape and keeps its id', () => {
    const target: PlanetariumTarget = { id: 'NGC 7331', ra: 10.01, dec: 20.01, major_axis_arcmin: 10 };
    const other: PlanetariumTarget = { id: 'M 13', ra: 200, dec: 36 };

    const [shaped, untouched] = withDetectedGalaxyShapes([target, other], [detected()]);

    expect(shaped.id).toBe('NGC 7331');
    expect([shaped.major_axis_arcmin, shaped.minor_axis_arcmin, shaped.position_angle_deg]).toEqual([4, 2, 90]);
    expect(untouched).toBe(other);
  });

  /** The library's own shape wins, so every screen draws the target the same way. */
  it('keeps the shape the target already has', () => {
    const target: PlanetariumTarget = {
      id: 'NGC 7331', ra: 10, dec: 20, major_axis_arcmin: 9.27, minor_axis_arcmin: 3.76, position_angle_deg: 170,
    };

    expect(withDetectedGalaxyShapes([target], [detected()])[0]).toBe(target);
  });

  /** An assumed shape is only a circle, so it must not replace the target's own shape. */
  it('leaves the target alone when the galaxy shape was assumed', () => {
    const target: PlanetariumTarget = { id: 'NGC 7335', ra: 10, dec: 20 };

    expect(withDetectedGalaxyShapes([target], [detected({ shape_assumed: true })])[0]).toBe(target);
  });
});

describe('what the map draws with the Galaxies chip off', () => {
  /** The target keeps its real ellipse chip on or off; galaxies that are not targets show only chip on. */
  it('shapes the target but hides the other galaxies until the chip is on', () => {
    const target: PlanetariumTarget = { id: 'NGC 7331', ra: 10.01, dec: 20.01, major_axis_arcmin: 10 };
    const objects = [detected(), detected({ name: 'NGC 7335', simbad_id: 'NGC 7335', ra: 50, dec: 10 })];

    const off = detectedGalaxyLayers(objects, [target], [target], false);
    const on = detectedGalaxyLayers(objects, [target], [target], true);

    expect(off.mapTargets[0].position_angle_deg).toBe(90);
    expect(off.detectedGalaxies).toHaveLength(0);
    expect(on.mapTargets[0].position_angle_deg).toBe(90);
    expect(on.detectedGalaxies.map((galaxy) => galaxy.common_name)).toEqual(['NGC 7335']);
  });
});
