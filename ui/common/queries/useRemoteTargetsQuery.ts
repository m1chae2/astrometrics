import { useQuery } from '@tanstack/react-query';
import { scanRemoteTargets, type RemoteScanResponse } from '../services/imaging/ingestionService';

/** How often (ms) the observatory computer is scanned while it answers. */
export const REMOTE_SCAN_INTERVAL_MS = 30000;

/**
 * How often (ms) the scan repeats while the last answer said the observatory computer is not
 * reachable. An offline computer is a status, not a fault, and each scan of it takes seconds in the
 * backend. Five minutes is ten normal intervals: slow enough to stop the repeated waits, and short
 * enough that a computer switched on is noticed without the user asking. The Refresh button, and
 * any other call to `refetch`, scans at once, and the first reachable answer returns the pace
 * to normal.
 */
export const REMOTE_SCAN_OFFLINE_INTERVAL_MS = 300000;

/**
 * Picks the wait before the next scan from the last answer.
 *
 * @param {RemoteScanResponse | undefined} data The last scan answer, if any.
 * @returns {number} The wait in milliseconds.
 */
export const remoteScanInterval = (data: RemoteScanResponse | undefined): number =>
    data?.reachable === false ? REMOTE_SCAN_OFFLINE_INTERVAL_MS : REMOTE_SCAN_INTERVAL_MS;

/**
 * Shared, periodically-refreshed query for the remote telescope's
 * available image folders.
 *
 * Replaces RemoteStatusContext's previous hand-rolled 30-second polling
 * loop with the query library's built-in refetch interval, while keeping
 * the same one-shared-poll-for-all-consumers behavior. While the
 * observatory computer is known to be unreachable, the scan slows to once
 * every five minutes (see `REMOTE_SCAN_OFFLINE_INTERVAL_MS`).
 *
 * @returns {import('@tanstack/react-query').UseQueryResult} The remote targets query result.
 */
export const useRemoteTargetsQuery = () =>
    useQuery({
        queryKey: ['remoteTargets'],
        queryFn: scanRemoteTargets,
        refetchInterval: (query) => remoteScanInterval(query.state.data),
        // Equal to the poll interval, so a display coming back into view does
        // not start an extra folder scan.
        staleTime: REMOTE_SCAN_INTERVAL_MS,
        refetchOnWindowFocus: false,
    });
