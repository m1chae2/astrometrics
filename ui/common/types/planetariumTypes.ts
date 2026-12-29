/**
 * Planetarium Types
 *
 * TypeScript interfaces for the Planetarium view.
 * Separated from backendTypes.ts to prevent overwrites by the Python codegen script.
 */
import type { PlacedTarget, SkySource } from './backendTypes';

export type { PlanetariumCounts, DetectedFieldObject, DetectedFieldObjectsAnswer, CatalogSourcesResult, ObserverLocation, ConstellationLineSegment, StackSkyPicture } from './backendTypes';

/** An alignment that has a place on the sky. One whose plate solves all failed has none. */
export type PlacedAlignment = import('./backendTypes').Alignment & { mean_ra_deg: number; mean_dec_deg: number; initial_error_arcsec: number };

/**
 * A target to draw on the sky map: a library target, or a galaxy that a stack shows. Only its place
 * is always known.
 */
export type PlanetariumTarget = Pick<PlacedTarget, 'id' | 'ra' | 'dec'> & Partial<PlacedTarget>;

/**
 * PlanetariumSource Interface
 *
 * Defines a stellar library object positioned for the sky overlay.
 */
export interface PlanetariumSource extends Pick<SkySource, 'id' | 'ra' | 'dec' | 'name'>, Partial<Omit<SkySource, 'id' | 'ra' | 'dec' | 'name' | 'type'>> {
  /** The full type our own spectrum gave (such as "Be"), read for the info card; `spectralType` keeps the class letter. */
  measuredSpectralType?: string;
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
  /** How its time lies in the darkness, as the backend says; left out by an older backend. */
  observableKind?: import('../utils/observableText').ObservableKind;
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




/** The spectral lines of the Lines filter, in the order shown (the names the library accepts). */
export const SPECTRAL_LINE_NAMES: readonly string[] = [
  'H-alpha', 'H-beta', 'H-gamma', 'H-delta', 'Ca H&K', 'Mg b', 'Na D', 'G band (CH)',
];
