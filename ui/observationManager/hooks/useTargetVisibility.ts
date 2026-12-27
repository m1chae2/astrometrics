/**
 * @file useTargetVisibility.ts
 * @description Hook to fetch and poll where the library's targets are, from the backend. It gives
 * each target's altitude, set time and when in the night it can be observed. An older backend lists
 * only the targets above the horizon.
 */
import { useBackendFetch } from '../../common/hooks/useBackendFetch';
import { usePollTick } from '../../common/hooks/usePollTick';
import { callBackend } from '../../common/services/backendApi';
import { ObjectVisibility } from '../../common/types/backendTypes';

/** How often to re-poll visible targets, in milliseconds. */
const VISIBILITY_POLL_INTERVAL_MS = 30000;

/**
 * Hook to fetch and poll where the targets are.
 * @param enabled False to ask the backend nothing, when no one reads the answer.
 * @return The targets, whether they were read at least once, and the error text of the last fetch
 * (or null).
 */
export const useTargetVisibility = (enabled = true) => {
    const pollTick = usePollTick(VISIBILITY_POLL_INTERVAL_MS);
    const { data, error } = useBackendFetch<ObjectVisibility[]>(
        async (signal) => {
            if (!enabled) return [];
            return (await callBackend('astronomy:visible', { all_targets: true }, { timeoutMs: 30000, signal })) ?? [];
        },
        [pollTick, enabled],
        { errorMessage: 'Failed to load visible targets' }
    );

    return { visibleTargets: data ?? [], loaded: data !== null, error };
};
