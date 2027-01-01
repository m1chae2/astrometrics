/**
 * @fileoverview Quick test for "can this object be on screen at all", used before the costly
 * sky-to-screen math.
 *
 * At a tight zoom only a tiny patch of sky is on screen, yet the map holds thousands of
 * stars. Each draw would turn every one of them into altitude and azimuth just to find that
 * almost all are far off screen. Here each object keeps a unit vector (a point on a sphere,
 * worked out once), and one dot product with the view center's vector gives its angle from the
 * center. Objects farther than the view's corner are skipped.
 */

/** A direction on the sphere as three numbers whose squares add to 1. */
export interface UnitVector {
  x: number;
  y: number;
  z: number;
}

/** An object at a fixed RA/Dec, in degrees. */
interface SkyPositioned {
  ra: number;
  dec: number;
}

/** A round patch of sky: the direction of its middle and how far it reaches from it, in radians. */
export interface SkyCap {
  middle: UnitVector;
  radius: number;
}

/**
 * Draws a circle around a set of directions.
 *
 * @param {UnitVector} middle - The direction the circle is centered on.
 * @param {UnitVector[]} directions - The directions it has to hold.
 * @returns {SkyCap} The smallest such circle around that middle.
 */
export function capAround(middle: UnitVector, directions: UnitVector[]): SkyCap {
  let lowestCosine = 1;
  for (const { x, y, z } of directions) {
    lowestCosine = Math.min(lowestCosine, x * middle.x + y * middle.y + z * middle.z);
  }
  return { middle, radius: Math.acos(Math.max(-1, lowestCosine)) };
}

/**
 * Tells whether any part of a patch of sky can be on screen.
 *
 * @param {SkyCap} cap - The patch.
 * @param {UnitVector} viewMiddle - The direction of the view's center, in the same axes as the patch.
 * @param {number} viewRadius - How far from its center the view reaches, in radians (see viewCullCosine).
 * @returns {boolean} False only when the whole patch is outside the view.
 */
export function capReachesView(cap: SkyCap, viewMiddle: UnitVector, viewRadius: number): boolean {
  const reach = viewRadius + cap.radius;
  if (reach >= Math.PI) return true;
  const { x, y, z } = cap.middle;
  return x * viewMiddle.x + y * viewMiddle.y + z * viewMiddle.z >= Math.cos(reach);
}

/**
 * How far past the canvas edge (pixels) the projection still calls a point visible. It matches
 * the 100 pixel margin in projectAltAz.
 */
export const VISIBLE_MARGIN_PX = 100;

/**
 * Safety factor on the cutoff angle. The cutoff is exact apart from rounding; one percent
 * extra costs almost nothing and means a star at the very edge is never dropped.
 */
const CUTOFF_ANGLE_SAFETY = 1.01;

/**
 * Turns RA and Dec into a unit vector.
 *
 * @param {number} raDegrees - Right ascension in degrees.
 * @param {number} decDegrees - Declination in degrees.
 * @returns {UnitVector} The direction.
 */
export function unitVectorFromRaDec(raDegrees: number, decDegrees: number): UnitVector {
  const ra = (raDegrees * Math.PI) / 180;
  const dec = (decDegrees * Math.PI) / 180;
  const cosDec = Math.cos(dec);
  return { x: cosDec * Math.cos(ra), y: cosDec * Math.sin(ra), z: Math.sin(dec) };
}

/**
 * Works out the smallest dot product (the cosine of the angle from the view center) that an
 * object on screen can have.
 *
 * The map projects with a stereographic projection, where a point A degrees from the center
 * lands r pixels away with r = pixelsPerDegree * (180 / pi) * 2 * tan(A / 2). So the farthest
 * visible point, a corner of the canvas plus the visible margin, is at
 * A = 2 * atan(r / (2 * pixelsPerDegree * 180 / pi)).
 *
 * @param {number} width - Canvas width in pixels.
 * @param {number} height - Canvas height in pixels.
 * @param {number} fov - Field of view in degrees.
 * @returns {number} The cosine cutoff; -1 (keep everything) for a wide view or an unmeasured canvas.
 */
export function viewCullCosine(width: number, height: number, fov: number): number {
  const pixelsPerDegree = Math.min(width, height) / fov;
  if (!(pixelsPerDegree > 0)) return -1;
  const cornerPixels = Math.hypot(width / 2 + VISIBLE_MARGIN_PX, height / 2 + VISIBLE_MARGIN_PX);
  const angle = 2 * Math.atan(cornerPixels / (2 * pixelsPerDegree * (180 / Math.PI)));
  const cutoffAngle = angle * CUTOFF_ANGLE_SAFETY;
  return cutoffAngle >= Math.PI ? -1 : Math.cos(cutoffAngle);
}

/**
 * Remembers each object's unit vector. The RA/Dec are stored with it, so an object edited in
 * place is worked out again.
 */
export class UnitVectorCache {
  private entries = new WeakMap<object, UnitVector & { ra: number; dec: number }>();

  /**
   * Gives the unit vector of an object, working it out only the first time.
   *
   * @param {SkyPositioned} object - The star or target; its identity is the key.
   * @returns {UnitVector} Its direction.
   */
  lookup(object: SkyPositioned): UnitVector {
    const entry = this.entries.get(object);
    if (entry && entry.ra === object.ra && entry.dec === object.dec) return entry;
    const vector = unitVectorFromRaDec(object.ra, object.dec);
    const created = { ...vector, ra: object.ra, dec: object.dec };
    this.entries.set(object, created);
    return created;
  }
}
