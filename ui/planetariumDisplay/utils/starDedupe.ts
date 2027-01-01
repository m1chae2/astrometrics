/**
 * @module starDedupe
 * @fileoverview Draws each star once: removes a bright-star or deep-catalog star when one of
 * the user's own library stars lies on top of it, and a deep-catalog star that is one of the
 * bright stars.
 *
 * The same real star can come from the library and from a catalog (Hipparcos or Gaia). Both
 * would be drawn, one on the other. Only the library star is kept, so a click opens the
 * library star. Of the two catalogs, the bright star is kept.
 */

import { PlanetariumSource } from '../../common/types/planetariumTypes';

/**
 * How close, in arcseconds, a catalog star must lie to a library star to count as the same
 * star. Positions of the same star in two catalogs differ by well under an arcsecond at the
 * same epoch, and by a second or two when proper motion has moved one of them (a fast star
 * such as Barnard's Star moves about 10 arcseconds a year, so it can still be drawn twice).
 * 2 arcseconds is far smaller than a drawn dot (at the widest zoom 1 pixel is about 5 arcminutes)
 * and far smaller than the typical gap between two real stars, so it removes true duplicates
 * and almost nothing else.
 */
export const LIBRARY_STAR_MATCH_RADIUS_ARCSEC = 2;

/** Arcseconds in one degree. */
const ARCSECONDS_PER_DEGREE = 3600;

/**
 * Size of a search cell, in arcseconds. Larger than the match radius, so a star's match can
 * only be in its own cell or the cells next to it.
 */
const CELL_ARCSEC = 10;

/**
 * Whether a source is one of the user's own library stars: a star with no catalog driver.
 *
 * @param {PlanetariumSource} source The source.
 * @returns {boolean} True for a library star.
 */
function isLibraryStar(source: PlanetariumSource): boolean {
  return source.type === 'star' && !source.catalog_source && !(source.ra === 0 && source.dec === 0);
}

/**
 * How many cells fit around the sky at a declination band, so cells keep about the same width
 * on the sky near the poles.
 *
 * @param {number} bandIndex The declination band's index.
 * @returns {number} The number of cells in the band.
 */
function cellsInBand(bandIndex: number): number {
  const bandCenterDeg = (bandIndex + 0.5) * (CELL_ARCSEC / ARCSECONDS_PER_DEGREE);
  const cosine = Math.cos((bandCenterDeg * Math.PI) / 180);
  return Math.max(1, Math.floor((360 * cosine * ARCSECONDS_PER_DEGREE) / CELL_ARCSEC));
}

/**
 * The cell of a position: its declination band and its place in the band.
 *
 * @param {number} ra Right ascension in degrees.
 * @param {number} bandIndex The declination band's index.
 * @returns {number} The cell number within the band, from 0.
 */
function cellInBand(ra: number, bandIndex: number): number {
  const count = cellsInBand(bandIndex);
  const wrapped = ((ra % 360) + 360) % 360;
  return Math.min(count - 1, Math.floor((wrapped / 360) * count));
}

/**
 * Angular distance in arcseconds between two nearby positions (flat-sky approximation, exact
 * enough at a few arcseconds).
 *
 * @param {PlanetariumSource} first One position.
 * @param {PlanetariumSource} second The other position.
 * @returns {number} The distance in arcseconds.
 */
function separationArcsec(first: PlanetariumSource, second: PlanetariumSource): number {
  let deltaRa = Math.abs(first.ra - second.ra);
  if (deltaRa > 180) deltaRa = 360 - deltaRa;
  const meanDec = ((first.dec + second.dec) / 2) * (Math.PI / 180);
  const eastWest = deltaRa * Math.cos(meanDec);
  const northSouth = first.dec - second.dec;
  return Math.hypot(eastWest, northSouth) * ARCSECONDS_PER_DEGREE;
}

/** The library stars that each catalog star of a list lies on. */
export type LibraryTwins = ReadonlyMap<PlanetariumSource, PlanetariumSource[]>;

/** The answer for each list already searched, at the usual match radius. */
const twinsByList = new WeakMap<PlanetariumSource[], LibraryTwins>();

/**
 * Finds, for each catalog star (Hipparcos or deep catalog), the library stars within the match
 * radius. The search is done once for a list; the sky map asks on every frame.
 *
 * @param {PlanetariumSource[]} sources The merged sources of the view.
 * @param {number} [matchRadiusArcsec] The match radius; defaults to LIBRARY_STAR_MATCH_RADIUS_ARCSEC.
 * @returns {LibraryTwins} The catalog stars that lie on a library star, each with those stars.
 */
export function findLibraryTwins(
  sources: PlanetariumSource[],
  matchRadiusArcsec: number = LIBRARY_STAR_MATCH_RADIUS_ARCSEC,
): LibraryTwins {
  const isUsualRadius = matchRadiusArcsec === LIBRARY_STAR_MATCH_RADIUS_ARCSEC;
  const known = isUsualRadius ? twinsByList.get(sources) : undefined;
  if (known) return known;
  const twins = new Map<PlanetariumSource, PlanetariumSource[]>();
  if (isUsualRadius) twinsByList.set(sources, twins);

  const cells = new Map<string, PlanetariumSource[]>();
  for (const source of sources) {
    if (!isLibraryStar(source)) continue;
    const band = Math.floor((source.dec * ARCSECONDS_PER_DEGREE) / CELL_ARCSEC);
    const key = `${band}:${cellInBand(source.ra, band)}`;
    const cell = cells.get(key);
    if (cell) cell.push(source);
    else cells.set(key, [source]);
  }
  if (cells.size === 0) return twins;

  for (const star of sources) {
    if (!(star.type === 'star' && star.catalog_source)) continue;
    const band = Math.floor((star.dec * ARCSECONDS_PER_DEGREE) / CELL_ARCSEC);
    const found: PlanetariumSource[] = [];
    for (let neighborBand = band - 1; neighborBand <= band + 1; neighborBand += 1) {
      const count = cellsInBand(neighborBand);
      const home = cellInBand(star.ra, neighborBand);
      for (let step = -1; step <= 1; step += 1) {
        const cell = cells.get(`${neighborBand}:${(((home + step) % count) + count) % count}`);
        if (cell) found.push(...cell.filter((candidate) => separationArcsec(star, candidate) <= matchRadiusArcsec));
      }
    }
    if (found.length > 0) twins.set(star, found);
  }
  return twins;
}

/**
 * Removes every catalog star (Hipparcos or deep catalog) that lies within
 * LIBRARY_STAR_MATCH_RADIUS_ARCSEC of a library star. Targets and library stars are kept.
 *
 * @param {PlanetariumSource[]} sources The merged sources of the view.
 * @param {number} [matchRadiusArcsec] The match radius; defaults to LIBRARY_STAR_MATCH_RADIUS_ARCSEC.
 * @returns {PlanetariumSource[]} The same array when nothing was removed, else a shorter one.
 */
export function dropCatalogStarsOnLibraryStars(
  sources: PlanetariumSource[],
  matchRadiusArcsec: number = LIBRARY_STAR_MATCH_RADIUS_ARCSEC,
): PlanetariumSource[] {
  const twins = findLibraryTwins(sources, matchRadiusArcsec);
  if (twins.size === 0) return sources;
  const kept = sources.filter((source) => !twins.has(source));
  return kept.length === sources.length ? sources : kept;
}

/**
 * How close, in arcseconds, a deep-catalog star must lie to a bright star to count as the same
 * star. The bright catalog gives positions for the year 1991 and Gaia for 2016, so a star has
 * moved between them. Measured on 2026-12-31 on 342 of the bright stars the map draws: of the 301
 * with a Gaia star, 285 lie within 10 arcseconds of it and 300 within 60.
 */
export const BRIGHT_STAR_MATCH_RADIUS_ARCSEC = 60;

/**
 * How far apart, in magnitudes, the two catalogs may put one star. They measure in different
 * colors, so a red star differs most: by up to 2.1 in the same measurement. A much fainter
 * neighbor of a bright star is a different star and stays.
 */
export const BRIGHT_STAR_MATCH_MAGNITUDE = 2.5;

/**
 * Removes the deep-catalog stars that are bright stars, so each is drawn once. Each bright star
 * takes away at most one deep-catalog star: the deep-catalog stars are matched brightest first,
 * each to the nearest bright star not yet matched, so the fainter star of a close pair stays.
 *
 * @param {PlanetariumSource[]} deepStars The stars of the deep catalog.
 * @param {PlanetariumSource[]} brightStars The stars of the bright catalog.
 * @returns {PlanetariumSource[]} The same array when nothing was removed, else a shorter one.
 */
export function dropDeepStarsOnBrightStars(
  deepStars: PlanetariumSource[],
  brightStars: PlanetariumSource[],
): PlanetariumSource[] {
  const magnitudeOf = (source: PlanetariumSource): number => source.magnitude ?? Infinity;
  const faintestBright = brightStars.reduce((faintest, star) => Math.max(faintest, star.magnitude ?? faintest), -Infinity);
  // Only a few of the thousands of deep stars are bright enough to be one of the bright stars.
  const candidates = deepStars
    .filter((star) => magnitudeOf(star) <= faintestBright + BRIGHT_STAR_MATCH_MAGNITUDE)
    .sort((first, second) => magnitudeOf(first) - magnitudeOf(second));
  const matched = new Set<PlanetariumSource>();
  const twins = new Set<PlanetariumSource>();
  const radiusDeg = BRIGHT_STAR_MATCH_RADIUS_ARCSEC / ARCSECONDS_PER_DEGREE;
  for (const candidate of candidates) {
    let nearest: PlanetariumSource | null = null;
    let nearestArcsec = BRIGHT_STAR_MATCH_RADIUS_ARCSEC;
    for (const bright of brightStars) {
      if (Math.abs(bright.dec - candidate.dec) > radiusDeg || matched.has(bright)) continue;
      if (Math.abs(magnitudeOf(bright) - magnitudeOf(candidate)) > BRIGHT_STAR_MATCH_MAGNITUDE) continue;
      const separation = separationArcsec(candidate, bright);
      if (separation > nearestArcsec) continue;
      nearest = bright;
      nearestArcsec = separation;
    }
    if (!nearest) continue;
    matched.add(nearest);
    twins.add(candidate);
  }
  return twins.size === 0 ? deepStars : deepStars.filter((star) => !twins.has(star));
}
