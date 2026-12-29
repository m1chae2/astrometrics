/**
 * @file useJobEndWatcher.ts
 * @description Tells a screen when one job it started has ended (see `followJob`).
 */
import { useEffect, useRef } from 'react';
import { followJob, type JobLookup } from '../../services/imaging/followJob';
import type { ProcessingJob } from '../../types/backendTypes';

export type { JobLookup };

/**
 * Calls `onEnded` once with the job when the watched job has completed, failed or been
 * cancelled.
 *
 * @param lookup The job's id or a finder, or `null` to watch nothing. Keep a finder stable (for example with
 *   `useMemo`): a new function starts a new watch.
 * @param onEnded Called with the ended job. The latest function is always used.
 */
export function useJobEndWatcher(
    lookup: JobLookup | null,
    onEnded: (job: ProcessingJob) => void,
): void {
    const onEndedRef = useRef(onEnded);
    useEffect(() => {
        onEndedRef.current = onEnded;
    });

    useEffect(() => (lookup ? followJob(lookup, (job) => onEndedRef.current(job)) : undefined), [lookup]);
}
