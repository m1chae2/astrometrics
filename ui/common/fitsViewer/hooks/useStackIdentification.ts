/**
 * @file useStackIdentification.ts
 * @description The star names of the stack on screen, for the Astrometry button of Image Processing and
 * the Image Viewer. It reads the saved names (only the stars the detector found and a catalog named);
 * when there are none, `start` asks the backend to run astrometry on the stack as a job of the analysis
 * type (so the Analyze Target button shows it as running, and its Cancel button stops it). While the
 * job runs, the state is read again for its progress as the app-wide list of running jobs changes. `useJobEndWatcher` follows the
 * job, and the names are read once more when it ends.
 */
import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchStackIdentification,
  startStackIdentification,
  type AstrometryOverlayObject,
  type AstrometryOverlayStar,
  type StackIdentificationResult,
  type StackIdentificationState,
} from '../../services/astronomyService';
import { reportError } from '../../utils/reportError';
import { useAstrometrics } from '../../context/AstrometricsContext';
import { useJobEndWatcher } from './useJobEndWatcher';

/** The shared empty list, so an unchanged answer gives an unchanged `objects`. */
const NO_OBJECTS: AstrometryOverlayObject[] = [];

/** What the Astrometry button shows for a stack. */
export interface StackIdentificationView {
  /** The stars to draw: every named star, each marked when it has photometry. */
  stars: AstrometryOverlayStar[];
  /** The galaxies, nebulae and groups seen on the stack; empty when there are none. */
  objects: AstrometryOverlayObject[];
  /** True while the names are being made. */
  running: boolean;
  /** One line for the viewer header: progress, the counts and notes, or why there are no names. */
  statusText: string | null;
  /** The count line, "N named stars, M with photometry", or null until the names are read. */
  countText: string | null;
  /** True when the stack has no plate solution, so nothing can be named. This is a status, not an error. */
  noPlateSolution: boolean;
  /** True when saved names exist for the stack as it is. */
  hasResult: boolean;
  /** True once the first read has answered. */
  isLoaded: boolean;
  /** Starts the job that makes the names. */
  start: () => Promise<void>;
}

/** The words shown when the stack has no plate solution. */
export const NO_PLATE_SOLUTION_TEXT = 'No plate solution for this picture, so its stars cannot be named';

/**
 * Says whether the backend's answer means the stack has no plate solution.
 *
 * The backend says so with `identification.noPlateSolution`.
 *
 * @param state The backend's answer.
 * @returns True when the stack has no plate solution and no star is named.
 */
export function hasNoPlateSolution(state: StackIdentificationState | undefined): boolean {
  if (!state || state.running) return false;
  if (!state.identification) return false;
  return state.identification.no_plate_solution === true && state.identification.stars.length === 0;
}

/**
 * Writes the count line: "312 named stars, 48 with photometry", and ", 3 galaxies and nebulae" when the
 * stack has some.
 *
 * @param namedCount How many stars are named.
 * @param photometryCount How many of them have photometry.
 * @param objectCount How many galaxies, nebulae and galaxy groups are outlined (default none).
 * @returns The line, with thousands separators.
 */
export function describeStarCounts(namedCount: number, photometryCount: number, objectCount = 0): string {
  const named = `${namedCount.toLocaleString('en-US')} named ${namedCount === 1 ? 'star' : 'stars'}`;
  const objects = objectCount > 0
    ? `, ${objectCount.toLocaleString('en-US')} ${objectCount === 1 ? 'galaxy or nebula' : 'galaxies and nebulae'}`
    : '';
  return `${named}, ${photometryCount.toLocaleString('en-US')} with photometry${objects}`;
}

/**
 * Writes the count line of a saved result, using the counts the backend sent or counting the stars.
 *
 * @param result The saved names.
 * @returns The count line.
 */
function countLine(result: StackIdentificationResult): string {
  return describeStarCounts(
    result.named_count ?? result.stars.length,
    result.photometry_count ?? result.stars.filter((star) => star.has_photometry).length,
    result.objects?.length ?? 0,
  );
}

/**
 * Writes the header line for a stack's star names.
 *
 * @param state The backend's answer.
 * @returns The line, or null.
 */
export function describeStackIdentification(state: StackIdentificationState | undefined): string | null {
  if (!state) return null;
  if (state.running) {
    const share = state.progress != null ? ` ${Math.round(state.progress * 100)}%` : '';
    return `Naming the stack's stars${share}${state.message ? ` - ${state.message}` : ''}`;
  }
  if (hasNoPlateSolution(state)) return NO_PLATE_SOLUTION_TEXT;
  if (state.identification && state.identification.stars.length > 0) {
    const result = state.identification;
    return [countLine(result), ...(result.notes ?? [])].join('. ');
  }
  if (state.error) return `Naming the stars failed: ${state.error}`;
  return null;
}

/**
 * Reads and makes the star names of the stack on screen.
 *
 * @param targetId The selected target.
 * @param stackPath The stack shown, or null when a raw frame is shown.
 * @param enabled True while the Astrometry overlay is on.
 * @param onStack True when the viewer draws the stack file itself, not its processed picture.
 * @returns What the button and the viewer show.
 */
export function useStackIdentification(
  targetId: string | null,
  stackPath: string | null,
  enabled: boolean,
  onStack = false,
): StackIdentificationView {
  const queryClient = useQueryClient();
  // The job started by `start`, followed until it ends.
  const [jobId, setJobId] = useState<string | null>(null);
  // The placement ends the key, so the `['stackIdentification', targetId, stackPath]` prefix below reaches both.
  const queryKey = ['stackIdentification', targetId, stackPath, onStack];
  const query = useQuery({
    queryKey,
    queryFn: () => fetchStackIdentification(targetId as string, stackPath as string, onStack),
    enabled: Boolean(targetId && stackPath) && enabled,
    staleTime: 10_000,
  });
  const state = query.data;

  // The progress is read again as the app-wide list of running jobs changes.
  const { activeJobs } = useAstrometrics();
  const isFollowing = Boolean(state?.running) || jobId !== null;
  useEffect(() => {
    if (isFollowing) void queryClient.invalidateQueries({ queryKey: ['stackIdentification', targetId, stackPath] });
  }, [activeJobs, isFollowing, targetId, stackPath, queryClient]);

  // When the job ends, read the names once more and stop following it.
  useJobEndWatcher(jobId, () => {
    setJobId(null);
    void queryClient.invalidateQueries({ queryKey: ['stackIdentification', targetId, stackPath] });
  });
  useEffect(() => {
    setJobId(null);
  }, [targetId, stackPath]);

  const start = useCallback(async () => {
    if (!targetId || !stackPath) return;
    try {
      const reply = await startStackIdentification(targetId, stackPath);
      setJobId(reply.job_id);
      await queryClient.invalidateQueries({ queryKey: ['stackIdentification', targetId, stackPath] });
    } catch (failure) {
      reportError(failure instanceof Error ? failure : new Error(String(failure)), 'backend');
    }
  }, [targetId, stackPath, queryClient]);

  useEffect(() => {
    if (query.error) {
      reportError(query.error instanceof Error ? query.error : new Error(String(query.error)), 'backend');
    }
  }, [query.error]);

  return {
    stars: enabled && state?.identification ? state.identification.stars : [],
    objects: enabled && state?.identification ? (state.identification.objects ?? NO_OBJECTS) : NO_OBJECTS,
    running: Boolean(state?.running) || jobId !== null,
    statusText: enabled ? describeStackIdentification(state) : null,
    countText: enabled && state?.identification && state.identification.stars.length > 0
      ? countLine(state.identification) : null,
    noPlateSolution: enabled && hasNoPlateSolution(state),
    hasResult: Boolean(state?.identification && state.identification.stars.length > 0),
    isLoaded: query.isSuccess,
    start,
  };
}
