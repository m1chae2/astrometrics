/**
 * @module useAlignmentSessionData
 * @fileoverview Reads how the mount was pointed on past nights for the Planetarium
 * display: the list of nights, the chosen night's alignments, and the view the sky
 * map draws: the chosen night, the newest alignment of each target, or nothing at
 * all with "No Session Selected". The alignments come with their tracking
 * statistics from the library.
 *
 * Extracted from PlanetariumDisplay to keep the root component focused on
 * layout/composition rather than backend data bookkeeping.
 */

import { useState, useRef, useCallback, useEffect, useMemo } from 'react';
import { callBackend } from '../../common/services/backendApi';
import type { NightPerformance, PolarAlignmentStatus } from '../../common/types/backendTypes';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';
import { placedAlignments } from '../utils/alignmentMatch';

/** The empty target list, kept as one array so the sky map does not redraw for a new empty one. */
const NO_ALIGNMENT_TARGETS: PlacedAlignment[] = [];

/** The picker's choice for the newest alignment of each target, from every night. */
export const ALL_NIGHTS_ID = 'all';

/** The most nights the picker lists. */
const LISTED_NIGHTS = 50;

/** An observing night runs from noon to noon, so it is named for the date 12 hours earlier. */
const HALF_DAY_MS = 12 * 3600 * 1000;

/**
 * Telemetry fields this hook needs from live telescope status, kept minimal
 * so it doesn't have to import the whole telemetry shape.
 */
export interface AlignmentSessionTelemetry {
  /** The newest polar alignment run, of any night. */
  polarAlignment?: PolarAlignmentStatus | null;
}

/** Return shape of useAlignmentSessionData. */
export interface AlignmentSessionData {
  /** The nights with alignments or guiding, newest first. */
  availableSessions: NightPerformance[];
  /** The chosen night, `ALL_NIGHTS_ID`, or null for none. */
  selectedSessionId: string | null;
  setSelectedSessionId: (id: string | null) => void;
  /** The alignments of the chosen night; empty while they load and when none is chosen. */
  activeAlignmentTargets: PlacedAlignment[];
  /** The polar alignment, when the newest run was made on the chosen night; else null. */
  activePolarAlignment: PolarAlignmentStatus | null;
}

/**
 * Names the observing night of a moment, for this computer's time zone.
 *
 * @func observingNightOf
 * @param {number} seconds The moment, in seconds since 1970.
 * @returns {string} The date the night began, such as "2026-09-24".
 */
export const observingNightOf = (seconds: number): string => {
  const date = new Date(seconds * 1000 - HALF_DAY_MS);
  const twoDigits = (value: number): string => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${twoDigits(date.getMonth() + 1)}-${twoDigits(date.getDate())}`;
};

/**
 * Manages the list of nights, the chosen one and its alignments, shared by the
 * toolbar's session picker and the sky map's alignment overlay.
 *
 * Each read (the list, one night) keeps its own AbortController,
 * aborting its own previous in-flight call before starting a new one. That way
 * a rapid session-picker change or an unmount never leaves a superseded
 * request running in the background.
 *
 * @func useAlignmentSessionData
 * @param {AlignmentSessionTelemetry | undefined} telemetry - Live telescope telemetry.
 * @returns {AlignmentSessionData} Night list, selection state, and the alignments to draw.
 */
export const useAlignmentSessionData = (
  telemetry: AlignmentSessionTelemetry | undefined,
): AlignmentSessionData => {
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
        console.error('Failed to list alignment sessions:', err);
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
          console.error(`Failed to fetch alignment for session ${selectedSessionId}:`, err);
        }
      }
    };
    fetchSessionData();
    return () => {
      active = false;
      controller.abort();
    };
  }, [selectedSessionId]);

  // With "No Session Selected" the sky shows no session at all: no pointings,
  // sync markers, error arrows or polar alignment. The user picks a session
  // in the toolbar to see one.
  const activeAlignmentTargets = selectedSessionId
    ? sessionAlignmentTargets ?? NO_ALIGNMENT_TARGETS
    : NO_ALIGNMENT_TARGETS;

  // Only the newest polar alignment run is known with its directions, so it is
  // drawn for the night it was made on.
  const polarAlignment = telemetry?.polarAlignment ?? null;
  const activePolarAlignment = useMemo(() => {
    if (!selectedSessionId || !polarAlignment) return null;
    if (selectedSessionId === ALL_NIGHTS_ID) return polarAlignment;
    return polarAlignment.timestamp != null && observingNightOf(polarAlignment.timestamp) === selectedSessionId
      ? polarAlignment
      : null;
  }, [selectedSessionId, polarAlignment]);

  return {
    availableSessions,
    selectedSessionId,
    setSelectedSessionId,
    activeAlignmentTargets,
    activePolarAlignment,
  };
};
