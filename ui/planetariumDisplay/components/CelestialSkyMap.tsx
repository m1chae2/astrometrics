/**
 * @module CelestialSkyMap
 * @fileoverview Celestial viewport map rendering on HTML5 Canvas.
 *
 * Renders stars, coordinates, and overlays using requestAnimationFrame at a fixed rate,
 * decoupling UI math and high-frequency pointer interactions from React re-renders.
 */

import React, { useRef, useEffect, useState, useMemo, useCallback } from 'react';
import { PlanetariumSource, PlanetariumTarget, ObserverLocation, ConstellationLineSegment } from '../../common/types/planetariumTypes';
import { getAltAz, getRaDec, createAltAzProjector, pixelsPerDegree, unprojectAltAz } from '../utils/projectionMath';
import { AltAzCache } from '../utils/altAzCache';
import { UnitVectorCache, unitVectorFromRaDec, viewCullCosine } from '../utils/viewCull';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import { safeParse } from '../utils/coordinateUtils';
import { calculateLST } from '../utils/siderealTime';
import { findNearestSource } from '../utils/hitTesting';
import { useTelescopeStatus } from '../../common/hooks/useTelescopeStatus';
import { emitToast } from '../../common/utils/emitToast';
import type { PlanetariumOverlay, ProjectionContext } from '../layers/overlayTypes';
import { BackgroundOverlay } from '../layers/BackgroundOverlay';
import { StarOverlay } from '../layers/StarOverlay';
import { StarSelectionOverlay } from '../layers/StarSelectionOverlay';
import { TargetOverlay } from '../layers/TargetOverlay';
import { EnvironmentOverlay } from '../layers/EnvironmentOverlay';
import { KeepOutZonesOverlay } from '../layers/KeepOutZonesOverlay';
import { SunOverlay } from '../layers/SunOverlay';
import { GridOverlay } from '../layers/GridOverlay';
import { FovOverlay } from '../layers/FovOverlay';
import { TelescopeOverlay } from '../layers/TelescopeOverlay';
import { CompassOverlay } from '../layers/CompassOverlay';
import { ConstellationOverlay } from '../layers/ConstellationOverlay';
import { AlignmentOverlay } from '../layers/AlignmentOverlay';
import { TrackingRiskOverlay } from '../layers/TrackingRiskOverlay';
import { FramingOverlay, FramingPanelCorners } from '../layers/FramingOverlay';
import { StackPictureOverlay } from '../layers/StackPictureOverlay';
import type { StackPictureLayerInput } from '../layers/overlayTypes';
import { StarFieldRenderer } from '../webgl/StarFieldRenderer';
import { perfEnd, perfStart } from '../utils/perfMarks';
import { useTimeController } from '../hooks/useTimeController';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { useSkyMapInput } from '../hooks/useSkyMapInput';
import { skyMovedEnoughToDraw, horizonCouldBeOnScreen, SKY_MOTION_REDRAW_PIXELS, SIDEREAL_DEGREES_PER_SECOND } from '../utils/skyMotion';
import { easePanStep, azimuthGapDegrees, normalizeAzimuth } from '../utils/panEasing';
import { trackingCameraStep, isLockedOn, TrackingState } from '../utils/trackingView';
import { FovNotifyGate, easeFovTowardTarget } from '../utils/zoomEasing';
import { Button } from '../../common/components/Button';
import { Slider } from '../../common/components/Slider';
import { StatusChip } from '../../common/components/StatusChip';

/** With no site the sky is drawn as from the north pole at sidereal time zero, in degrees. */
const NO_SITE_LATITUDE = 90;
const NO_SITE_SIDEREAL_TIME = 0;

/**
 * Props for CelestialSkyMap.
 */
interface Props {
  /** Initial viewport center; null defaults to Az=0°, Alt=0° (North horizon). */
  center: { ra: number; dec: number } | null;
  /** Star sources to render in the StarOverlay. */
  sources: PlanetariumSource[];
  /** Target objects to render reticle bounds and FITS images for. */
  targets: PlanetariumTarget[];
  /** Galaxies astrometry saw on the library's stacks, outlined and named when zoomed in; none when absent. */
  detectedGalaxies?: PlanetariumTarget[];
  /** Observer geographic position for coordinate transforms. */
  location: ObserverLocation | null;
  /** Show star catalog overlay. */
  showStars: boolean;
  /** Show sensor FOV outline overlay. */
  showFOV: boolean;
  /** Show horizon and ground environment overlay. */
  showEnvironment: boolean;
  /** Show RA/Dec coordinate grid overlay. */
  showGrid: boolean;
  /** Show library (cataloged) objects. */
  showMyStars: boolean;
  /** Show bundled constellation stick-figure lines. */
  showConstellations: boolean;
  /** Full bundled set of constellation stick-figure line segments, pre-resolved to RA/Dec. */
  constellationLines: ConstellationLineSegment[];
  /** Show telescope pointing crosshair overlay. */
  showTelescope: boolean;
  /** Show telescope alignment pointing vectors and polar alignment overlay. */
  showAlignment?: boolean;
  /** Show mount tracking mechanical risk heatmap overlay. */
  showTrackingRisk?: boolean;
  /** Where the Sun stands around the shown time, a day apart; no Sun is drawn when absent. */
  sunPlaces?: import('../../common/types/backendTypes').SunPlace[];
  /** Show the site's keep-out zones. */
  showKeepOutZones?: boolean;
  /** The backend's sky map: blocked, thin and unknown cells, and the skyline scan. */
  skylineMap?: import('../hooks/useSkylineMap').SkylineView | null;
  /** Plate solves grouped by target (from the library) to project onto the celestial sphere. */
  alignmentTargets?: import('../../common/types/planetariumTypes').PlacedAlignment[];
  /** The backend's tracking-risk grid over hour angle and declination. */
  trackingRisk?: import('../../common/types/backendTypes').TrackingRiskMap | null;
  /** Polar Alignment Assistant (PAA) status and coordinates. */
  polarAlignment?: import('../../common/types/backendTypes').PolarAlignmentStatus | null;
  /** Selected historical session identifier being reviewed. */
  selectedSessionId?: string | null;
  /** Active simulation date (from Date & Time modal or simulation clock). */
  simulationDate?: Date;
  /** Current field of view in degrees. */
  fov: number;
  /** Callback invoked when the user scrolls to change FOV. */
  onFOVChange: (fov: number) => void;
  /** Callback invoked when a source is clicked or deselected. */
  onSelectSource: (source: PlanetariumSource | null) => void;
  /** Callback invoked on right-click over a source, with canvas-local position. */
  onRightClickSource: (source: PlanetariumSource, pos: { x: number; y: number }) => void;
  /** ID of the currently selected target for crosshair rendering. */
  selectedTargetId: string;
  /**
   * Counter bumped only when the user explicitly picks a target from the
   * target list (never for a canvas click). Selecting a source directly on
   * the sky map should select it without moving the camera; only a change to
   * this counter triggers the one-time slew to the newly selected object.
   */
  slewRequestId: number;
  /**
   * Whether the slew that a change to `slewRequestId` starts should also turn
   * on tracking, so the map keeps the picked object centered as the sky turns.
   * Read only when `slewRequestId` changes.
   */
  trackOnSlew?: boolean;
  /** Counter bumped by "Find telescope"; a change moves the view to where the telescope points. */
  telescopeCenterRequestId?: number;
  /** Callback invoked (throttled) when the viewport center changes during pan. */
  onCenterChange: (ra: number, dec: number) => void;
  /** Sensor FOV width in degrees from the active equipment configuration. */
  sensorFovWidthDeg?: number;
  /** Sensor FOV height in degrees from the active equipment configuration. */
  sensorFovHeightDeg?: number;
  /** Framing panels to outline, as corners in RA and Dec degrees. */
  framingPanels?: FramingPanelCorners[];
  /** The Images layer: the stack pictures to lay on the sky (see StackPictureOverlay). */
  stackPictures?: StackPictureLayerInput;
  /** Goes up when a stack picture finishes loading, so the map draws again. */
  stackPicturesVersion?: number;
}

/**
 * The parent hears about the view center at most this often (milliseconds) while the camera moves,
 * and once more when it stops. The parent only uses the center to decide when to ask for new
 * catalog stars (after the view moves 15 percent of its width), so 5 times a second keeps the
 * stars arriving about as fast as a person pans, without a React update on every frame.
 */
const CENTER_NOTIFY_INTERVAL_MS = 200;

/**
 * While nothing on screen is changing, the render loop sleeps on a timer. The timer does a few
 * cheap checks itself (has the sky turned enough, is anything still easing) and asks for an
 * animation frame only when a draw is due, so a still map causes no frames, no layout reads and
 * no compositor work. Mouse and key events, new props and a canvas resize wake it at once.
 *
 * The wait is how long the sky needs to turn SKY_MOTION_REDRAW_PIXELS at the current zoom, but
 * never less than IDLE_WAIT_MIN_MS and never more than IDLE_WAIT_MAX_MS.
 *
 * The lower bound is one tenth of a second. A shorter wait is a view where the sky turns a
 * quarter pixel in under 100 ms (about 1.5 degrees across or tighter), and that view keeps
 * drawing every animation frame so the drift stays smooth.
 *
 * The upper bound is one second. Nothing the map shows needs a faster clock than that, and a
 * wide view or a view held by tracking would otherwise sleep for many seconds, which would
 * delay changes that arrive without an event (such as a hand-off that only changes refs).
 */
const IDLE_WAIT_MIN_MS = 100;
const IDLE_WAIT_MAX_MS = 1000;

/** What projectObject returns for an object too far from the view to be drawn. */
const OFF_SCREEN = Object.freeze({ x: Number.NaN, y: Number.NaN, visible: false, alt: Number.NaN });

/** The speeds the time controller offers for the accelerated sky rotation. */
const TIME_SPEED_OPTIONS = [1, 5, 25, 100, 1000].map((speed) => ({ id: String(speed), label: `${speed}x` }));

// The sky may turn SKY_MOTION_REDRAW_PIXELS on screen before the map draws again (utils/skyMotion.ts).
// A wide view idles; a tight view draws often enough for smooth motion. Time playback draws every frame.

/**
 * High-performance celestial sky map rendered on HTML5 Canvas.
 *
 * Uses a requestAnimationFrame loop with linear damping for smooth coordinate panning,
 * decoupling overlay rendering from React's reconciler. Refs hold truth for all
 * high-frequency state (viewport center, LST, telescope coords) to avoid re-renders.
 *
 * @func CelestialSkyMap
 * @param {Props} props - Component props.
 * @returns {React.ReactElement} The canvas container with time controller.
 */
export const CelestialSkyMap: React.FC<Props> = ({
  center,
  sources,
  targets,
  detectedGalaxies,
  location,
  showStars,
  showFOV,
  showEnvironment,
  showGrid,
  showMyStars,
  showConstellations,
  constellationLines,
  showTelescope,
  showAlignment = true,
  showTrackingRisk = false,
  showKeepOutZones = false,
  skylineMap,
  sunPlaces,
  alignmentTargets,
  trackingRisk,
  polarAlignment,
  selectedSessionId,
  simulationDate,
  fov,
  onFOVChange,
  onSelectSource,
  onRightClickSource,
  selectedTargetId,
  slewRequestId,
  trackOnSlew = false,
  telescopeCenterRequestId = 0,
  onCenterChange,
  sensorFovWidthDeg,
  sensorFovHeightDeg,
  framingPanels,
  stackPictures,
  stackPicturesVersion = 0,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const starCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  // Keep a ref to the active simulation date. It is undefined in live mode,
  // where the render loop reads the system clock itself each frame, so no
  // React state has to tick once a second just to move the sky.
  const simulationDateRef = useRef<Date | undefined>(simulationDate);
  useEffect(() => {
    simulationDateRef.current = simulationDate;
  }, [simulationDate]);

  // WebGL star-field renderer: draws the (potentially thousands of) star
  // points on its own canvas via instanced point sprites, instead of
  // StarOverlay's per-star context.arc()+fill() calls. Falls back to the
  // original 2D StarOverlay if WebGL2 is unavailable (see the mount effect
  // below). 'pending' briefly precedes both outcomes on first mount.
  const starFieldRendererRef = useRef<StarFieldRenderer | null>(null);
  const [starRenderMode, setStarRenderMode] = useState<'pending' | 'webgl' | 'fallback'>('pending');

  useEffect(() => {
    const starCanvas = starCanvasRef.current;
    if (!starCanvas) return;
    try {
      starFieldRendererRef.current = new StarFieldRenderer(starCanvas);
      setStarRenderMode('webgl');
    } catch (error) {
      console.warn('WebGL2 star field renderer unavailable; falling back to 2D star rendering.', error);
      // A one-time, mount-only check (empty deps below) — safe to surface to
      // the user, unlike the per-frame render errors further down this file,
      // which would spam a toast on every animation frame if reported the same way.
      emitToast(
        'WebGL2 unavailable — using slower 2D star rendering.',
        'warning',
        'planetarium-renderer'
      );
      starFieldRendererRef.current = null;
      setStarRenderMode('fallback');
    }
    return () => {
      starFieldRendererRef.current?.dispose();
      starFieldRendererRef.current = null;
    };
  }, []);

  // Instantiated overlays. The star layer is StarOverlay (draws dots + selection
  // reticle on the 2D canvas) until we know whether WebGL2 is available, then
  // becomes either StarSelectionOverlay (reticle only; StarFieldRenderer owns the
  // dots on its own canvas) or stays StarOverlay as the WebGL2-unavailable fallback.
  const overlays = useMemo(() => [
    new BackgroundOverlay(),
    new TrackingRiskOverlay(),
    // The grid goes under the stack pictures, so a picture hides the lines it covers; the
    // constellation lines, markers, labels and stars stay above the pictures.
    new GridOverlay(),
    new StackPictureOverlay(),
    new ConstellationOverlay(),
    new CompassOverlay(),
    new TargetOverlay(),
    new AlignmentOverlay(),
    starRenderMode === 'webgl' ? new StarSelectionOverlay() : new StarOverlay(),
    new FovOverlay(),
    new FramingOverlay(),
    // Trees and houses stand in front of the sky, the Sun included; the telescope marker stays
    // readable over them.
    new SunOverlay(),
    new KeepOutZonesOverlay(),
    new TelescopeOverlay(),
    new EnvironmentOverlay()
  ], [starRenderMode]);

  // Projection state refs to bypass React state re-renders during high-frequency cycles
  const centerAzRef = useRef<number>(0.0);
  const centerAltRef = useRef<number>(0.0);
  const targetAzRef = useRef<number>(0.0);
  const targetAltRef = useRef<number>(0.0);

  const localFOVRef = useRef<number>(fov);
  // Where the wheel and keys want the FOV to end up; the render loop eases localFOVRef toward it.
  const targetFovRef = useRef<number>(fov);
  const fovNotifyGateRef = useRef<FovNotifyGate>(new FovNotifyGate(fov));
  const currentLSTRef = useRef<number>(0.0);
  // The sidereal time the sky is drawn at. It moves forward only when the sky has turned enough
  // to show (see utils/skyMotion.ts), so a pan or zoom reuses the same time and the remembered
  // altitudes and azimuths. Clicks use it too, so they hit what is drawn.
  const skyLstRef = useRef<number | null>(null);
  const altAzCacheRef = useRef<AltAzCache>(new AltAzCache());
  const unitVectorCacheRef = useRef<UnitVectorCache>(new UnitVectorCache());
  // True when the last drawn frame was drawn while panning or zooming (with the coarse picture
  // mesh), so one more frame is drawn at full detail once the view stops.
  const lastDrawnInMotionRef = useRef<boolean>(false);
  // Set by the canvas's ResizeObserver; the loop clears it when it next reads the size.
  const canvasResizedRef = useRef<boolean>(false);
  // Wakes the sleeping render loop; set by the loop effect. Called when a prop-driven effect
  // changes the camera refs, since no mouse or key event comes with that.
  const wakeLoopRef = useRef<(() => void) | null>(null);
  const sensorFovWidthDegRef = useRef<number | undefined>(sensorFovWidthDeg);
  const sensorFovHeightDegRef = useRef<number | undefined>(sensorFovHeightDeg);

  // Tracks whether the render loop needs to redraw, so an idle, unchanged
  // view doesn't repaint every star/overlay from scratch on every rAF tick.
  // overlayInputsChangedRef is set whenever any overlay-relevant prop
  // changes (see the render-loop effect's dependency array); the camera
  // state (az/alt/fov/LST/canvas size) is compared directly against what
  // was last actually drawn.
  const overlayInputsChangedRef = useRef<boolean>(true);
  const lastDrawnFrameStateRef = useRef<{
    centerAz: number;
    centerAlt: number;
    fov: number;
    lst: number;
    canvasWidth: number;
    canvasHeight: number;
  } | null>(null);

  // Hook for live telescope status
  const { telemetry, telescopeConnection } = useTelescopeStatus();
  const telescopeRaRef = useRef<number | null>(null);
  const telescopeDecRef = useRef<number | null>(null);
  const telescopeConnectedRef = useRef<boolean>(false);

  // A status redraws the sky only when the marker moved, so an idle telescope costs nothing.
  useEffect(() => {
    const isKnown = !!telescopeConnection && telemetry.ra !== '-' && telemetry.dec !== '-';
    const ra = isKnown ? safeParse(telemetry.ra, true) : null;
    const dec = isKnown ? safeParse(telemetry.dec, false) : null;
    if (
      telescopeConnectedRef.current === !!telescopeConnection &&
      telescopeRaRef.current === ra && telescopeDecRef.current === dec
    ) return;
    telescopeConnectedRef.current = !!telescopeConnection;
    telescopeRaRef.current = ra;
    telescopeDecRef.current = dec;
    overlayInputsChangedRef.current = true;
    wakeLoopRef.current?.();
  }, [telemetry.ra, telemetry.dec, telescopeConnection]);

  // Time & LST state
  const {
    timeOffsetMinutes, setTimeOffsetMinutes, timeOffsetMinutesRef,
    isTimePlaying, setIsTimePlaying, timeSpeed, setTimeSpeed, getOffsetMinutesAt,
  } = useTimeController();
  const [trackingMode, setTrackingMode] = useState<boolean>(false);
  const trackedCoords = useRef<{ ra: number; dec: number } | null>(null);
  // Remembers whether the camera is locked on the tracked point (utils/trackingView.ts).
  const trackingStateRef = useRef<TrackingState>({ lockedAnchor: null });

  // Sync tracked coordinates when center RA/Dec is set by parent
  useEffect(() => {
    if (center) {
      trackedCoords.current = { ra: safeParse(center.ra), dec: safeParse(center.dec) };
      wakeLoopRef.current?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the object is new on each render
  }, [center?.ra, center?.dec]);

  // With no site there is no horizon and no local sky. The map is then drawn as from the pole with the
  // clock stopped, which shows the sky by its own coordinates: every layer that needs a site is left out.
  const hasSite = !!location;
  const observerLat = location ? safeParse(location.latitude) : NO_SITE_LATITUDE;
  const observerLon = location ? safeParse(location.longitude) : 0;

  const currentLST = hasSite
    ? calculateLST(simulationDate || new Date(), timeOffsetMinutes, observerLon)
    : NO_SITE_SIDEREAL_TIME;

  // Kept in sync so the 't' keydown handler (subscribed once) can read the
  // latest selection without recreating the window listener on every change.
  const selectedTargetIdRef = useRef<string>(selectedTargetId);
  useEffect(() => {
    selectedTargetIdRef.current = selectedTargetId;
  }, [selectedTargetId]);

  // Keyboard listener to toggle tracking mode on 't' keypress.
  // Engaging tracking requires a star or target to already be selected.
  // A canvas click only selects; a list pick turns tracking on only when the
  // parent asks for it (`trackOnSlew`).
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === 't') {
        const active = document.activeElement;
        if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA')) {
          return;
        }
        setTrackingMode(prev => {
          if (prev) return false;
          return !!selectedTargetIdRef.current && !!trackedCoords.current;
        });
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  // Keep LST ref in sync
  useEffect(() => {
    currentLSTRef.current = currentLST;
  }, [currentLST]);


  // Initial camera orientation. Slews to the pre-selected object (if any) so a
  // restored session opens looking at it, but never auto-engages continuous
  // tracking: a restored session leaves it off until the 't' key or a list pick.
  const hasInitializedZenith = useRef<boolean>(false);
  useEffect(() => {
    if (!hasInitializedZenith.current && currentLST !== undefined) {
      if (center && selectedTargetId) {
        const targetRA = safeParse(center.ra);
        const targetDec = safeParse(center.dec);
        const targetAltAz = getAltAz(targetRA, targetDec, currentLST, observerLat);
        centerAzRef.current = targetAltAz.az;
        centerAltRef.current = targetAltAz.alt;
        targetAzRef.current = targetAltAz.az;
        targetAltRef.current = targetAltAz.alt;
        trackedCoords.current = { ra: targetRA, dec: targetDec };
      } else {
        centerAzRef.current = 0.0;
        centerAltRef.current = 0.0;
        targetAzRef.current = 0.0;
        targetAltRef.current = 0.0;
      }
      hasInitializedZenith.current = true;
    }
  }, [observerLat, currentLST, center, selectedTargetId]);

  // Keeps trackedCoords in sync with whatever is currently selected — a list
  // pick or a canvas click alike — purely so the 't' key has coordinates to
  // engage tracking on. This never moves the camera by itself.
  useEffect(() => {
    if (selectedTargetId && center) {
      trackedCoords.current = { ra: safeParse(center.ra), dec: safeParse(center.dec) };
    } else {
      trackedCoords.current = null;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the object is new on each render
  }, [selectedTargetId, center?.ra, center?.dec]);

  // Slews the viewport only when the caller bumps slewRequestId — i.e. an
  // explicit pick from the target list. A canvas click selects a source
  // without moving the camera; the camera only moves here, or continuously
  // once tracking is on (the 't' key, or a pick that asks for `trackOnSlew`). This only sets the
  // animation loop's target az/alt (targetAzRef/targetAltRef); the render
  // loop's existing lerp (see the trackingMode block below) eases the camera
  // there smoothly. Guarded on hasInitializedZenith so it never fires before
  // or in place of the one-time initial-orientation effect above, which
  // already covers the selection present at mount.
  const previousSlewRequestIdRef = useRef<number>(slewRequestId);
  useEffect(() => {
    const isNewSlewRequest = slewRequestId !== previousSlewRequestIdRef.current;
    if (hasInitializedZenith.current && isNewSlewRequest && center) {
      const targetRA = safeParse(center.ra);
      const targetDec = safeParse(center.dec);
      const targetAltAz = getAltAz(targetRA, targetDec, currentLSTRef.current, observerLat);
      targetAzRef.current = targetAltAz.az;
      targetAltRef.current = targetAltAz.alt;
      if (trackOnSlew) {
        setTrackingMode(true);
      }
      wakeLoopRef.current?.();
    }
    previousSlewRequestIdRef.current = slewRequestId;
    // trackOnSlew is read only when slewRequestId changes; the parent sets both
    // in the same update, so the value seen here belongs to this request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slewRequestId, center, observerLat]);

  // "Find telescope": moves to where the telescope points and holds that point of the sky.
  const previousTelescopeRequestIdRef = useRef<number>(telescopeCenterRequestId);
  useEffect(() => {
    const isNewRequest = telescopeCenterRequestId !== previousTelescopeRequestIdRef.current;
    previousTelescopeRequestIdRef.current = telescopeCenterRequestId;
    const ra = telescopeRaRef.current;
    const dec = telescopeDecRef.current;
    if (!isNewRequest || ra === null || dec === null) return;
    const altAz = getAltAz(ra, dec, currentLSTRef.current, observerLat);
    trackedCoords.current = { ra, dec };
    targetAzRef.current = altAz.az;
    targetAltRef.current = altAz.alt;
    setTrackingMode(true);
    wakeLoopRef.current?.();
  }, [telescopeCenterRequestId, observerLat]);

  // Throttled notification handler for coordinate changes
  const parentCenterNotifyTimeout = useRef<number | null>(null);
  // The newest camera position, so the timer reports where the camera is when it fires.
  const pendingCenterRef = useRef<{ alt: number; az: number } | null>(null);
  const throttledNotifyParentCenter = useCallback((alt: number, az: number) => {
    pendingCenterRef.current = { alt, az };
    // A throttle: the first move starts a timer and later moves only update the position.
    // The timer fires after CENTER_NOTIFY_INTERVAL_MS with the newest position, so the parent
    // also hears the final position once the camera stops.
    if (parentCenterNotifyTimeout.current !== null) return;
    parentCenterNotifyTimeout.current = window.setTimeout(() => {
      parentCenterNotifyTimeout.current = null;
      const pending = pendingCenterRef.current;
      if (!pending) return;
      pendingCenterRef.current = null;
      const raDec = getRaDec(pending.alt, pending.az, skyLstRef.current ?? currentLSTRef.current, observerLat);
      onCenterChange(raDec.ra, raDec.dec);
    }, CENTER_NOTIFY_INTERVAL_MS);
  }, [observerLat, onCenterChange]);

  useEffect(() => {
    return () => {
      if (parentCenterNotifyTimeout.current !== null) {
        window.clearTimeout(parentCenterNotifyTimeout.current);
      }
    };
  }, []);

  // Sync local FOV and sensor FOV refs
  // The FOV prop echoes what this component reported when a zoom settled; ignore that echo
  // so it cannot pull a zoom in progress back. Any other value was set from outside (for
  // example a star pick), so the view jumps to it as before.
  useEffect(() => {
    if (fov === fovNotifyGateRef.current.lastNotified) return;
    fovNotifyGateRef.current.adoptExternal(fov);
    localFOVRef.current = fov;
    targetFovRef.current = fov;
    wakeLoopRef.current?.();
  }, [fov]);

  const onFOVChangeRef = useRef(onFOVChange);
  useEffect(() => {
    onFOVChangeRef.current = onFOVChange;
  }, [onFOVChange]);

  useEffect(() => {
    sensorFovWidthDegRef.current = sensorFovWidthDeg;
  }, [sensorFovWidthDeg]);

  useEffect(() => {
    sensorFovHeightDegRef.current = sensorFovHeightDeg;
  }, [sensorFovHeightDeg]);

  // Pointer-drag panning, wheel zoom, and arrow-key pan/zoom
  const { isDragging, onPointerDown, onPointerMove, onPointerUp, onWheel } = useSkyMapInput({
    canvasRef, centerAzRef, centerAltRef, targetAzRef, targetAltRef, localFOVRef, targetFovRef,
    setTrackingMode,
  });

  // Main Fixed-Rate requestAnimationFrame render loop. It runs only while the Planetarium is
  // shown: a hidden display draws nothing, so the loop would wake 60 times a second for no reason.
  // Showing the display starts the loop again, and its first frame redraws everything.
  const isDisplayActive = useIsDisplayActive();
  useEffect(() => {
    if (!isDisplayActive) return;
    // A change to any of this effect's dependencies (overlay data, toggles,
    // tracking mode, etc.) forces the next frame to redraw even if the
    // camera itself hasn't moved since the last drawn frame.
    overlayInputsChangedRef.current = true;

    let animFrameId: number;
    let idleTimer: number | undefined;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext('2d');
    if (!context) return;

    // True when the camera is locked on the tracked point and the horizon is far outside the
    // view, so the sky time may wait (see the render loop below). Uses no layout reads.
    const holdsSkyTime = (scale: number): boolean =>
      trackingMode && trackedCoords.current !== null && isLockedOn(trackedCoords.current, trackingStateRef.current) &&
      !showTrackingRisk &&
      // Keep-out zones stand on the ground, so they move against a tracked sky.
      !(showKeepOutZones && (skylineMap?.map.cells?.length || (skylineMap?.map.min_altitude_deg ?? 0) > 0)) &&
      !horizonCouldBeOnScreen(centerAltRef.current, canvas.width, canvas.height, scale);

    // The cheap test the idle timer runs: is a draw, or any easing, due? It reads only refs and
    // the clock, never the layout.
    const isWorkDue = (): boolean => {
      if (document.hidden) return false;
      if (
        overlayInputsChangedRef.current || canvasResizedRef.current || lastDrawnInMotionRef.current ||
        !lastDrawnFrameStateRef.current || skyLstRef.current === null
      ) return true;
      if (
        targetAltRef.current !== centerAltRef.current ||
        azimuthGapDegrees(targetAzRef.current, centerAzRef.current) !== 0 ||
        targetFovRef.current !== localFOVRef.current
      ) return true;
      if (trackingMode && trackedCoords.current !== null && !isLockedOn(trackedCoords.current, trackingStateRef.current)) return true;
      const scale = pixelsPerDegree(canvas.width, canvas.height, localFOVRef.current);
      if (holdsSkyTime(scale)) return false;
      const clock = hasSite
        ? calculateLST(simulationDateRef.current ?? new Date(), getOffsetMinutesAt(performance.now()), observerLon)
        : NO_SITE_SIDEREAL_TIME;
      return skyMovedEnoughToDraw(clock, skyLstRef.current, scale);
    };

    // Sleeps on a timer. When it fires it asks for an animation frame only if work is due.
    const sleepUntilNextCheck = () => {
      const scale = pixelsPerDegree(canvas.width, canvas.height, localFOVRef.current);
      const secondsToTurn = holdsSkyTime(scale)
        ? Infinity
        : SKY_MOTION_REDRAW_PIXELS / (scale * SIDEREAL_DEGREES_PER_SECOND);
      const waitMs = Math.min(IDLE_WAIT_MAX_MS, Math.max(IDLE_WAIT_MIN_MS, secondsToTurn * 1000));
      idleTimer = window.setTimeout(() => {
        idleTimer = undefined;
        if (isWorkDue()) animFrameId = requestAnimationFrame(renderLoop);
        else sleepUntilNextCheck();
      }, waitMs);
    };
    // Input wakes a sleeping loop right away, so a drag or a wheel tick is never delayed.
    const wake = () => {
      if (idleTimer === undefined) return;
      window.clearTimeout(idleTimer);
      idleTimer = undefined;
      animFrameId = requestAnimationFrame(renderLoop);
    };
    wakeLoopRef.current = wake;
    // A resize is flagged by the observer, so no timer has to read the layout to find out.
    const resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => {
      canvasResizedRef.current = true;
      wake();
    });
    resizeObserver?.observe(canvas);
    const wakeEvents = ['pointerdown', 'pointermove', 'pointerup', 'wheel'] as const;
    wakeEvents.forEach((name) => canvas.addEventListener(name, wake, { passive: true }));
    window.addEventListener('keydown', wake);

    const renderLoop = () => {
      // 0. Power efficiency: Pause render work if document is hidden or canvas is not visible
      if (document.hidden || canvas.offsetParent === null) {
        sleepUntilNextCheck();
        return;
      }

      // 1. Advance tracking target position for current sidereal time
      // The clock is read on every frame, so the sky turns smoothly. Playback offsets are carried
      // forward between steps (useTimeController). Drawing is gated below by how far the sky moved.
      const clockLST = hasSite
        ? calculateLST(simulationDateRef.current ?? new Date(), getOffsetMinutesAt(performance.now()), observerLon)
        : NO_SITE_SIDEREAL_TIME;

      // The sky is drawn at skyLST, which catches up with the clock only when the sky has turned
      // enough to show. While the camera is locked on a tracked point and the horizon is far
      // outside the view, nothing on screen moves, so skyLST waits.
      const scaleBeforeEasing = pixelsPerDegree(canvas.width, canvas.height, localFOVRef.current);
      const lockedOnAnchor =
        trackingMode && trackedCoords.current !== null && isLockedOn(trackedCoords.current, trackingStateRef.current);
      const holdSkyTime = lockedOnAnchor && holdsSkyTime(scaleBeforeEasing);
      if (
        skyLstRef.current === null ||
        (!holdSkyTime && skyMovedEnoughToDraw(clockLST, skyLstRef.current, scaleBeforeEasing))
      ) {
        skyLstRef.current = clockLST;
      }
      const currentFrameLST: number = skyLstRef.current ?? clockLST;
      // Keeps click and key handlers on the time the sky is drawn at when nothing re-renders.
      currentLSTRef.current = currentFrameLST;
      // Set below when the camera or zoom is moving, for the picture layer's coarse mesh.
      let viewInMotion = false;

      // Tracking: the camera is anchored on an RA/Dec. Once it has arrived, it is set to that
      // point's alt/az for this frame's own clock reading, so the stars do not move at all. Easing
      // only carries it to a new point (see utils/trackingView.ts).
      if (trackingMode && trackedCoords.current) {
        const trackedCamera = trackingCameraStep(
          trackedCoords.current,
          currentFrameLST,
          observerLat,
          { altitude: centerAltRef.current, azimuth: centerAzRef.current },
          pixelsPerDegree(canvas.width, canvas.height, localFOVRef.current),
          trackingStateRef.current,
        );
        viewInMotion = viewInMotion || trackedCamera.moving;
        const cameraMoved =
          trackedCamera.altitude !== centerAltRef.current || trackedCamera.azimuth !== centerAzRef.current;
        centerAltRef.current = trackedCamera.altitude;
        centerAzRef.current = trackedCamera.azimuth;
        if (cameraMoved) throttledNotifyParentCenter(trackedCamera.altitude, trackedCamera.azimuth);
        targetAltRef.current = trackedCamera.altitude;
        targetAzRef.current = trackedCamera.azimuth;
      } else {
        trackingStateRef.current.lockedAnchor = null;
        // Forget the point's last position, so tracking started later does not carry the camera
        // along by all the sky motion since tracking stopped.
        trackingStateRef.current.previousTarget = undefined;
      }

      // 1b. Ease the zoom toward its target. The parent hears about the FOV only when the
      // zoom settles, or every FOV_NOTIFY_INTERVAL_MS during a long gesture, so React state
      // and catalog requests do not run on every wheel tick.
      if (localFOVRef.current !== targetFovRef.current) {
        viewInMotion = true;
        const zoomStep = easeFovTowardTarget(localFOVRef.current, targetFovRef.current);
        localFOVRef.current = zoomStep.fov;
        const fovToReport = fovNotifyGateRef.current.update(zoomStep.fov, zoomStep.settled, performance.now());
        if (fovToReport !== null) onFOVChangeRef.current(fovToReport);
      }

      // 2. Apply linear damping to smooth viewport pan transitions
      // 0.15 damping factor gives ~5 frames to cover 50% of remaining distance at 60fps
      const deltaAltitude = targetAltRef.current - centerAltRef.current;
      const deltaAzimuth = azimuthGapDegrees(targetAzRef.current, centerAzRef.current);

      // Closes the gap in steps, then puts the camera exactly on the target (inside a fraction of
      // a pixel). Adding the last step could leave the camera one rounding error off, and the
      // loop would then see a gap forever, so the final step assigns the target itself.
      if (deltaAltitude !== 0 || deltaAzimuth !== 0) {
        const panStep = easePanStep(
          deltaAltitude,
          deltaAzimuth,
          pixelsPerDegree(canvas.width, canvas.height, localFOVRef.current),
        );
        if (panStep.moving) {
          viewInMotion = true;
          centerAltRef.current += panStep.altitudeStep;
          centerAzRef.current = normalizeAzimuth(centerAzRef.current + panStep.azimuthStep);
        } else {
          centerAltRef.current = targetAltRef.current;
          centerAzRef.current = normalizeAzimuth(targetAzRef.current);
        }

        // Throttled notification back to parent React component coordinates state
        throttledNotifyParentCenter(centerAltRef.current, centerAzRef.current);
      }

      // 3. Resize canvas if container dimensions changed
      const rect = canvas.getBoundingClientRect();
      const canvasSizeChanged = canvasResizedRef.current || canvas.width !== rect.width || canvas.height !== rect.height;
      canvasResizedRef.current = false;
      if (canvasSizeChanged) {
        canvas.width = rect.width;
        canvas.height = rect.height;
      }

      // 3b. Skip the redraw entirely if nothing that affects the picture has
      // changed since the last frame we actually drew: the camera (az/alt/fov),
      // the sky time (which moves only when the sky turned by SKY_MOTION_REDRAW_PIXELS at the
      // current zoom, and is held while a locked camera sees no horizon), canvas size, and
      // every overlay-relevant prop. A locked camera changes only together with the sky time,
      // so no pixel tolerance is needed here. One more frame is drawn after a pan or zoom
      // stops, to replace the coarse picture mesh with the full one.
      const lastDrawn = lastDrawnFrameStateRef.current;
      const cameraChanged =
        !lastDrawn ||
        centerAzRef.current !== lastDrawn.centerAz ||
        centerAltRef.current !== lastDrawn.centerAlt ||
        localFOVRef.current !== lastDrawn.fov ||
        currentFrameLST !== lastDrawn.lst;
      const detailPending = lastDrawnInMotionRef.current && !viewInMotion;

      if (!overlayInputsChangedRef.current && !cameraChanged && !canvasSizeChanged && !detailPending) {
        // Nothing to draw. Sleep between checks unless the sky is turning fast enough that the
        // next draw may be due within IDLE_WAIT_MIN_MS (a tight view that is not held by tracking),
        // or something is moving or time is playing.
        const skyDrawsWithinPoll =
          !holdSkyTime &&
          scaleBeforeEasing * SIDEREAL_DEGREES_PER_SECOND * (IDLE_WAIT_MIN_MS / 1000) >= SKY_MOTION_REDRAW_PIXELS;
        if (viewInMotion || isTimePlaying || skyDrawsWithinPoll) animFrameId = requestAnimationFrame(renderLoop);
        else sleepUntilNextCheck();
        return;
      }

      // Says why this frame draws, for the performance runner (a no-op unless it is switched on).
      const reasonMark = perfStart();
      perfEnd(
        `planetarium:draw_reason:${[
          overlayInputsChangedRef.current ? 'inputs' : '',
          canvasSizeChanged ? 'size' : '',
          detailPending ? 'detail' : '',
          cameraChanged ? (currentFrameLST !== lastDrawn?.lst ? 'skytime' : 'camera') : '',
        ].filter(Boolean).join('+')}`,
        reasonMark,
      );

      context.clearRect(0, 0, canvas.width, canvas.height);

      // 4. Build ProjectionContext for overlay pipeline. The camera's trig is worked out once
      // here, not for every object, and each star's altitude and azimuth is remembered while
      // the sky time stays the same.
      const projectToScreen = createAltAzProjector(
        centerAltRef.current, centerAzRef.current, localFOVRef.current, canvas.width, canvas.height,
      );
      const altAzCache = altAzCacheRef.current;
      // Objects too far from the view center to be on screen are skipped before any alt/az math
      // (see utils/viewCull.ts). The center's direction is worked out once per frame.
      const unitVectors = unitVectorCacheRef.current;
      const viewCenterSky = getRaDec(centerAltRef.current, centerAzRef.current, currentFrameLST, observerLat);
      const viewCenterVector = unitVectorFromRaDec(viewCenterSky.ra, viewCenterSky.dec);
      const cullCosine = viewCullCosine(canvas.width, canvas.height, localFOVRef.current);
      const pictureLayerActive = !!stackPictures && stackPictures.show && stackPictures.pictures.length > 0;
      const projectionContext: ProjectionContext = {
        width: canvas.width,
        height: canvas.height,
        fov: localFOVRef.current,
        centerAz: centerAzRef.current,
        centerAlt: centerAltRef.current,
        lst: currentFrameLST,
        observerLat,
        observerLon,
        selectedTargetId,
        sources,
        targets,
        detectedGalaxies,
        showStars,
        showFOV,
        showEnvironment: hasSite && showEnvironment,
        showGrid: hasSite && showGrid,
        showMyStars,
        showConstellations,
        constellationLines,
        trackingMode,
        showTelescope,
        telescopeConnected: telescopeConnectedRef.current,
        telescopeRa: telescopeRaRef.current,
        telescopeDec: telescopeDecRef.current,
        showAlignment,
        showTrackingRisk: hasSite && showTrackingRisk,
        alignmentTargets,
        trackingRisk,
        showKeepOutZones: hasSite && showKeepOutZones,
        skylineMap,
        projectAltAz: projectToScreen,
        sunPlaces,
        timeMs: (simulationDateRef.current?.getTime() ?? Date.now()) + getOffsetMinutesAt(performance.now()) * 60_000,
        polarAlignment: hasSite ? polarAlignment : null,
        selectedSessionId,
        framingPanels,
        stackPictures,
        sensorFovWidthDeg: sensorFovWidthDegRef.current,
        sensorFovHeightDeg: sensorFovHeightDegRef.current,
        viewInMotion: viewInMotion && pictureLayerActive,
        projectCoords: (ra: number, dec: number) => {
          const { alt, az } = getAltAz(ra, dec, currentFrameLST, observerLat);
          const projection = projectToScreen(alt, az);
          return { x: projection.x, y: projection.y, visible: projection.visible, alt };
        },
        projectObject: (object: { ra: number; dec: number }) => {
          const direction = unitVectors.lookup(object);
          const cosineFromCenter =
            direction.x * viewCenterVector.x + direction.y * viewCenterVector.y + direction.z * viewCenterVector.z;
          if (cosineFromCenter < cullCosine) return OFF_SCREEN;
          const { alt, az } = altAzCache.lookup(object, currentFrameLST, observerLat);
          const projection = projectToScreen(alt, az);
          return { x: projection.x, y: projection.y, visible: projection.visible, alt };
        },
        getAltAz: (ra: number, dec: number) => getAltAz(ra, dec, currentFrameLST, observerLat),
        getRaDec: (alt: number, az: number) => getRaDec(alt, az, currentFrameLST, observerLat)
      };

      // 5. Execute overlay draw stack sequentially
      const overlayDrawStartedAt = perfStart();
      overlays.forEach(overlay => {
        // The compass letters and ticks stand on the horizon.
        if (!hasSite && overlay instanceof CompassOverlay) return;
        try {
          overlay.draw(context, projectionContext);
        } catch (error) {
          console.error(`Failed to draw overlay '${overlay.id}':`, error);
        }
      });
      perfEnd('planetarium:overlay_draw', overlayDrawStartedAt);

      // 5b. Draw the WebGL star field on its own canvas, if available.
      if (starFieldRendererRef.current) {
        try {
          starFieldRendererRef.current.render(projectionContext);
        } catch (error) {
          console.error('Failed to render WebGL star field:', error);
        }
      }

      lastDrawnFrameStateRef.current = {
        centerAz: centerAzRef.current,
        centerAlt: centerAltRef.current,
        fov: localFOVRef.current,
        lst: currentFrameLST,
        canvasWidth: canvas.width,
        canvasHeight: canvas.height,
      };
      // An overlay that is animating is drawn again on the next frame.
      overlayInputsChangedRef.current = (overlays as PlanetariumOverlay[]).some(
        (overlay) => overlay.wantsAnotherFrame?.(projectionContext),
      );
      lastDrawnInMotionRef.current = viewInMotion && pictureLayerActive;

      animFrameId = requestAnimationFrame(renderLoop);
    };

    animFrameId = requestAnimationFrame(renderLoop);
    return () => {
      cancelAnimationFrame(animFrameId);
      if (idleTimer !== undefined) window.clearTimeout(idleTimer);
      wakeEvents.forEach((name) => canvas.removeEventListener(name, wake));
      resizeObserver?.disconnect();
      wakeLoopRef.current = null;
      window.removeEventListener('keydown', wake);
    };
  }, [
    sources, targets, detectedGalaxies, showStars, showFOV,
    showEnvironment, showGrid, showMyStars, showTelescope, selectedTargetId,
    showConstellations, constellationLines,
    showAlignment, showTrackingRisk, alignmentTargets, trackingRisk, polarAlignment, selectedSessionId,
    showKeepOutZones, skylineMap, sunPlaces,
    framingPanels,
    stackPictures, stackPicturesVersion,
    simulationDate,
    trackingMode, observerLat, observerLon, hasSite, overlays, getOffsetMinutesAt, isDisplayActive, isTimePlaying
  ]);

  /** Finds the star or object nearest to a point of the map, or null when none is close. */
  const nearestTo = (x: number, y: number, rect: DOMRect): PlanetariumSource | null => findNearestSource({
    clickX: x,
    clickY: y,
    sources, targets, showStars, showMyStars, showEnvironment: hasSite && showEnvironment,
    showAlignment, alignmentTargets,
    canvasWidth: rect.width, canvasHeight: rect.height,
    fov: localFOVRef.current,
    centerAlt: centerAltRef.current,
    centerAz: centerAzRef.current,
    lst: skyLstRef.current ?? currentLSTRef.current,
    observerLat,
  });

  // Click handler to select sources.
  const handleCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    const point = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    // A click on a target's name label selects that target, like a click on its marker.
    const targetOverlay = overlays.find((overlay) => overlay instanceof TargetOverlay) as TargetOverlay | undefined;
    const labeledId = targetOverlay?.findLabelAt(point.x, point.y);
    const labeledTarget = labeledId ? targets.find((target) => target.id === labeledId) : undefined;
    const source = (labeledTarget as unknown as PlanetariumSource | undefined) ?? nearestTo(point.x, point.y, rect);
    if (source) onSelectSource(source);
  };

  // Right-click: the menu of the nearest star or object, or of that place in the empty sky.
  const handleCanvasContextMenu = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    const point = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    const source = nearestTo(point.x, point.y, rect);
    if (source) {
      onRightClickSource(source, point);
      return;
    }
    const { alt, az } = unprojectAltAz(
      point, centerAltRef.current, centerAzRef.current, localFOVRef.current, rect.width, rect.height,
    );
    const { ra, dec } = getRaDec(alt, az, skyLstRef.current ?? currentLSTRef.current, observerLat);
    onRightClickSource({ id: '', name: '', ra, dec, has_spectra: false, has_photometry: false }, point);
  };

  return (
    <div className="celestial-sky-map-container" ref={containerRef}>
      <canvas
        ref={canvasRef}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={onPointerUp}
        onClick={handleCanvasClick}
        onContextMenu={handleCanvasContextMenu}
        onWheel={onWheel}
        style={{ cursor: isDragging ? 'grabbing' : 'grab' }}
      />
      {/*
        Stacked above the main 2D canvas (not beneath it, despite drawing the
        "Star" layer): BackgroundOverlay paints an opaque full-canvas gradient
        as the first thing the main canvas draws, which would otherwise
        completely hide a star canvas placed underneath it. Pointer events
        pass through to the main canvas below, which still owns all drag/
        click/wheel interaction.
      */}
      <canvas ref={starCanvasRef} style={{ pointerEvents: 'none' }} />

      <div className="celestial-time-controller">
        <Button
          variant="secondary"
          size="small"
          active={isTimePlaying}
          aria-pressed={isTimePlaying}
          aria-label="Play or pause sky rotation"
          onClick={() => setIsTimePlaying(!isTimePlaying)}
        >
          {isTimePlaying ? '⏸' : '▶'}
        </Button>

        {isTimePlaying && (
          <PopoverSelect
            label="Accelerated Time Speed"
            options={TIME_SPEED_OPTIONS}
            selectedId={String(timeSpeed)}
            onSelect={(id) => setTimeSpeed(Number(id ?? 1))}
            size="compact"
            placement="above"
          />
        )}

        <Slider
          className="celestial-time-slider"
          min="-720"
          max="720"
          value={timeOffsetMinutes}
          onChange={(e) => setTimeOffsetMinutes(Number(e.target.value))}
          aria-label="Time offset in hours"
        />
        <span className="celestial-time-label">
          {timeOffsetMinutes === 0 ? 'Live Time' : `${(timeOffsetMinutes / 60).toFixed(1)}h Offset`}
        </span>
        {/* While the view turns with the sky (the 't' key or a list pick), say so here in the time bar. */}
        {trackingMode && (
          <StatusChip
            status="info"
            label="Tracking equatorial"
          />
        )}
      </div>
    </div>
  );
};
