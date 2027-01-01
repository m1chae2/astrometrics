/**
 * @file useTonightPackage.ts
 * @description Data hook for tonight's package: its observations in order, each with its status and
 * the frames captured.
 *
 * Backend calls: `plan:current_schedule` (the package, or null when none was made yet),
 * `plan:add_to_tonight` and `plan:edit_schedule` (a new order, without some observations, or with new
 * calibration frames of the night's own). Each write names the revision the window last read. The `plan:changed`
 * and `observations:changed` events refresh the read (handlers in ui/App.tsx). The read also repeats
 * once a minute, because frames arrive without any event. While a session runs it repeats every 15
 * seconds, and each time the run's job reports progress, so the time left stays right. A hidden
 * display reads nothing.
 *
 * `plan:add_to_tonight` plans the target a second time when the observation already has a night. So an
 * observation that is in tonight's package is never sent.
 *
 * A change shows at once and is sent after the ones before it. A refused one is taken back.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { ExposureRequest, Observation, ObservationSchedule } from '../../common/types/backendTypes';
import { isCalibrationOnly, plainMessage, revisionConflict } from '../observationModel';
import { inOrder } from './changeQueue';

/** Planning a whole night reads the sky for every target, which takes longer than a plain read. */
const SCHEDULE_TIMEOUT_MS = 60000;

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
const readPackage = () => callBackend('plan:current_schedule', {}, { silent: true });

/** After this long an add says so; a quick answer shows nothing. */
const SLOW_ANSWER_MS = 1000;

/** One change shown before the backend answers: an observation added, or a new order with removals. */
type PendingChange = { key: number } & (
    | { added: Observation; before: string[] }
    | { order: string[]; removed: string[] }
);

/** A change of the night's calibration frames, worked out from the package as it is when it is sent. */
export type DarksChange = (current: ObservationSchedule | null) => {
    /** The whole new list of the night's own calibration rows. */
    calibration: ExposureRequest[];
    /** Observations to take out of the package. */
    remove?: string[];
};

/**
 * Gives the package as it will be. Making a change twice changes nothing more, so an answer that already
 * holds it is left as it is.
 * @param stored The package as last read.
 * @param changes The changes on their way, oldest first.
 * @return The package with them.
 */
export function withChanges(stored: ObservationSchedule | null, changes: PendingChange[]): ObservationSchedule | null {
    if (changes.length === 0) return stored;
    let observations = stored?.observations ?? [];
    for (const change of changes) {
        if ('added' in change) {
            // The backend may have planned the target once more, under a new id.
            const isThere = observations.some((item) => item.id === change.added.id
                || (item.target_id === change.added.target_id && !change.before.includes(item.id)));
            if (!isThere) observations = [...observations, change.added];
        } else {
            const place = (id: string) => (change.order.includes(id) ? change.order.indexOf(id) : change.order.length);
            observations = observations
                .filter((item) => !change.removed.includes(item.id))
                .sort((first, second) => place(first.id) - place(second.id));
        }
    }
    return { ...(stored ?? { id: '', night: '', configuration_id: '', status: 'planned' }), observations } as ObservationSchedule;
}

/**
 * Loads tonight's package and offers the changes to it.
 * @return The package (null when none exists), when it was read, the loading and error state, a retry
 *     function, the changes, how each add stands, and whether the order is being saved.
 */
export const useTonightPackage = () => {
    const queryClient = useQueryClient();
    // Hidden displays stay mounted, so the minute poll waits until the display is shown.
    const isDisplayActive = useIsDisplayActive();
    const { activeJobs, session } = useAstrometrics();
    const run = activeJobs.find((job) => job.job_type === RUN_JOB_TYPE);
    const isSessionRunning = !!session?.controls_locked;
    /** Changes each time the run or the session reports progress, starts or ends. */
    const runProgress = [
        run?.id, run?.progress_current, run?.progress_total, run?.message,
        session?.state, session?.target_id, session?.exposure?.frames_taken,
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
    /** The changes shown on screen that the backend has not answered yet. */
    const [pending, setPending] = useState<PendingChange[]>([]);
    /** Observations whose add is slow to answer, and those whose last add failed. */
    const [addStates, setAddStates] = useState<ReadonlyMap<string, 'adding' | 'failed'>>(new Map());
    /** Observations whose removal failed. */
    const [failedRemovals, setFailedRemovals] = useState<ReadonlySet<string>>(new Set());
    /** Goes up when a change of the order was not saved, so the queue shows the plan's order again. */
    const [orderResets, setOrderResets] = useState(0);
    /** The id an observation got when the backend planned its target once more. */
    const renamed = useRef<Map<string, string>>(new Map());
    const changeCount = useRef(0);

    /** Keeps the package a write returned, and reads the lists again. */
    const keep = useCallback((saved: ObservationSchedule) => {
        queryClient.setQueryData(TONIGHT_PACKAGE_QUERY_KEY, saved);
        void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
    }, [queryClient]);

    /** Ids of the observations whose add is still running. */
    const adding = useRef<Set<string>>(new Set());

    /** Marks how an add stands; null clears it. */
    const markAdd = useCallback((observationId: string, state: 'adding' | 'failed' | null) => {
        setAddStates((previous) => {
            const next = new Map(previous);
            if (state === null) next.delete(observationId);
            else next.set(observationId, state);
            return next;
        });
    }, []);

    /** Reads the package as the backend has it now. */
    const readAgain = useCallback(() => queryClient.fetchQuery({
        queryKey: TONIGHT_PACKAGE_QUERY_KEY, queryFn: readPackage, staleTime: 0,
    }), [queryClient]);

    /**
     * Adds an observation at the end, unless it is in tonight's package already. It shows in the queue at
     * once. The package is read first, so one added elsewhere is seen. A plan changed in the meantime is
     * read again and the add tried once more. Resolves to the package, or null when it failed or is
     * running already.
     */
    const addToTonight = useCallback(async (observation: Observation): Promise<ObservationSchedule | null> => {
        const observationId = observation.id;
        if (adding.current.has(observationId)) return null;
        adding.current.add(observationId);
        markAdd(observationId, null);
        const before = queryClient.getQueryData<ObservationSchedule | null>(TONIGHT_PACKAGE_QUERY_KEY);
        const change: PendingChange = {
            key: ++changeCount.current,
            added: observation,
            before: (before?.observations ?? []).map((item) => item.id),
        };
        setPending((changes) => [...changes, change]);
        const slow = window.setTimeout(() => markAdd(observationId, 'adding'), SLOW_ANSWER_MS);
        /** Says whether a package holds the observation. */
        const holds = (found: ObservationSchedule | null) => !!found?.observations?.some((item) => item.id === observationId);
        /** Sends the add, unless the plan holds it already. */
        const send = async (): Promise<ObservationSchedule> => {
            const current = await readAgain();
            if (current && holds(current)) return current;
            const saved = await callBackend('plan:add_to_tonight', { observation_id: observationId }, { silent: true });
            keep(saved);
            return saved;
        };
        try {
            const saved = await inOrder(async () => {
                try {
                    return await send();
                } catch (error) {
                    if (revisionConflict(error) !== false) return send();
                    // A late answer may still have been done.
                    const current = await readAgain();
                    if (!current || !holds(current)) throw error;
                    return current;
                }
            });
            const members = saved.observations ?? [];
            if (!members.some((item) => item.id === observationId)) {
                const moved = [...members].reverse().find((item) => item.target_id === observation.target_id);
                if (moved) renamed.current.set(observationId, moved.id);
            }
            markAdd(observationId, null);
            return saved;
        } catch {
            markAdd(observationId, 'failed');
            return null;
        } finally {
            window.clearTimeout(slow);
            adding.current.delete(observationId);
            setPending((changes) => changes.filter((item) => item.key !== change.key));
        }
    }, [keep, markAdd, queryClient, readAgain]);

    /**
     * Saves the order of the observations; one left out is taken out of the package. It shows at once. A
     * plan changed in the meantime is read again and the same change made to it.
     */
    const setObservationIds = useCallback(async (
        current: ObservationSchedule,
        observationIds: string[]
    ): Promise<void> => {
        const removed = (current.observations ?? []).map((item) => item.id).filter((id) => !observationIds.includes(id));
        const change: PendingChange = { key: ++changeCount.current, order: observationIds, removed };
        setPending((changes) => [...changes, change]);
        setFailedRemovals(new Set());
        /** Sends the change against the plan as it is now. */
        const send = async (against: ObservationSchedule) => {
            const known = (id: string) => renamed.current.get(id) ?? id;
            const gone = removed.map(known);
            const members = (against.observations ?? []).map((item) => item.id).filter((id) => !gone.includes(id));
            const ordered = observationIds.map(known).filter((id) => members.includes(id));
            keep(await callBackend(
                'plan:edit_schedule',
                {
                    night: against.night,
                    observation_ids: [...ordered, ...members.filter((id) => !ordered.includes(id))],
                    expected_revision: against.revision,
                },
                { silent: true }
            ));
        };
        try {
            await inOrder(async () => {
                const latest = queryClient.getQueryData<ObservationSchedule | null>(TONIGHT_PACKAGE_QUERY_KEY);
                try {
                    await send(latest ?? current);
                } catch (error) {
                    if (revisionConflict(error) === false) throw error;
                    const fresh = await readAgain();
                    if (!fresh) throw error;
                    await send(fresh);
                }
            });
        } catch {
            setOrderResets((count) => count + 1);
            setFailedRemovals(new Set(removed));
            void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
        } finally {
            setPending((changes) => changes.filter((item) => item.key !== change.key));
        }
    }, [keep, queryClient, readAgain]);

    /** True while a change of the darks is on its way. */
    const [isSavingDarks, setIsSavingDarks] = useState(false);

    /**
     * Saves the night's own calibration frames, and takes observations out when asked. Tonight's
     * package is made when there is none. A plan changed in the meantime is read again and the same
     * change made to it.
     * @param change Gives the new rows from the package as it is.
     * @return Null when saved, else the backend's words, or an empty string for a failure with none to show.
     */
    const saveDarks = useCallback(async (change: DarksChange): Promise<string | null> => {
        setIsSavingDarks(true);
        /** Sends the change against the plan as it is now. */
        const send = async () => {
            const current = await readAgain();
            const { calibration, remove = [] } = change(current);
            const members = (current?.observations ?? []).map((item) => item.id);
            const kept = members.filter((id) => !remove.includes(id));
            keep(await callBackend(
                'plan:edit_schedule',
                {
                    ...(current ? { night: current.night, expected_revision: current.revision } : {}),
                    ...(kept.length === members.length ? {} : { observation_ids: kept }),
                    calibration,
                },
                { silent: true }
            ));
        };
        try {
            await inOrder(async () => {
                try {
                    await send();
                } catch (error) {
                    if (revisionConflict(error) === false) throw error;
                    await send();
                }
            });
            return null;
        } catch (error) {
            void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
            return plainMessage(error) ?? '';
        } finally {
            setIsSavingDarks(false);
        }
    }, [keep, queryClient, readAgain]);

    /** How the last Auto schedule or Auto sort stands. */
    const [scheduleState, setScheduleState] = useState<'idle' | 'busy' | 'failed'>('idle');
    /** The order before that change, and the plan it gave. */
    const [scheduled, setScheduled] = useState<{ id: string; revision: number; before: string[] } | null>(null);
    /** The revision of an empty plan that the schedule found nothing for. */
    const [emptyRevision, setEmptyRevision] = useState<number | null>(null);
    const scheduling = useRef(false);

    /**
     * Lets the backend fill tonight's plan, or put it in the best order. A plan changed in the meantime
     * is read again and the call made once more.
     */
    const schedule = useCallback(async (): Promise<void> => {
        if (scheduling.current) return;
        scheduling.current = true;
        setScheduleState('busy');
        setScheduled(null);
        setEmptyRevision(null);
        /** Sends the request. */
        const send = () => inOrder(
            () => callBackend('plan:arrange_schedule', {}, { silent: true, timeoutMs: SCHEDULE_TIMEOUT_MS })
        );
        try {
            const current = await readAgain();
            const before = (current?.observations ?? []).map((item) => item.id);
            let saved: ObservationSchedule | null;
            try {
                saved = await send();
            } catch (error) {
                if (revisionConflict(error) === false) throw error;
                saved = await send();
            }
            if (saved) keep(saved);
            const after = (saved?.observations ?? []).map((item) => item.id);
            // Calibration frames alone leave the night as empty of targets as before.
            if ((saved?.observations ?? []).every(isCalibrationOnly)) setEmptyRevision(saved?.revision ?? -1);
            else if (saved && after.join('|') !== before.join('|')) {
                setScheduled({ id: saved.id, revision: saved.revision ?? 0, before });
            }
            setScheduleState('idle');
        } catch {
            setScheduleState('failed');
        } finally {
            scheduling.current = false;
        }
    }, [keep, readAgain]);

    const shown = query.data ?? null;
    /** The package with the changes that are still on their way. */
    const expected = useMemo(() => withChanges(query.data ?? null, pending), [query.data, pending]);
    /** True while the plan is still as the schedule left it. */
    const canUndo = !!scheduled && shown?.id === scheduled.id && (shown.revision ?? 0) === scheduled.revision;

    /** Puts the old order back, and takes the added targets out again. */
    const undoSchedule = useCallback(async (): Promise<void> => {
        if (!scheduled || !shown) return;
        const members = new Set((shown.observations ?? []).map((item) => item.id));
        setScheduled(null);
        await setObservationIds(shown, scheduled.before.filter((id) => members.has(id)));
    }, [scheduled, shown, setObservationIds]);

    return {
        schedule,
        scheduleState,
        undoSchedule: canUndo ? undoSchedule : null,
        /** True when the schedule found nothing to put in the night, and the plan is still empty. */
        nothingFits: emptyRevision !== null && (shown?.observations ?? []).every(isCalibrationOnly)
            && (shown?.revision ?? -1) === emptyRevision,
        tonight: expected,
        readAt: query.dataUpdatedAt,
        isLoading: query.isLoading,
        error: query.error ? (query.error as Error).message || 'Unknown error' : null,
        retry: () => { void query.refetch(); },
        addToTonight,
        setObservationIds,
        saveDarks,
        addStates,
        failedRemovals,
        /** True while a change is on its way: the times on screen are from before it. */
        isSaving: pending.length > 0 || isSavingDarks,
        orderResets,
    };
};
