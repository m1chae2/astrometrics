/**
 * @file useTonightPackage.ts
 * @description Data hook for tonight's package: its observations in order, each with its status and
 * the frames captured, and the checklist.
 *
 * Backend calls: `plan:current_package` (the package, or null when none was made yet),
 * `plan:add_to_tonight`, `plan:edit_package` (a new order, or without some observations) and
 * `plan:tick_checklist_item`. Each write names the revision the window last read. The `plan:changed`
 * and `observations:changed` events refresh the read (handlers in ui/App.tsx). The read also repeats
 * once a minute, because frames arrive without any event.
 */
import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { ObservationPackage } from '../../common/types/backendTypes';

/** How often the package is read again while the display is open, in milliseconds. */
const PROGRESS_REFRESH_MS = 60_000;

/**
 * Loads tonight's package and offers the changes to it.
 * @return The package (null when none exists), when it was read, the loading and error state, a retry
 *     function, the changes, and the text of a refused change or tick.
 */
export const useTonightPackage = () => {
    const queryClient = useQueryClient();
    // Hidden displays stay mounted, so the minute poll waits until the display is shown.
    const isDisplayActive = useIsDisplayActive();
    const query = useQuery({
        queryKey: TONIGHT_PACKAGE_QUERY_KEY,
        queryFn: () => callBackend('plan:current_package', {}, { silent: true }),
        refetchInterval: isDisplayActive ? PROGRESS_REFRESH_MS : false,
    });
    const [tickError, setTickError] = useState<string | null>(null);
    const [changeError, setChangeError] = useState<string | null>(null);

    /** Keeps the package a write returned, and reads the lists again. */
    const keep = useCallback((saved: ObservationPackage) => {
        queryClient.setQueryData(TONIGHT_PACKAGE_QUERY_KEY, saved);
        void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
    }, [queryClient]);

    /** Adds an observation at the end. Resolves to the package, or null when refused. */
    const addToTonight = useCallback(async (observationId: string): Promise<ObservationPackage | null> => {
        setChangeError(null);
        try {
            const saved = await callBackend('plan:add_to_tonight', { observation_id: observationId }, { silent: true });
            keep(saved);
            return saved;
        } catch (error) {
            setChangeError(`Could not add it to tonight: ${(error as Error).message}`);
            return null;
        }
    }, [keep]);

    /** Saves the order of the observations; one left out is taken out of the package. */
    const setObservationIds = useCallback(async (
        current: ObservationPackage,
        observationIds: string[]
    ): Promise<void> => {
        setChangeError(null);
        try {
            keep(await callBackend(
                'plan:edit_package',
                { package_id: current.id, observation_ids: observationIds, expected_revision: current.revision },
                { silent: true }
            ));
        } catch (error) {
            setChangeError(`Tonight's package was not changed: ${(error as Error).message}`);
            void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
        }
    }, [keep, queryClient]);

    /** Ticks one checklist item. */
    const tickChecklistItem = useCallback(async (current: ObservationPackage, itemId: string): Promise<void> => {
        setTickError(null);
        try {
            keep(await callBackend(
                'plan:tick_checklist_item',
                { package_id: current.id, item_id: itemId, expected_revision: current.revision },
                { silent: true }
            ));
        } catch (error) {
            setTickError(`Your tick was not saved: ${(error as Error).message}`);
            void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
        }
    }, [keep, queryClient]);

    return {
        tonight: query.data ?? null,
        readAt: query.dataUpdatedAt,
        isLoading: query.isLoading,
        error: query.error ? (query.error as Error).message || 'Unknown error' : null,
        retry: () => { void query.refetch(); },
        addToTonight,
        setObservationIds,
        tickChecklistItem,
        tickError,
        changeError,
        dismissChangeError: () => setChangeError(null),
    };
};
