/**
 * Description: The alignment attempts of one past night.
 * Reads how the equipment did that night (`performance:get`) and lists its plate solves, target by
 * target, in the order they were made. A night without alignments has none.
 */

import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { AlignmentAttempt } from '../../common/types/backendTypes';
import { nightPerformanceQuery } from './nightPerformanceQuery';

/** What the hook returns. */
export interface NightAlignmentAttempts {
    /** The night's attempts, oldest first. Empty while loading, on error, or when the night has none. */
    attempts: AlignmentAttempt[];
    /** True while the night is loading. */
    isLoading: boolean;
    /** True when the read failed. */
    isError: boolean;
}

/**
 * Reads the alignment attempts of one night.
 *
 * @param nightId The night, such as "2026-11-04", or null to read nothing (Live).
 * @returns The attempts and the loading and error flags.
 */
export function useNightAlignmentAttempts(nightId: string | null): NightAlignmentAttempts {
    const nightQuery = useQuery({ ...nightPerformanceQuery(nightId ?? ''), enabled: nightId !== null });
    const attempts = useMemo(
        () => (nightQuery.data?.alignments ?? [])
            .flatMap((alignment) => alignment.attempts ?? [])
            .sort((first, second) => (first.timestamp ?? 0) - (second.timestamp ?? 0)),
        [nightQuery.data],
    );
    if (nightId === null) return { attempts: [], isLoading: false, isError: false };
    return { attempts, isLoading: nightQuery.isLoading, isError: nightQuery.isError };
}
