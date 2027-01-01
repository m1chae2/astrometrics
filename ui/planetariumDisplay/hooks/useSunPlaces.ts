/**
 * @module useSunPlaces
 * @fileoverview Reads where the Sun stands around the Planetarium's shown time. The backend
 * works the places out; the sky map draws the Sun between them.
 */

import { useEffect, useRef, useState } from 'react';
import { callBackend } from '../../common/services/backendApi';
import type { SunPlace } from '../../common/types/backendTypes';
import { useSettingsChanges } from './useSettingsChanges';

/** While the sky follows the clock, the places are read again this often. */
export const SUN_READ_AGAIN_MS = 6 * 60 * 60 * 1000;

/** One list for "no places", so an empty answer changes nothing on screen. */
const NO_PLACES: SunPlace[] = [];

/**
 * Loads the Sun's places for the shown time. They are read again when the time or a setting
 * (the site) changes, and every few hours while the sky follows the clock.
 *
 * @func useSunPlaces
 * @param {string | undefined} time The shown time in ISO 8601, or undefined while the sky
 *   follows the clock.
 * @returns {SunPlace[]} The places; empty when they cannot be read, such as with no site.
 */
export const useSunPlaces = (time: string | undefined): SunPlace[] => {
  const [places, setPlaces] = useState<SunPlace[]>(NO_PLACES);
  const shown = useRef(NO_PLACES);
  const changes = useSettingsChanges();
  const [ticks, setTicks] = useState(0);

  useEffect(() => {
    if (time !== undefined) return undefined;
    const timer = window.setInterval(() => setTicks((count) => count + 1), SUN_READ_AGAIN_MS);
    return () => window.clearInterval(timer);
  }, [time]);

  useEffect(() => {
    const controller = new AbortController();
    const read = async () => {
      const answer = await callBackend(
        'planetarium:get_sun', time === undefined ? {} : { time }, { silent: true, signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      const next = Array.isArray(answer) && answer.length > 0 ? answer : NO_PLACES;
      if (next === shown.current) return;
      shown.current = next;
      setPlaces(next);
    };
    // With no places no Sun is drawn. The connection chip says why.
    read().catch(() => {});
    return () => controller.abort();
  }, [time, changes, ticks]);

  return places;
};
