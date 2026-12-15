/**
 * @file useStackAstrometryOverlay.ts
 * @description The Astrometry switch of a stack picture, shared by Image Processing and the Image Viewer so
 * both draw the same labels for the same stack. It reads the stack's named stars (`useStackIdentification`),
 * says how many are named and how many have photometry, and starts the job that makes the names when the
 * user turns the switch on for a stack that has none. Every named star is drawn; a star with photometry is
 * marked by the overlay.
 */
import { useCallback, useEffect, useRef } from 'react';
import type { AstrometryOverlayObject, AstrometryOverlayStar } from '../../services/astronomyService';
import { useStackIdentification } from './useStackIdentification';

/** The shared empty list, so a switch that is off gives an unchanged `objects`. */
const NO_OBJECTS: AstrometryOverlayObject[] = [];

/** What a screen needs to draw and explain the Astrometry switch on a stack. */
export interface StackAstrometryOverlay {
  /** The named stars to draw (empty while the switch is off). */
  stars: AstrometryOverlayStar[];
  /** The galaxies, nebulae and galaxy groups seen on the stack (empty while the switch is off). */
  objects: AstrometryOverlayObject[];
  /** The count line, "N named stars, M with photometry", or null until the names are read. */
  countText: string | null;
  /** One line for the button's tooltip: progress, the count line and notes, or why nothing is drawn. */
  reason: string | null;
  /** True while the names are being read or made. */
  isLoading: boolean;
  /** True when the stack has no plate solution (a status, not an error). */
  noPlateSolution: boolean;
  /** True once the saved names have been read. */
  isLoaded: boolean;
  /** True while a job is making the names. */
  running: boolean;
  /** True when saved names exist for the stack as it is. */
  hasResult: boolean;
  /** Starts the job that makes the names at once (a click uses `requestNames` instead). */
  start: () => Promise<void>;
  /** Call this when the user turns the switch on: the first click on a stack without names starts the job. */
  requestNames: () => void;
}

/**
 * Reads the named stars of a stack and starts naming them on the first click.
 *
 * @param targetId The selected target, or null.
 * @param stackPath The stack shown, or null when no stack is shown (nothing is read then).
 * @param enabled True while the Astrometry switch is on.
 * @param onStack True when the viewer draws the stack file itself (Image Processing), so the labels keep the
 *   stack's own pixels; the Image Viewer draws the processed picture and leaves it false.
 * @returns The stars, the galaxies and nebulae, the count line, the loading state and `requestNames`.
 */
export function useStackAstrometryOverlay(
  targetId: string | null,
  stackPath: string | null,
  enabled: boolean,
  onStack = false,
): StackAstrometryOverlay {
  const identification = useStackIdentification(targetId, stackPath, enabled && stackPath !== null, onStack);
  // Set by the click; the job starts once the saved names have been read and found missing.
  const wantNamesRef = useRef(false);
  const { isLoaded, hasResult, running, start } = identification;
  useEffect(() => {
    if (!wantNamesRef.current || !stackPath || !enabled || !isLoaded) return;
    wantNamesRef.current = false;
    if (!hasResult && !running) void start();
  }, [stackPath, enabled, isLoaded, hasResult, running, start]);

  const requestNames = useCallback(() => {
    wantNamesRef.current = true;
  }, []);

  const active = enabled && stackPath !== null;
  return {
    stars: active ? identification.stars : [],
    objects: active ? identification.objects : NO_OBJECTS,
    countText: active ? identification.countText : null,
    reason: active ? identification.statusText : null,
    isLoading: active && (identification.running || !identification.isLoaded),
    noPlateSolution: active && identification.noPlateSolution,
    isLoaded: active && identification.isLoaded,
    running: active && identification.running,
    hasResult: active && identification.hasResult,
    start: identification.start,
    requestNames,
  };
}
