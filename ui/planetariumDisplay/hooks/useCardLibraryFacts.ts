/**
 * @module useCardLibraryFacts
 * @fileoverview Reads the kept frames of one target, for the Planetarium's information card. The read runs
 * only while the card is open, is kept between openings, and is never polled. When it fails, the card
 * leaves the pictures out.
 */

import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import type { KeptFrame } from '../utils/cardFacts';

/** What the library holds of a target, as far as it could be read. */
export interface CardLibraryFacts {
  /** True while a read with no kept answer is still on its way. */
  isLoading: boolean;
  /** The kept frames (set-aside ones are not among them), or undefined when they could not be read. */
  frames: KeptFrame[] | undefined;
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
  return { isLoading: enabled && files.isLoading, frames: files.isError ? undefined : files.data };
}
