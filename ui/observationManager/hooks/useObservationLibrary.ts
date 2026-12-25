/**
 * @file useObservationLibrary.ts
 * @description Data hooks for the observations: `useObservationLibrary` reads the three lists
 * (Suggested, Planned, Complete) and `useObservationActions` creates, edits and deletes observations.
 *
 * Backend calls: `plan:list_observations` (one call per list, in the order the library returns),
 * `plan:create_observation` (a target name; the backend creates a missing catalog target and refuses an
 * unknown one), `plan:plan_again` and `plan:edit_observation` (with `expected_revision`, so a stale edit
 * is refused). The `observations:changed` socket event refreshes the lists (handler in ui/App.tsx).
 * Refusals are returned as text for the panel to show; they never become empty lists.
 */
import { useCallback, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { OBSERVATIONS_QUERY_KEY, TONIGHT_PACKAGE_QUERY_KEY } from '../../common/queries/observationQueryKeys';
import { plainMessage, revisionConflict } from '../observationModel';
import { inOrder } from './changeQueue';
import { DitherConfig, ExposureRequest, Observation, ObservationTiming } from '../../common/types/backendTypes';

/** The three lists of the library, each in the order the library returned it. */
export interface ObservationLibraryLists {
    suggested: Observation[];
    planned: Observation[];
    complete: Observation[];
}

/**
 * Loads the observation lists. Each list is a request of its own: the past nights take longer the first
 * time, and the plans must not wait for them. Planned also holds the observation being taken now, and
 * Complete the past ones that are missing exposures.
 * @return The lists, the loading and error state, and a retry function.
 */
export const useObservationLibrary = () => {
    const suggested = useQuery({
        queryKey: [...OBSERVATIONS_QUERY_KEY, 'suggested'],
        queryFn: () => callBackend('plan:list_observations', { status: 'suggested', order_by: 'gain' }, { silent: true }),
    });
    const planned = useQuery({
        queryKey: [...OBSERVATIONS_QUERY_KEY, 'planned'],
        queryFn: () => callBackend('plan:list_observations', { status: ['planned', 'running'] }, { silent: true }),
    });
    const complete = useQuery({
        queryKey: [...OBSERVATIONS_QUERY_KEY, 'complete'],
        queryFn: () => callBackend('plan:list_observations', { status: ['complete', 'incomplete'] }, { silent: true }),
    });
    const lists: ObservationLibraryLists = useMemo(() => ({
        suggested: suggested.data ?? [], planned: planned.data ?? [], complete: complete.data ?? [],
    }), [suggested.data, planned.data, complete.data]);
    const error = suggested.error ?? planned.error ?? complete.error;
    return {
        lists,
        isLoading: suggested.isLoading || planned.isLoading,
        isCompleteLoading: complete.isLoading,
        error: error ? (error as Error).message || 'Unknown error' : null,
        retry: () => { void suggested.refetch(); void planned.refetch(); void complete.refetch(); },
    };
};

/** The parts of a plan that the editor sends. */
export interface PlanFields {
    exposures?: ExposureRequest[];
    dither?: DitherConfig;
    /** When to run, sent together with `timing_at`; Soonest has no time. */
    timing?: ObservationTiming;
    timing_at?: string;
}

/**
 * Creates, edits, deletes, dismisses and plans observations again, and starts a suggestion refresh. A
 * refusal (unknown target, revision conflict) is kept as text in `actionError` until dismissed.
 * @return The actions and the refusal text.
 */
export const useObservationActions = () => {
    const queryClient = useQueryClient();
    const [actionError, setActionError] = useState<string | null>(null);

    /** Runs one write and reads the lists again. Resolves to its reply, or null when refused. */
    const write = useCallback(async (
        request: () => Promise<Observation>,
        failureText: string
    ): Promise<Observation | null> => {
        setActionError(null);
        try {
            const saved = await request();
            void queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
            void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
            return saved;
        } catch (error) {
            // A technical failure is not put on screen: the control shows that nothing changed.
            const message = plainMessage(error);
            if (message !== null) setActionError(`${failureText}: ${message}`);
            return null;
        }
    }, [queryClient]);

    /** Plans a target. Resolves to the observation, or null when refused. */
    const createObservation = useCallback((target: string, fields: PlanFields = {}) => write(
        () => callBackend('plan:create_observation', { target, ...fields }, { silent: true }),
        `Could not plan ${target}`
    ), [write]);

    /** Plans the target of an observation again, with the same exposures. */
    const planAgain = useCallback((observation: Observation) => write(
        () => callBackend('plan:plan_again', { observation_id: observation.id }, { silent: true }),
        `Could not plan ${observation.target_id} again`
    ), [write]);

    /** The revision each observation had after its last save here, which the next save builds on. */
    const revisions = useRef<Map<string, number>>(new Map());

    /** Saves a changed plan with the revision the editor last saw. */
    const editObservation = useCallback((
        observationId: string,
        fields: PlanFields,
        expectedRevision: number | undefined
    ) => {
        /** Saves against one revision. */
        const send = (revision: number | undefined) => callBackend(
            'plan:edit_observation',
            { observation_id: observationId, ...fields, expected_revision: revision },
            { silent: true }
        );
        return inOrder(() => write(async () => {
            /** Sends and remembers the revision it gave. */
            const save = async (revision: number | undefined) => {
                const saved = await send(revision);
                if (typeof saved?.revision === 'number') revisions.current.set(observationId, saved.revision);
                return saved;
            };
            const known = revisions.current.get(observationId);
            try {
                return await save(known === undefined ? expectedRevision : Math.max(known, expectedRevision ?? 0));
            } catch (error) {
                // Changed since it was read: once more against the stored revision.
                const current = revisionConflict(error);
                if (typeof current !== 'number') throw error;
                return save(current);
            }
        }, 'Could not save the observation'));
    }, [write]);

    /** Deletes an observation with the revision last seen. */
    const deleteObservation = useCallback((observation: Observation) => write(
        () => callBackend(
            'plan:edit_observation',
            { observation_id: observation.id, delete: true, expected_revision: observation.revision },
            { silent: true }
        ),
        'Could not delete the observation'
    ), [write]);

    /** Dismisses a suggestion, or brings a dismissed one back (Undo). */
    const setSuggestionStatus = useCallback((
        observation: Observation,
        status: 'dismissed' | 'suggested'
    ) => write(
        () => callBackend(
            'plan:edit_observation',
            { observation_id: observation.id, status, expected_revision: observation.revision },
            { silent: true }
        ),
        status === 'dismissed'
            ? `Could not dismiss the suggestion for ${observation.target_id}`
            : `Could not undo the dismissal for ${observation.target_id}`
    ), [write]);

    /** Asks the library to refresh the suggestions. Resolves to true when a refresh started. */
    const refreshSuggestions = useCallback(async (): Promise<boolean> => {
        setActionError(null);
        try {
            const reply = await callBackend('plan:refresh_suggestions', {}, { silent: true });
            if (!reply?.started) {
                setActionError('Could not start a refresh of the suggestions. Try again in a moment.');
                return false;
            }
            return true;
        } catch (error) {
            setActionError(`Could not start a refresh of the suggestions: ${(error as Error).message}`);
            return false;
        }
    }, []);

    return {
        createObservation, planAgain, editObservation, deleteObservation, setSuggestionStatus,
        refreshSuggestions, actionError, dismissActionError: () => setActionError(null),
    };
};
