/**
 * @fileoverview Rule for when the sky map must draw again because the sky has turned.
 *
 * The map reads the clock on every animation frame, so the sky turns smoothly. Drawing is
 * the costly part, so the map draws again only when the turning since the last draw has
 * moved the sky by more than a small distance on screen. A wide view then idles, and a
 * tight view (0.1 degrees across) draws often enough to look smooth.
 */

/** How far (screen pixels) the sky may turn before the map draws again. Under a third of a pixel. */
export const SKY_MOTION_REDRAW_PIXELS = 0.25;

/** How fast the sky turns: 360.98564736629 degrees of sidereal time per 86400 seconds of clock time. */
export const SIDEREAL_DEGREES_PER_SECOND = 360.98564736629 / 86400;

/**
 * Tells how far the sky has turned between two sidereal times.
 *
 * @param {number} lst - Local sidereal time now, in degrees.
 * @param {number} lastDrawnLst - Local sidereal time at the last draw, in degrees.
 * @returns {number} The turn in degrees, from 0 to 180.
 */
export function skyTurnDegrees(lst: number, lastDrawnLst: number): number {
  const difference = Math.abs(lst - lastDrawnLst);
  return difference > 180 ? 360 - difference : difference;
}

/**
 * Tells whether the sky has turned enough since the last draw to be worth a new draw.
 *
 * @param {number} lst - Local sidereal time now, in degrees.
 * @param {number | null} lastDrawnLst - Local sidereal time at the last draw, or null if none yet.
 * @param {number} pixelsPerDegree - Screen pixels per degree at the current zoom.
 * @returns {boolean} True when the sky moved by more than SKY_MOTION_REDRAW_PIXELS.
 */
export function skyMovedEnoughToDraw(lst: number, lastDrawnLst: number | null, pixelsPerDegree: number): boolean {
  if (lastDrawnLst === null) return true;
  return skyTurnDegrees(lst, lastDrawnLst) * pixelsPerDegree > SKY_MOTION_REDRAW_PIXELS;
}

/**
 * How far above and below the horizon (degrees) the compass layer still draws something: its
 * letters sit 2.8 degrees above the horizon line, so 3 degrees covers them.
 */
export const COMPASS_BAND_DEGREES = 3;

/**
 * Tells whether anything fixed to the local horizon could be on screen. While the camera
 * follows a sky point, everything fixed to the stars stands still on screen. Only the layers
 * fixed to the local horizon (the ground, the compass letters and the below-horizon star cut)
 * still slide. So when the horizon is far outside the view, the map has nothing to redraw.
 *
 * The farthest point of the view from its center is its corner. The corner is about
 * hypot(width, height) / 2 pixels away, and one degree is `pixelsPerDegree` pixels. The
 * projection stretches angles a little, so this overestimates the corner's angle, which is
 * the safe side: the map may draw a little too often but never too seldom.
 *
 * @param {number} centerAlt - Camera altitude, in degrees.
 * @param {number} width - Canvas width, in pixels.
 * @param {number} height - Canvas height, in pixels.
 * @param {number} pixelsPerDegree - Screen pixels per degree at the current zoom.
 * @returns {boolean} True when the horizon band could reach the canvas.
 */
export function horizonCouldBeOnScreen(
  centerAlt: number,
  width: number,
  height: number,
  pixelsPerDegree: number,
): boolean {
  const cornerDegrees = Math.hypot(width, height) / 2 / pixelsPerDegree;
  // An unmeasured canvas (zero size) has no scale yet; assume the horizon may show.
  if (!Number.isFinite(cornerDegrees)) return true;
  return Math.abs(centerAlt) <= cornerDegrees + COMPASS_BAND_DEGREES;
}
