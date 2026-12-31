/**
 * @module useOverlayToggles
 * @fileoverview Manages all boolean overlay-visibility toggles for the Planetarium map.
 *
 * Extracted from PlanetariumDisplay to keep the root component focused on data
 * orchestration rather than toggle bookkeeping.
 *
 */

import { useState } from 'react';
import { usePersistentFlag } from '../../common/hooks/usePersistentFlag';

/**
 * Default visibility for each overlay/plot toggle, per REQ PLN-2.1. Shared by the
 * initial useState calls below and by callers (e.g. the splash-screen preload in
 * PlanetariumDisplay) that need to revert a toggle back to its default.
 */
export const DEFAULT_OVERLAY_TOGGLES = {
  showStars: true,
  showFOVOutline: false,
  showEnvironment: true,
  showKeepOutZones: true,
  showGrid: true,
  showMyStars: true,
  showConstellations: true,
  showTelescope: true,
  showSyncMarkers: false,
} as const;

/**
 * All overlay and plot visibility toggle state/setter pairs returned by useOverlayToggles.
 */
export interface OverlayToggles {
  /** Show star catalog overlay. */
  showStars: boolean;
  setShowStars: (value: boolean) => void;
  /** Show sensor FOV outline overlay. */
  showFOVOutline: boolean;
  setShowFOVOutline: (value: boolean) => void;
  /** Show local horizon and ground environment overlay. */
  showEnvironment: boolean;
  setShowEnvironment: (value: boolean) => void;
  /** Show the site's keep-out zones. Kept across a reload of the window. */
  showKeepOutZones: boolean;
  setShowKeepOutZones: (value: boolean) => void;
  /** Show RA/Dec coordinate grid overlay. */
  showGrid: boolean;
  setShowGrid: (value: boolean) => void;
  /** Show the user's library stars ("Measured Stars" in the Layers menu) and target markers. */
  showMyStars: boolean;
  setShowMyStars: (value: boolean) => void;
  /** Show bundled constellation stick-figure lines. */
  showConstellations: boolean;
  setShowConstellations: (value: boolean) => void;
  /** Show telescope pointing crosshair overlay. */
  showTelescope: boolean;
  setShowTelescope: (value: boolean) => void;
  /** Mark where the chosen night pointed the telescope. Off until chosen. */
  showSyncMarkers: boolean;
  setShowSyncMarkers: (value: boolean) => void;
}

/**
 * Aggregates all Planetarium overlay boolean toggle states into a single hook.
 * Default values match the initial display configuration per REQ PLN-2.1.
 *
 * @func useOverlayToggles
 * @returns {OverlayToggles} All overlay toggle state/setter pairs.
 */
export const useOverlayToggles = (): OverlayToggles => {
  const [showStars, setShowStars] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showStars);
  const [showFOVOutline, setShowFOVOutline] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showFOVOutline);
  const [showEnvironment, setShowEnvironment] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showEnvironment);
  const [showKeepOutZones, setShowKeepOutZones] = usePersistentFlag(
    'astrometrics:planetarium:showKeepOutZones',
    DEFAULT_OVERLAY_TOGGLES.showKeepOutZones,
  );
  const [showGrid, setShowGrid] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showGrid);
  const [showMyStars, setShowMyStars] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showMyStars);
  const [showConstellations, setShowConstellations] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showConstellations);
  const [showTelescope, setShowTelescope] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showTelescope);
  const [showSyncMarkers, setShowSyncMarkers] = useState<boolean>(DEFAULT_OVERLAY_TOGGLES.showSyncMarkers);

  return {
    showStars, setShowStars,
    showFOVOutline, setShowFOVOutline,
    showEnvironment, setShowEnvironment,
    showKeepOutZones, setShowKeepOutZones,
    showGrid, setShowGrid,
    showMyStars, setShowMyStars,
    showConstellations, setShowConstellations,
    showTelescope, setShowTelescope,
    showSyncMarkers, setShowSyncMarkers,
  };
};
