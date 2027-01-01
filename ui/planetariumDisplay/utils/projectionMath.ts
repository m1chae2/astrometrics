/**
 * @module projectionMath
 * @fileoverview Coordinate conversion and stereographic projection utilities.
 *
 * Provides stateless mathematical calculations for converting between Equatorial (RA/Dec)
 * and Horizontal (Alt/Az) coordinates, and projecting them into 2D screen space.
 */

import type { UnitVector } from './viewCull';

/**
 * Converts Equatorial coordinates (RA/Dec) to Horizontal coordinates (Alt/Az).
 * Uses observer's latitude and Local Sidereal Time (LST).
 *
 * @param {number} ra - Center Right Ascension in degrees.
 * @param {number} dec - Center Declination in degrees.
 * @param {number} lst - Local Sidereal Time in degrees.
 * @param {number} lat - Observer latitude in degrees.
 * @returns {{ alt: number; az: number }} Altitude and azimuth in degrees.
 */
export function getAltAz(ra: number, dec: number, lst: number, lat: number) {
  const haRad = ((lst - ra) * Math.PI) / 180.0;
  const decRad = (dec * Math.PI) / 180.0;
  const latRad = (lat * Math.PI) / 180.0;

  const sinAlt = Math.sin(decRad) * Math.sin(latRad) + Math.cos(decRad) * Math.cos(latRad) * Math.cos(haRad);
  const altRad = Math.asin(Math.max(-1, Math.min(1, sinAlt)));
  const altDeg = (altRad * 180.0) / Math.PI;

  // atan2-based azimuth (mirrors the hour-angle calc in getRaDec below) stays
  // numerically stable through zenith transits, where the old acos()-plus-
  // sign-flip approach would flicker between mirrored azimuths as cosAz's
  // floating-point noise crossed the acos domain edge right at transit.
  const sinAz = -Math.sin(haRad) * Math.cos(decRad);
  const cosAz = Math.sin(decRad) * Math.cos(latRad) - Math.cos(decRad) * Math.sin(latRad) * Math.cos(haRad);
  const azRad = Math.atan2(sinAz, cosAz);
  const azDeg = (azRad * 180.0 / Math.PI + 360.0) % 360.0;

  return { alt: altDeg, az: azDeg };
}

/**
 * Converts Horizontal coordinates (Alt/Az) to Equatorial coordinates (RA/Dec).
 *
 * @param {number} alt - Altitude in degrees.
 * @param {number} az - Azimuth in degrees.
 * @param {number} lst - Local Sidereal Time in degrees.
 * @param {number} lat - Observer latitude in degrees.
 * @returns {{ ra: number; dec: number }} Right Ascension and Declination in degrees.
 */
export function getRaDec(alt: number, az: number, lst: number, lat: number) {
  const altRad = (alt * Math.PI) / 180.0;
  const azRad = (az * Math.PI) / 180.0;
  const latRad = (lat * Math.PI) / 180.0;

  const sinDec = Math.sin(altRad) * Math.sin(latRad) + Math.cos(altRad) * Math.cos(latRad) * Math.cos(azRad);
  const decRad = Math.asin(Math.max(-1, Math.min(1, sinDec)));
  const decDeg = (decRad * 180.0) / Math.PI;

  const cosDec = Math.cos(decRad);
  let haDeg = 0;
  if (Math.abs(cosDec) > 0.0001) {
    const sinHA = (-Math.sin(azRad) * Math.cos(altRad)) / cosDec;
    const cosHA = (Math.sin(altRad) - Math.sin(decRad) * Math.sin(latRad)) / (cosDec * Math.cos(latRad));
    const haRad = Math.atan2(sinHA, cosHA);
    haDeg = (haRad * 180.0) / Math.PI;
  }

  const raDeg = (lst - haDeg + 360.0) % 360.0;
  return { ra: raDeg, dec: decDeg };
}

/**
 * Computes the pixels-per-degree scale factor used to convert angular sizes
 * into screen-space pixels for the current viewport.
 *
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @param {number} fov - Field of view in degrees.
 * @returns {number} Pixels per degree.
 */
export function pixelsPerDegree(width: number, height: number, fov: number): number {
  return Math.min(width, height) / fov;
}

/** The screen position of a point, and whether it is on the visible side of the sky and near the canvas. */
export interface ScreenProjection {
  x: number;
  y: number;
  visible: boolean;
}

/**
 * Builds a function that projects Alt/Az points for one fixed camera and canvas. The numbers
 * that depend only on the camera (the sines and cosines of its altitude, the scale and the
 * canvas center) are worked out once here, not again for every star. The results are the same
 * as calling {@link projectAltAz} for each point.
 *
 * @param {number} centerAlt - Viewport center altitude in degrees.
 * @param {number} centerAz - Viewport center azimuth in degrees.
 * @param {number} fov - Field of view in degrees.
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @returns {(alt: number, az: number) => ScreenProjection} The projection for this camera.
 */
export function createAltAzProjector(
  centerAlt: number,
  centerAz: number,
  fov: number,
  width: number,
  height: number,
): (alt: number, az: number) => ScreenProjection {
  const scale = pixelsPerDegree(width, height, fov);
  const alt0Rad = (centerAlt * Math.PI) / 180.0;
  const sinAlt0 = Math.sin(alt0Rad);
  const cosAlt0 = Math.cos(alt0Rad);
  const centerX = width / 2;
  const centerY = height / 2;
  const radToDeg = 180.0 / Math.PI;
  const margin = 100;

  return (alt: number, az: number): ScreenProjection => {
    let deltaAzimuth = az - centerAz;
    if (deltaAzimuth > 180) deltaAzimuth -= 360;
    if (deltaAzimuth < -180) deltaAzimuth += 360;

    const altRad = (alt * Math.PI) / 180.0;
    const deltaAzimuthRad = (deltaAzimuth * Math.PI) / 180.0;
    const sinAlt = Math.sin(altRad);
    const cosAlt = Math.cos(altRad);
    const cosDeltaAzimuth = Math.cos(deltaAzimuthRad);

    // Angular separation cos(A) in Alt/Az space
    const cosA = sinAlt * sinAlt0 + cosAlt * cosAlt0 * cosDeltaAzimuth;

    // Stereographic projection formulas
    const denom = 1 + cosA;
    const x = centerX + scale * radToDeg * (2 * cosAlt * Math.sin(deltaAzimuthRad)) / denom;
    const y = centerY - scale * radToDeg * (2 * (sinAlt * cosAlt0 - cosAlt * sinAlt0 * cosDeltaAzimuth)) / denom;

    const inBounds = x >= -margin && x <= width + margin && y >= -margin && y <= height + margin;
    const visible = cosA > -0.1 && inBounds;
    return { x, y, visible };
  };
}

/**
 * Builds a function that projects directions given in the observer's own frame: how far each points
 * toward north, toward the east and straight up. It gives the same points as
 * {@link createAltAzProjector} with no trigonometry per point, so a point that was turned into a
 * direction once costs only a few multiplications on every later frame.
 *
 * @param {number} centerAlt - Viewport center altitude in degrees.
 * @param {number} centerAz - Viewport center azimuth in degrees.
 * @param {number} fov - Field of view in degrees.
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @returns {(north: number, east: number, up: number) => ScreenProjection} The projection for this camera.
 */
export function createHorizontalProjector(
  centerAlt: number,
  centerAz: number,
  fov: number,
  width: number,
  height: number,
): (north: number, east: number, up: number) => ScreenProjection {
  const unit = pixelsPerDegree(width, height, fov) * (180.0 / Math.PI);
  const alt0Rad = (centerAlt * Math.PI) / 180.0;
  const az0Rad = (centerAz * Math.PI) / 180.0;
  const sinAlt0 = Math.sin(alt0Rad);
  const cosAlt0 = Math.cos(alt0Rad);
  const sinAz0 = Math.sin(az0Rad);
  const cosAz0 = Math.cos(az0Rad);
  const centerX = width / 2;
  const centerY = height / 2;
  const margin = 100;

  return (north: number, east: number, up: number): ScreenProjection => {
    const ahead = north * cosAz0 + east * sinAz0;
    const right = east * cosAz0 - north * sinAz0;
    const cosA = up * sinAlt0 + ahead * cosAlt0;
    const denom = 1 + cosA;
    const x = centerX + (unit * 2 * right) / denom;
    const y = centerY - (unit * 2 * (up * cosAlt0 - ahead * sinAlt0)) / denom;
    const inBounds = x >= -margin && x <= width + margin && y >= -margin && y <= height + margin;
    return { x, y, visible: cosA > -0.1 && inBounds };
  };
}

/**
 * Builds a function that projects places fixed among the stars, given as unit vectors in the RA and
 * Dec axes (see `unitVectorFromRaDec`), for one camera and one sidereal time. It gives the same
 * points and altitudes as {@link getAltAz} followed by {@link projectAltAz}.
 *
 * @param {number} centerAlt - Viewport center altitude in degrees.
 * @param {number} centerAz - Viewport center azimuth in degrees.
 * @param {number} fov - Field of view in degrees.
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @param {number} lst - Local Sidereal Time in degrees.
 * @param {number} latitude - Observer latitude in degrees.
 * @returns {(direction: UnitVector) => ScreenProjection & { alt: number }} The projection.
 */
export function createSkyProjector(
  centerAlt: number,
  centerAz: number,
  fov: number,
  width: number,
  height: number,
  lst: number,
  latitude: number,
): (direction: UnitVector) => ScreenProjection & { alt: number } {
  const project = createHorizontalProjector(centerAlt, centerAz, fov, width, height);
  const lstRad = (lst * Math.PI) / 180.0;
  const latitudeRad = (latitude * Math.PI) / 180.0;
  const sinLst = Math.sin(lstRad);
  const cosLst = Math.cos(lstRad);
  const sinLatitude = Math.sin(latitudeRad);
  const cosLatitude = Math.cos(latitudeRad);
  const radToDeg = 180.0 / Math.PI;

  return ({ x, y, z }: UnitVector) => {
    // The parts of the direction toward the meridian and toward the east, after the sky's turn.
    const meridian = x * cosLst + y * sinLst;
    const east = y * cosLst - x * sinLst;
    const north = z * cosLatitude - meridian * sinLatitude;
    const up = z * sinLatitude + meridian * cosLatitude;
    const point = project(north, east, up) as ScreenProjection & { alt: number };
    point.alt = Math.asin(Math.max(-1, Math.min(1, up))) * radToDeg;
    return point;
  };
}

/**
 * Projects Alt/Az coordinates into 2D screen space using stereographic projection.
 *
 * @param {number} alt - Target altitude in degrees.
 * @param {number} az - Target azimuth in degrees.
 * @param {number} centerAlt - Viewport center altitude in degrees.
 * @param {number} centerAz - Viewport center azimuth in degrees.
 * @param {number} fov - Field of view in degrees.
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @returns {{ x: number; y: number; visible: boolean }} Screen coordinates and boundary visibility flag.
 */
export function projectAltAz(
  alt: number,
  az: number,
  centerAlt: number,
  centerAz: number,
  fov: number,
  width: number,
  height: number
): ScreenProjection {
  return createAltAzProjector(centerAlt, centerAz, fov, width, height)(alt, az);
}

/**
 * Finds the place in the sky under a point of the map: the reverse of {@link projectAltAz}.
 *
 * @param {{ x: number; y: number }} point - The point on the canvas, in pixels.
 * @param {number} centerAlt - Viewport center altitude in degrees.
 * @param {number} centerAz - Viewport center azimuth in degrees.
 * @param {number} fov - Field of view in degrees.
 * @param {number} width - Viewport canvas width in pixels.
 * @param {number} height - Viewport canvas height in pixels.
 * @returns {{ alt: number; az: number }} Altitude and azimuth (0 to 360) in degrees.
 */
export function unprojectAltAz(
  point: { x: number; y: number },
  centerAlt: number,
  centerAz: number,
  fov: number,
  width: number,
  height: number,
): { alt: number; az: number } {
  const radToDeg = 180.0 / Math.PI;
  const unit = pixelsPerDegree(width, height, fov) * radToDeg;
  const x = (point.x - width / 2) / unit;
  const y = (height / 2 - point.y) / unit;
  const radius = Math.hypot(x, y);
  if (radius === 0) return { alt: centerAlt, az: ((centerAz % 360) + 360) % 360 };
  const alt0Rad = centerAlt / radToDeg;
  const angle = 2 * Math.atan(radius / 2);
  const sinAlt = Math.cos(angle) * Math.sin(alt0Rad) + (y * Math.sin(angle) * Math.cos(alt0Rad)) / radius;
  const deltaAzimuth = Math.atan2(
    x * Math.sin(angle),
    radius * Math.cos(alt0Rad) * Math.cos(angle) - y * Math.sin(alt0Rad) * Math.sin(angle),
  );
  return {
    alt: Math.asin(Math.max(-1, Math.min(1, sinAlt))) * radToDeg,
    az: (((centerAz + deltaAzimuth * radToDeg) % 360) + 360) % 360,
  };
}
