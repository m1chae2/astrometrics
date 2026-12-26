/**
 * @file useObservationDraft.ts
 * @description Holds the editable copy of the picked observation, and the operations the editor
 * panels use on it (add, change or remove an exposure row, change the dither and when it runs). Each operation shows at
 * once, then saves through the `persist` function (a `plan:edit_observation` call with the last seen
 * revision). A refused save puts the previous copy back. Without a `persist` function nothing is saved
 * here: the suggestion was removed, and its form is kept until the user saves it as a new observation.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { DitherConfig, ExposureRequest, Observation, ObservationTiming } from '../../common/types/backendTypes';
import { PlanFields } from './useObservationLibrary';

/** Saves changed parts of a plan; resolves to the saved observation, or null when refused. */
export type PersistPlan = (
    observationId: string,
    fields: PlanFields,
    expectedRevision: number | undefined
) => Promise<Observation | null>;

/**
 * Keeps an editable copy of an observation. The copy resets when a different object is passed.
 * @param selected The observation to edit, or null when none is chosen.
 * @param persist Saves an edit, or undefined when edits are not saved.
 * @return The copy and the edit operations.
 */
export const useObservationDraft = (selected: Observation | null, persist?: PersistPlan) => {
    const [draft, setDraft] = useState<Observation | null>(selected);
    const draftRef = useRef<Observation | null>(selected);

    /** Counts the changes, so an answer to an older one does not undo a newer one on screen. */
    const changes = useRef(0);

    useEffect(() => {
        draftRef.current = selected;
        setDraft(selected);
    }, [selected]);

    /** Shows the changed plan and saves it; restores the previous copy when the save is refused. */
    const apply = useCallback((fields: PlanFields) => {
        const previous = draftRef.current;
        if (!previous) return;
        const next = { ...previous, plan: { ...previous.plan, ...fields } };
        draftRef.current = next;
        setDraft(next);
        if (!persist) return;
        const change = ++changes.current;
        void persist(previous.id, fields, previous.revision).then((saved) => {
            if (change !== changes.current) return;
            const settled = saved ?? previous;
            draftRef.current = settled;
            setDraft(settled);
        });
    }, [persist]);

    /** Applies a change to the exposure rows. */
    const changeRows = useCallback((change: (rows: ExposureRequest[]) => ExposureRequest[]) => {
        apply({ exposures: change(draftRef.current?.plan?.exposures ?? []) });
    }, [apply]);

    /** Adds one exposure row at the end. */
    const addExposure = useCallback((request: ExposureRequest) => {
        changeRows((rows) => [...rows, request]);
    }, [changeRows]);

    /** Replaces the exposure row at an index. */
    const updateExposure = useCallback((index: number, request: ExposureRequest) => {
        changeRows((rows) => rows.map((existing, position) => (position === index ? request : existing)));
    }, [changeRows]);

    /** Removes the exposure row at an index. */
    const removeExposure = useCallback((index: number) => {
        changeRows((rows) => rows.filter((_, position) => position !== index));
    }, [changeRows]);

    /** Replaces all exposure rows. */
    const setExposures = useCallback((rows: ExposureRequest[]) => apply({ exposures: rows }), [apply]);

    /** Replaces the dither setting. */
    const setDither = useCallback((dither: DitherConfig) => apply({ dither }), [apply]);

    /** Replaces when it is to run; both values are saved together. */
    const setTiming = useCallback(
        (timing: ObservationTiming, timingAt: string | null) => apply({ timing, timing_at: timingAt ?? undefined }),
        [apply]
    );

    return { draft, addExposure, updateExposure, removeExposure, setExposures, setDither, setTiming };
};
