/**
 * @module overlayTypes
 * @fileoverview Shared types for the Planetarium overlay rendering pipeline.
 */

import { PlanetariumSource, PlanetariumTarget, ConstellationLineSegment, StackSkyPicture } from '../../common/types/planetariumTypes';
import type { FramingPanelCorners } from './FramingOverlay';
import { PolarAlignmentStatus, SunPlace, TrackingRiskMap } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';
import type { SkylineView } from '../hooks/useSkylineMap';
import type { SkyCap, UnitVector } from '../utils/viewCull';

/**
 * Interface representing the read-only projection, coordinates, and view configuration
 * context passed from the core renderer to each overlay.
 */
export interface ProjectionContext {
  width: number;
  height: number;
  fov: number;
  centerAz: number;
  centerAlt: number;
  /** Local Sidereal Time in degrees. */
  lst: number;
  observerLat: number;
  observerLon: number;
  selectedTargetId: string;
  sources: PlanetariumSource[];
  targets: PlanetariumTarget[];
  /**
   * The galaxies astrometry saw on the library's stacks, drawn as outlines with names when zoomed
   * in (the Galaxies chip is on). Empty or absent draws none.
   */
  detectedGalaxies?: PlanetariumTarget[];
  showStars: boolean;
  showFOV: boolean;
  showEnvironment: boolean;
  showGrid: boolean;
  showMyStars: boolean;
  /** Show bundled constellation stick-figure lines. */
  showConstellations: boolean;
  /** Full bundled set of constellation stick-figure line segments, pre-resolved to RA/Dec. */
  constellationLines: ConstellationLineSegment[];
  /** When true, the viewport is locked to follow a fixed RA/Dec coordinate. */
  trackingMode: boolean;
  projectCoords: (ra: number, dec: number) => { x: number; y: number; visible: boolean; alt: number };
  /**
   * Like projectCoords, for a star or target. It remembers the object's direction in the sky, so a
   * frame costs only a few multiplications per object. Overlays that draw many objects use this
   * (see {@link projectObject} in overlayShared). An object too far from the view to be on screen
   * comes back not visible, without being projected.
   */
  projectObject?: (object: { ra: number; dec: number }) => { x: number; y: number; visible: boolean; alt: number };
  /** Like projectCoords, for a place already turned into a direction (see `unitVectorFromRaDec`). */
  projectDirection?: (direction: UnitVector) => { x: number; y: number; visible: boolean; alt: number };
  /** Says whether any part of a round patch of sky, in RA and Dec axes, can be on screen. */
  isSkyPatchOnScreen?: (cap: SkyCap) => boolean;
  getAltAz: (ra: number, dec: number) => { alt: number; az: number };
  getRaDec: (alt: number, az: number) => { ra: number; dec: number };
  telescopeConnected?: boolean;
  telescopeRa?: number | null;
  telescopeDec?: number | null;
  showTelescope?: boolean;
  /** Show alignment pointing vectors and polar alignment overlay. */
  showAlignment?: boolean;
  /** Plate solves grouped by target, with tracking statistics from the library. */
  alignmentTargets?: PlacedAlignment[];
  /** Polar Alignment Assistant (PAA) status and coordinates. */
  polarAlignment?: PolarAlignmentStatus | null;
  /** Selected historical session identifier being reviewed. */
  selectedSessionId?: string | null;
  /** Sensor FOV width in degrees from active equipment configuration. */
  sensorFovWidthDeg?: number;
  /** Sensor FOV height in degrees from active equipment configuration. */
  sensorFovHeightDeg?: number;
  /** Show mount tracking mechanical risk heatmap. */
  showTrackingRisk?: boolean;
  /** The backend's tracking-risk grid over hour angle and declination. */
  trackingRisk?: TrackingRiskMap | null;
  /** Where the Sun stands around the shown time, a day apart. */
  sunPlaces?: SunPlace[];
  /** The shown moment (clock or planning time, moved by the time slider), in ms since 1970. */
  timeMs?: number;
  /** Show the site's keep-out zones (trees, houses). */
  showKeepOutZones?: boolean;
  /** The backend's sky map and the spots the skyline scan just decided. */
  skylineMap?: SkylineView | null;
  /** Framing panels to outline, as corners in RA and Dec degrees. */
  framingPanels?: FramingPanelCorners[];
  /** The Images layer: each target's stack picture and where it lies on the sky. */
  stackPictures?: StackPictureLayerInput;
  /**
   * True while the user is panning or zooming. The picture layer then draws a coarser mesh,
   * and draws full detail on the frame after the view stops.
   */
  viewInMotion?: boolean;
}

/** What the Images layer (StackPictureOverlay) draws from. */
export interface StackPictureLayerInput {
  /** Whether the layer is on. */
  show: boolean;
  /** Opacity of the pictures, from 0 to 1. */
  opacity: number;
  /** The placed pictures. */
  pictures: StackSkyPicture[];
  /** The loaded copy of a picture, or null while it loads (asking starts the load). */
  getDrawable: (picture: StackSkyPicture, full: boolean) => HTMLImageElement | HTMLCanvasElement | ImageBitmap | null;
}

/**
 * Common interface implemented by all drawing layers.
 */
export interface PlanetariumOverlay {
  id: string;
  name: string;
  /**
   * Renders this overlay layer onto the canvas.
   *
   * @param {CanvasRenderingContext2D} context - The 2D rendering context.
   * @param {ProjectionContext} projectionContext - Projection and visibility configuration.
   * @returns {void}
   */
  draw(context: CanvasRenderingContext2D, projectionContext: ProjectionContext): void;
  /** Says that this overlay is animating, so the map draws again on the next frame. */
  wantsAnotherFrame?(projectionContext: ProjectionContext): boolean;
}
