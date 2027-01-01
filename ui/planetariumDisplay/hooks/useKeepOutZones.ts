/**
 * @module useKeepOutZones
 * @fileoverview Reads the saved keep-out zones (trees, houses) and the minimum altitude of the
 * equipment in use for the Planetarium, and reads them again after a setting changes. They are
 * saved settings, so they are read whether or not a telescope is connected.
 */

import { useEffect, useRef, useState } from 'react';
import { callBackend } from '../../common/services/backendApi';
import type { HorizonZone } from '../../common/types/backendTypes';
import { useSettingsChanges } from './useSettingsChanges';

/** What the settings say stands in the way. */
export interface KeepOutSettings {
  zones: HorizonZone[];
  /** The minimum altitude in force; 0 when the limit is off. */
  lowestAltitudeDeg: number;
}

/** One value for "nothing saved", so an empty answer changes nothing on screen. */
const NOTHING: KeepOutSettings = { zones: [], lowestAltitudeDeg: 0 };

/**
 * Loads the settings at first, when a setting is saved (the zones, a limit or which equipment is
 * in use) and when the backend is reached again. Each part that cannot be read counts as not set.
 *
 * @func useKeepOutZones
 * @returns {KeepOutSettings} The zones and the minimum altitude.
 */
export const useKeepOutZones = (): KeepOutSettings => {
  const [settings, setSettings] = useState<KeepOutSettings>(NOTHING);
  const shown = useRef(NOTHING);
  const changes = useSettingsChanges();

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const read = async () => {
      // What cannot be read is not drawn. The connection chip says why.
      const [zones, telescope] = await Promise.all([
        callBackend('observatory:get_horizon_zones', {}, { silent: true, signal }).catch(() => []),
        callBackend('observatory:get_active_telescope', {}, { silent: true, signal }).catch(() => null),
      ]);
      if (signal.aborted) return;
      const next: KeepOutSettings = {
        zones: Array.isArray(zones) ? zones : [],
        lowestAltitudeDeg: telescope?.altitude_limits_enabled ? Math.max(0, telescope.min_altitude_deg ?? 0) : 0,
      };
      // The same again is no change, so the display is not drawn again for it.
      if (JSON.stringify(next) === JSON.stringify(shown.current)) return;
      shown.current = next;
      setSettings(next);
    };
    void read();
    return () => controller.abort();
  }, [changes]);

  return settings;
};
