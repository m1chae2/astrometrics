/**
 * @module useSkylineMap
 * @fileoverview Reads the backend's sky map (trees, houses, the skyline scan) for the
 * Planetarium, reads it again when the backend says it changed or a setting is saved, and notes
 * which spots were just decided, so the map can show it.
 */

import { useEffect, useRef, useState } from 'react';
import { callBackend } from '../../common/services/backendApi';
import { UI_EVENTS, type SkylineMapAnswer, type SkylineSpot } from '../../common/types/backendTypes';
import { prefersReducedMotion } from '../../common/utils/reducedMotion';
import { socketClient } from '../../common/utils/socketClient';
import { useSettingsChanges } from './useSettingsChanges';

/**
 * More new spots than this at once are a different map being read, not a scan deciding one
 * spot after another, so none of them is animated.
 */
const MOST_DECIDED_AT_ONCE = 5;

/** A spot that got its state since the last read. */
export interface SkylineDecision {
  azimuth_deg: number;
  height_deg: number;
  state: 'clear' | 'thin' | 'blocked';
  /** When it was read, on the clock of `performance.now`. */
  atMs: number;
}

/** The map and what was just decided in it. */
export interface SkylineView {
  map: SkylineMapAnswer;
  decisions: SkylineDecision[];
}

/**
 * Gives the spots whose state is new.
 *
 * @param {SkylineMapAnswer} before - The map as last read.
 * @param {SkylineMapAnswer} after - The map now.
 * @param {number} atMs - The time of this read.
 * @returns {SkylineDecision[]} The newly decided spots; none when very many changed.
 */
export function newDecisions(before: SkylineMapAnswer, after: SkylineMapAnswer, atMs: number): SkylineDecision[] {
  const key = (spot: SkylineSpot): string => `${spot.azimuth_deg}/${spot.height_deg}`;
  const known = new Map(before.spots.map((spot) => [key(spot), spot.state]));
  const decided: SkylineDecision[] = [];
  for (const spot of after.spots) {
    if (spot.state === 'not_measured' || known.get(key(spot)) === spot.state) continue;
    decided.push({ azimuth_deg: spot.azimuth_deg, height_deg: spot.height_deg, state: spot.state, atMs });
  }
  return decided.length > MOST_DECIDED_AT_ONCE ? [] : decided;
}

/**
 * Loads the sky map at first, when the backend sends `skyline:map_changed`, when a setting is
 * saved (such as the keep-out zones) and when the backend is reached again. A read that fails
 * keeps what is shown.
 *
 * @func useSkylineMap
 * @returns {SkylineView | null} The map, or null until one was read.
 */
export const useSkylineMap = (): SkylineView | null => {
  const [view, setView] = useState<SkylineView | null>(null);
  const shown = useRef<SkylineMapAnswer | null>(null);
  const changes = useSettingsChanges();

  useEffect(() => {
    let controller = new AbortController();
    const read = async () => {
      controller.abort();
      controller = new AbortController();
      const { signal } = controller;
      const answer = await callBackend('observatory:get_skyline_map', {}, { silent: true, signal });
      if (signal.aborted || !Array.isArray(answer?.spots)) return;
      const before = shown.current;
      if (before && before.version === answer.version && before.scanning === answer.scanning) return;
      shown.current = answer;
      const decisions = before && !prefersReducedMotion() ? newDecisions(before, answer, performance.now()) : [];
      setView({ map: answer, decisions });
    };
    // A map that cannot be read is not drawn. The connection chip says why.
    const readAgain = () => { read().catch(() => {}); };
    const onAction = (action: string) => {
      if (action === UI_EVENTS['skyline:map_changed']) readAgain();
    };
    socketClient.on('action', onAction);
    readAgain();
    return () => {
      socketClient.off('action', onAction);
      controller.abort();
    };
  }, [changes]);

  return view;
};
