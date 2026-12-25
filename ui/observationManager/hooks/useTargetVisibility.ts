/**
 * @file useTargetVisibility.ts
 * @description Hook to fetch and poll where the library's targets are, from the backend, with
 * the telescope's altitude limits. It gives each target's altitude, set time and when it is within
 * the limits. An older backend lists only the targets above the horizon.
 */
import { useBackendFetch } from '../../common/hooks/useBackendFetch';
import { usePollTick } from '../../common/hooks/usePollTick';
import { callBackend } from '../../common/services/backendApi';
import { altitudeLimitsOf, AltitudeLimits } from '../../common/utils/observableText';
import { ObjectVisibility } from '../../common/types/backendTypes';

/** How often to re-poll visible targets, in milliseconds. */
const VISIBILITY_POLL_INTERVAL_MS = 30000;

/** What one read gives. */
interface VisibilityRead {
    targets: ObjectVisibility[];
    limits: AltitudeLimits | null;
}

/**
 * Hook to fetch and poll where the targets are.
 * @param enabled False to ask the backend nothing, when no one reads the answer.
 * @return The targets, the telescope's altitude limits (null when not known), whether the targets
 * were read at least once, and the error text of the last fetch (or null).
 */
export const useTargetVisibility = (enabled = true) => {
    const pollTick = usePollTick(VISIBILITY_POLL_INTERVAL_MS);
    const { data, error } = useBackendFetch<VisibilityRead>(
        async (signal) => {
            if (!enabled) return { targets: [], limits: null };
            const [targets, telescope] = await Promise.all([
                callBackend('astronomy:visible', { all_targets: true }, { timeoutMs: 30000, signal }),
                // Without the limits the rows leave out only the all-night phrases.
                Promise.resolve(callBackend('observatory:get_active_telescope', {}, { signal })).catch(() => undefined),
            ]);
            return { targets: targets ?? [], limits: altitudeLimitsOf(telescope) };
        },
        [pollTick, enabled],
        { errorMessage: 'Failed to load visible targets' }
    );

    return { visibleTargets: data?.targets ?? [], altitudeLimits: data?.limits ?? null, loaded: data !== null, error };
};
