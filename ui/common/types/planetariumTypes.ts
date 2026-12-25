/**
 * Planetarium Types
 *
 * TypeScript interfaces for the Planetarium view.
 * Separated from backendTypes.ts to prevent overwrites by the Python codegen script.
 */

/** An alignment that has a place on the sky. One whose plate solves all failed has none. */
export type PlacedAlignment = import('./backendTypes').Alignment & { meanRaDeg: number; meanDecDeg: number; initialErrorArcsec: number };

/**
 * PlanetariumSource Interface
 *
 * Defines a stellar library object positioned for the sky overlay.
 */
export interface PlanetariumSource {
  id: string;
  ra: number;
  dec: number;
  name: string;
  spectralType?: string;
  /** The full type our own spectrum gave (such as "Be"), read for the info card; `spectralType` keeps the class letter. */
  measuredSpectralType?: string;
  magnitude?: number;
  /** The library's verdict that `magnitude` is a real catalog magnitude (not missing, 0 or instrumental). */
  hasCatalogMagnitude?: boolean;
  hasSpectra: boolean;
  hasPhotometry: boolean;
  type?: "star" | "target" | "alignment";
  altitude?: number;
  azimuth?: number;
  hourAngle?: number;
  flipRequired?: boolean;
  timeToFlipS?: number;
  riseTime?: string;
  setTime?: string;
  transitTime?: string;
  aboveHorizon?: boolean;
  /** When it next comes within the telescope's altitude limits (ISO), from the backend. */
  observableFrom?: string | null;
  /** When it next leaves them (ISO). */
  observableUntil?: string | null;
  /** True when it is above 0 degrees and the horizon zone at its azimuth. */
  clearOfHorizon?: boolean;
  /** The telescope's altitude limits, read only when both times are empty. */
  altitudeLimits?: import('../utils/observableText').AltitudeLimits | null;
  /** Online catalog driver that produced this source. Undefined for local library sources. */
  catalogSource?: 'deep_stars' | 'hipparcos';
  /** Associated alignment attempt metadata when type === 'alignment'. */
  alignmentAttempt?: import('./backendTypes').AlignmentAttempt;
  /** The library's per-target alignment session when type === 'alignment'. */
  alignmentSession?: PlacedAlignment;
  /**
   * The star color class to draw this star in ('O' to 'M', 'C', 'W', or 'none' for gray).
   * Set only on the stars shown in the "By spectral class" mode; other
   * stars have none and are drawn white.
   */
  colorClass?: string;
  /** Draw this star whatever the zoom (a star of a small chosen spectral class). */
  alwaysShow?: boolean;
}

/**
 * What `planetarium:get_counts` sends: the numbers on the Planetarium's count chips.
 *
 * Counts cover one target's stars when the request names a target, else the whole library.
 */
export interface PlanetariumCounts {
  /** Stars with photometry or a spectrum. */
  measured: number;
  /** Stars whose period or dip search found something. */
  variable: number;
  /** Emission-line stars. */
  emission: number;
  /** Distinct stars the image stacks detected (inside one target: the ones its stacks detected). */
  detectedStars: number;
  /** Distinct galaxies the image stacks show (inside one target: the ones its stacks show). */
  galaxies: number;
  /** Stars of each measured class, keyed by the letters O, B, A, F, G, K, M, C and W. */
  classes: Record<string, number>;
  /** Stars that show each spectral line, keyed by the line name such as "H-alpha". */
  lines: Record<string, number>;
}

/**
 * One galaxy, nebula or group of galaxies that an astrometry run saw on a library image stack,
 * listed once however many stacks show it (`planetarium:get_detected_field_objects`).
 */
export interface DetectedFieldObject {
  name: string;
  simbadId: string;
  /** A group is a set of galaxies; its `members` are named, not listed as objects of their own. */
  kind: 'galaxy' | 'nebula' | 'group';
  /** The catalog position, in degrees. */
  ra: number;
  dec: number;
  /** The catalog's full axes in arcminutes (the minor axis equals the major one when no shape is known). */
  majorAxisArcmin: number;
  minorAxisArcmin: number;
  /** The direction of the major axis in degrees east of north, or null when it could not be found. */
  positionAngleDeg: number | null;
  /** True when the catalog gave no shape, so the outline is a circle. */
  shapeAssumed: boolean;
  members: string[];
  /** The ids of the library targets whose image stacks show the object. */
  seenIn: string[];
}

/** What `planetarium:get_detected_field_objects` replies with. */
export interface DetectedFieldObjectsAnswer {
  objects: DetectedFieldObject[];
  /** Distinct galaxies, the members of groups included once each. */
  galaxyCount: number;
  groupCount: number;
  nebulaCount: number;
  /** Image stacks with no saved objects (their astrometry run came before the object search). */
  stacksWithoutObjects: Array<{ targetId: string; stack: string }>;
}

/** The spectral lines of the Lines filter, in the order shown (the names the library accepts). */
export const SPECTRAL_LINE_NAMES: readonly string[] = [
  'H-alpha', 'H-beta', 'H-gamma', 'H-delta', 'Ca H&K', 'Mg b', 'Na D', 'G band (CH)',
];

/**
 * What `planetarium:get_catalog_sources` replies with.
 *
 * `starsTruncated` is true when a catalog driver cut its answer short (the Gaia driver stops at
 * 20,000 stars), so fainter stars inside the circle are missing. A cut answer must not be reused
 * for a different view, because a fresh query for that view would return stars this one lacks.
 * An answer with failedCatalogs is missing the stars of those catalogs, so it is shown but not kept.
 */
export interface CatalogSourcesResult {
  sources: PlanetariumSource[];
  starsTruncated: boolean;
  /** Names of the catalog drivers that could not answer; empty when all did. */
  failedCatalogs: string[];
}

/**
 * PlanetariumTarget Interface
 *
 * Defines a target with an associated stacked FITS image for sky projection.
 */
export interface PlanetariumTarget {
  id: string;
  commonName?: string;
  ra: number;
  dec: number;
  /** The object's length in arcminutes, from the catalog of its shape, else SIMBAD's; null or absent when unknown. */
  majorAxisArcmin?: number | null;
  /**
   * The object's width in arcminutes. It comes with `positionAngleDeg`, and with both the map
   * draws the object's ellipse. Absent for an object to draw as a circle.
   */
  minorAxisArcmin?: number | null;
  /** The direction of the major axis, in degrees from north toward east (see `minorAxisArcmin`). */
  positionAngleDeg?: number | null;
}

/**
 * ObserverLocation Interface
 *
 * Defines geographical observer coordinates needed for dynamic horizon overlays.
 */
export interface ObserverLocation {
  latitude: number;
  longitude: number;
  elevation: number;
}

/**
 * ConstellationLineSegment Interface
 *
 * A single stick-figure line segment between two stars in a constellation,
 * pre-resolved to RA/Dec by the backend's bundled constellation line data.
 */
export interface ConstellationLineSegment {
  constellation: string;
  ra1: number;
  dec1: number;
  ra2: number;
  dec2: number;
}

/**
 * One target's stack picture and where it lies on the sky, as
 * `planetarium:get_stack_pictures` sends it.
 *
 * `grid` holds `gridSize` x `gridSize` `[ra, dec]` pairs in degrees, row by
 * row from the picture's top-left corner to its bottom-right corner (pixel
 * edges), so grid point (row i, column j) is picture point
 * (j / (gridSize - 1) * width, i / (gridSize - 1) * height).
 */
export interface StackSkyPicture {
  targetId: string;
  /** The picture file on the backend's computer; load it with `resolveImageSrc`. */
  picturePath: string;
  /** Changes when the picture file is remade (it keeps its name); empty when unknown. */
  pictureVersion?: string;
  /** The picture's size in pixels. */
  width: number;
  height: number;
  /** Points along each side of the grid, edges included. */
  gridSize: number;
  grid: [number, number][];
}
