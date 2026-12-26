/**
 * @module useCardStar
 * @fileoverview Reads the library's record of the star on the Planetarium's information card. The read runs
 * only while the card is open and is kept between openings. A star the library does not hold, or a failed
 * read, gives null: the card then shows what the sky map knows.
 */

import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import type { Spectrum } from '../../common/types/backendTypes';

/**
 * Reads one star.
 *
 * @param starId The star's id, or null when the card shows no star.
 * @returns The record, and whether the first read is still on its way.
 */
export function useCardStar(starId: string | null): { star: Spectrum | null; isLoading: boolean } {
  const query = useQuery({
    queryKey: ['planetariumCardStar', starId],
    queryFn: async () => (await callBackend('astronomy:get', { star_id: starId as string }, { silent: true })) ?? null,
    enabled: starId !== null,
    retry: false,
  });
  return { star: query.data ?? null, isLoading: starId !== null && query.isLoading };
}
