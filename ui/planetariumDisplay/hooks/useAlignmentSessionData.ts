/**
 * @module useAlignmentSessionData
 * @fileoverview Reads how the mount was pointed on past nights for the Planetarium
 * display: the list of nights and the chosen view: one night, the newest alignment
 * of each target, or nothing at all with "No Night Selected". The alignments come
 * with their tracking statistics from the library; the object card shows them.
 *
 * Extracted from PlanetariumDisplay to keep the root component focused on
 * layout/composition rather than backend data bookkeeping.
 */

import { useState, useRef, useCallback, useEffect } from 'react';
import { callBackend } from '../../common/services/backendApi';
import type { NightPerformance } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';
import { placedAlignments } from '../utils/alignmentMatch';

/** The empty target list, kept as one array so the sky map does not redraw for a new empty one. */
const NO_ALIGNMENT_TARGETS: PlacedAlignment[] = [];

/** The picker's choice for the newest alignment of each target, from every night. */
export const ALL_NIGHTS_ID = 'all';

/** The most nights the picker lists. */
const LISTED_NIGHTS = 50;

/** Return shape of useAlignmentSessionData. */
export interface AlignmentSessionData {
  /** The nights with alignments or guiding, newest first. */
  availableSessions: NightPerformance[];
  /** The chosen night, `ALL_NIGHTS_ID`, or null for none. */
  selectedSessionId: string | null;
  setSelectedSessionId: (id: string | null) => void;
  /** The alignments of the chosen night; empty while they load and when none is chosen. */
  activeAlignmentTargets: PlacedAlignment[];
}

/**
 * Manages the list of nights, the chosen one and its alignments, shared by the
 * toolbar's session picker and the object card.
 *
 * Each read (the list, one night) keeps its own AbortController,
 * aborting its own previous in-flight call before starting a new one. That way
 * a rapid session-picker change or an unmount never leaves a superseded
 * request running in the background.
 *
 * @func useAlignmentSessionData
 * @returns {AlignmentSessionData} Night list, selection state, and the alignments of the chosen view.
 */
export const useAlignmentSessionData = (): AlignmentSessionData => {
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [availableSessions, setAvailableSessions] = useState<NightPerformance[]>([]);
  const [sessionAlignmentTargets, setSessionAlignmentTargets] = useState<PlacedAlignment[] | null>(null);

  const sessionsControllerRef = useRef<AbortController | null>(null);

  const refreshSessions = useCallback(async () => {
    sessionsControllerRef.current?.abort();
    const controller = new AbortController();
    sessionsControllerRef.current = controller;
    try {
      const nights = await callBackend('performance:query', { limit: LISTED_NIGHTS }, { signal: controller.signal });
      if (nights) {
        setAvailableSessions(nights.filter((night) => night.alignments?.length || night.guiding_runs?.length));
      }
    } catch (err) {
      if (!(err instanceof Error && err.name === 'AbortError')) {
        console.error('Failed to list the nights with alignments:', err);
      }
    }
  }, []);

  useEffect(() => {
    refreshSessions();
    return () => {
      sessionsControllerRef.current?.abort();
    };
  }, [refreshSessions]);

  useEffect(() => {
    setSessionAlignmentTargets(null);
    if (!selectedSessionId) return;
    const controller = new AbortController();
    let active = true;
    const fetchSessionData = async () => {
      try {
        const alignments = selectedSessionId === ALL_NIGHTS_ID
          ? await callBackend('performance:query_newest_alignments', {}, { signal: controller.signal })
          : (await callBackend('performance:get', { night: selectedSessionId }, { signal: controller.signal }))?.alignments;
        if (active) setSessionAlignmentTargets(placedAlignments(alignments ?? []));
      } catch (err) {
        if (!(err instanceof Error && err.name === 'AbortError')) {
          console.error(`Failed to fetch alignment for night ${selectedSessionId}:`, err);
        }
      }
    };
    fetchSessionData();
    return () => {
      active = false;
      controller.abort();
    };
  }, [selectedSessionId]);

  // With "No Night Selected" no night shows at all: no alignment numbers on a
  // card. The user picks a session in the toolbar to see one.
  const activeAlignmentTargets = selectedSessionId
    ? sessionAlignmentTargets ?? NO_ALIGNMENT_TARGETS
    : NO_ALIGNMENT_TARGETS;

  return {
    availableSessions,
    selectedSessionId,
    setSelectedSessionId,
    activeAlignmentTargets,
  };
};
