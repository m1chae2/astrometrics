/**
 * @file useTonightPackage.ts
 * @description Data hook for tonight's package: its observations in order, each with its status and
 * the frames captured, and the checklist.
 *
 * Backend calls: `plan:current_package` (the package, or null when none was made yet),
 * `plan:add_to_tonight`, `plan:edit_package` (a new order, or without some observations) and
 * `plan:tick_checklist_item`. Each write names the revision the window last read. The `plan:changed`
 * and `observations:changed` events refresh the read (handlers in ui/App.tsx). The read also repeats
 * once a minute, because frames arrive without any event. While a session runs it repeats every 15
 * seconds, and each time the run's job reports progress, so the time left stays right. A hidden
 * display reads nothing.
 *
 * `plan:add_to_tonight` plans the target a second time when the observation already has a night. So an
 * observation that is in tonight's package is never sent, and a second click while the first is still
 * running does nothing.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { ObservationPackage } from '../../common/types/backendTypes';

/** The job type the library records a run as. */
const RUN_JOB_TYPE = 'observation_run';

/** How often the package is read again while the display is open, in milliseconds. */
const PROGRESS_REFRESH_MS = 60_000;

/** How often it is read while a session runs, in milliseconds. */
export const SESSION_REFRESH_MS = 15_000;

/**
 * Reads tonight's package.
 * @return The package, or null when none was made yet.
 */
const readPackage = () => callBackend('plan:current_package', {}, { silent: true });

/**
 * Loads tonight's package and offers the changes to it.
 * @return The package (null when none exists), when it was read, the loading and error state, a retry
 *     function, the changes, and the text of a refused change or tick.
 */
export const useTonightPackage = () => {
    const queryClient = useQueryClient();
    // Hidden displays stay mounted, so the minute poll waits until the display is shown.
    const isDisplayActive = useIsDisplayActive();
    const { activeJobs, session } = useAstrometrics();
    const run = activeJobs.find((job) => job.jobType === RUN_JOB_TYPE);
    const isSessionRunning = !!session?.controlsLocked;
    /** Changes each time the run or the session reports progress, starts or ends. */
    const runProgress = [
        run?.id, run?.progressCurrent, run?.progressTotal, run?.message,
        session?.state, session?.targetId, session?.exposure?.framesTaken,
    ].join('|');
    const query = useQuery({
        queryKey: TONIGHT_PACKAGE_QUERY_KEY,
        queryFn: readPackage,
        // The window is watched while it is not the focused one, so the minute read goes on.
        refetchIntervalInBackground: true,
        refetchInterval: (state) => {
            if (!isDisplayActive) return false;
            // Another program can run a night without a job of the app, so a running observation counts too.
            const isRunning = !!run || isSessionRunning
                || !!state.state.data?.observations?.some((item) => item.status === 'running');
            return isRunning ? SESSION_REFRESH_MS : PROGRESS_REFRESH_MS;
        },
    });
    const { refetch } = query;
    /** The progress the package was last read for. */
    const readProgress = useRef(runProgress);
    useEffect(() => {
        if (!isDisplayActive || readProgress.current === runProgress) return;
        readProgress.current = runProgress;
        void refetch();
    }, [isDisplayActive, runProgress, refetch]);
    const [tickError, setTickError] = useState<string | null>(null);
    const [changeError, setChangeError] = useState<string | null>(null);

    /** Keeps the package a write returned, and reads the lists again. */
    const keep = useCallback((saved: ObservationPackage) => {
        queryClient.setQueryData(TONIGHT_PACKAGE_QUERY_KEY, saved);
        void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
    }, [queryClient]);

    /** Ids of the observations whose add is still running. */
    const adding = useRef<Set<string>>(new Set());

    /**
     * Adds an observation at the end, unless it is in tonight's package already. The package is read
     * first, so one added elsewhere is seen. Resolves to the package, or null when refused or ignored.
     */
    const addToTonight = useCallback(async (observationId: string): Promise<ObservationPackage | null> => {
        if (adding.current.has(observationId)) return null;
        adding.current.add(observationId);
        setChangeError(null);
        try {
            const current = await queryClient.fetchQuery({
                queryKey: TONIGHT_PACKAGE_QUERY_KEY, queryFn: readPackage, staleTime: 0,
            });
            if (current?.observations?.some((item) => item.id === observationId)) return current;
            const saved = await callBackend('plan:add_to_tonight', { observation_id: observationId }, { silent: true });
            keep(saved);
            return saved;
        } catch (error) {
            setChangeError(`Could not add it to tonight: ${(error as Error).message}`);
            return null;
        } finally {
            adding.current.delete(observationId);
        }
    }, [keep, queryClient]);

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
