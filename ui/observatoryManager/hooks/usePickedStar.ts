/**
 * @file usePickedStar.ts
 * @description The app's picked object when it is a star and not a library target, such as one picked on the
 * Planetarium. The Mount tab names it, judges its height like a target's and slews to its position.
 */

import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { targetListId, type TargetListEntry } from '../../common/hooks/targetListFiltering';
import { formatStarDisplayName } from '../../common/utils/starDisplayFormat';
import { safeParse } from '../../common/utils/coordinateParsing';

/** A picked star: its id, the name to show and where it is, in degrees. */
export interface PickedStar {
    id: string;
    name: string;
    ra: number;
    dec: number;
}

/** Compares names without underscores, spaces or letter case. */
const nameKey = (name: string): string => name.replace(/[_\s]/g, '').toLowerCase();

/**
 * Reads the picked star.
 * @param selectedId The app's picked object, or null.
 * @param targets The library's targets.
 * @return The star, or null when the pick is a target, not a known star, or still being read.
 */
export function usePickedStar(selectedId: string | null, targets: readonly (TargetListEntry | string)[]): PickedStar | null {
    const isStar = !!selectedId && targets.length > 0 && !targets.some(
        (target) => nameKey(typeof target === 'string' ? target : targetListId(target)) === nameKey(selectedId),
    );
    const { data } = useQuery({
        queryKey: ['pickedStar', selectedId],
        queryFn: async () => (await callBackend('astronomy:get', { star_id: selectedId as string }, { silent: true })) ?? null,
        enabled: isStar,
        retry: false,
    });
    return useMemo(() => {
        if (!isStar || !data || data.id !== selectedId || data.ra == null || data.dec == null) return null;
        return {
            id: selectedId as string,
            name: formatStarDisplayName(String(data.name || data.id)),
            ra: safeParse(data.ra),
            dec: safeParse(data.dec, false),
        };
    }, [isStar, data, selectedId]);
}
