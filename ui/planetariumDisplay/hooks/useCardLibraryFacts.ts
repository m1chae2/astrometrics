/**
 * @module useCardLibraryFacts
 * @fileoverview Reads what the library holds of one target, for the Planetarium's information card: its
 * kept frames, whether it has a spectrum or photometry, and its suggestion. The reads run only while the
 * card is open, are kept between openings, and are never polled. A read that fails leaves its part out.
 */

import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { useTargetDataAvailabilityQuery } from '../../common/queries/useTargetDataAvailabilityQuery';
import { suggestionGainText } from '../../common/utils/suggestionText';
import type { KeptFrame } from '../utils/cardFacts';

/** What the library holds of a target, as far as it could be read. */
export interface CardLibraryFacts {
  /** True while a read with no kept answer is still on its way. */
  isLoading: boolean;
  /** The kept frames (set-aside ones are not among them), or undefined when they could not be read. */
  frames: KeptFrame[] | undefined;
  /** Whether any star of the target has a spectrum, as the target list's S badge says. */
  hasSpectra: boolean;
  /** Whether any star of the target has photometry, as the target list's P badge says. */
  hasPhotometry: boolean;
  /** The one suggestion sentence, or null when there is none to show. */
  suggestion: string | null;
}

/**
 * Reads the kept frames of a target.
 *
 * @param targetId The target's id.
 * @returns The frames.
 */
async function readFrames(targetId: string): Promise<KeptFrame[]> {
  const list = await callBackend('target:get_files', { target_id: targetId }, { silent: true });
  if (!Array.isArray(list?.files)) throw new Error('No frame list.');
  return list.files;
}

/**
 * Reads the sentence of a target's suggestion. Only a suggestion that rests partly on measurements is
 * shown; a best-case estimate is left out.
 *
 * @param targetId The target's id.
 * @returns The sentence, or null when there is none to show.
 */
async function readSuggestion(targetId: string): Promise<string | null> {
  const observations = await callBackend(
    'plan:list_observations', { target: targetId, status: ['suggested'] }, { silent: true },
  );
  if (!Array.isArray(observations)) return null;
  for (const observation of observations) {
    const suggestion = observation.suggestion;
    if (suggestion?.confidence !== 'partly_measured') continue;
    const text = suggestionGainText(suggestion);
    if (text) return text;
  }
  return null;
}

/**
 * Reads the library's facts about a target.
 *
 * @param targetId The target's id, or null for an object the library does not hold.
 * @returns The facts.
 */
export function useCardLibraryFacts(targetId: string | null): CardLibraryFacts {
  const enabled = targetId !== null;
  const files = useQuery({
    queryKey: ['planetariumCardFrames', targetId],
    queryFn: () => readFrames(targetId as string),
    enabled,
    retry: false,
  });
  const suggestion = useQuery({
    queryKey: [...OBSERVATIONS_QUERY_KEY, 'planetariumCard', targetId],
    queryFn: () => readSuggestion(targetId as string),
    enabled,
    retry: false,
  });
  const availability = useTargetDataAvailabilityQuery();
  const data = targetId === null ? undefined : availability.data?.[targetId];
  return {
    isLoading: enabled && (files.isLoading || suggestion.isLoading || availability.isLoading),
    frames: files.isError ? undefined : files.data,
    hasSpectra: !!data?.hasSpectra,
    hasPhotometry: !!data?.hasPhotometry,
    suggestion: suggestion.isError ? null : suggestion.data ?? null,
  };
}
