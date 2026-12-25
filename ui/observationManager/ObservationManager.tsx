/**
 * @file ObservationManager.tsx
 * @description Main container for the Observation Manager display. The Execution Queue spans the top;
 * under it are the observations (left) and the editor. An observation is in one place: in tonight's
 * queue, or else in the lists. One observation is picked at a time, as a card or a row, and the
 * editor shows it.
 */
import React from 'react';
import { ObservationLibraryPanel } from './ObservationLibraryPanel';
import { ObservationEditor } from './ObservationEditor';
import { ExecutionQueue } from './ExecutionQueue';
import { WeatherPanel } from './WeatherPanel';
import { useObservationLibrary, useObservationActions } from './hooks/useObservationLibrary';
import { useTonightPackage } from './hooks/useTonightPackage';
import { useDeselect } from './hooks/useDeselect';
import { liveCardId } from './liveCard';
import { useIsDisplayActive } from '../common/context/DisplayActiveContext';
import { useObservationDraft } from './hooks/useObservationDraft';
import { refreshNoticeText, targetKey } from './observationModel';
import { useOptionalAstrometrics } from '../common/context/AstrometricsContext';
import { useTargetContext } from '../common/context/TargetContext';
import { AddTargetModal } from '../common/components/AddTargetModal';
import { createTarget } from '../common/services/targetService';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { FrameType, Observation } from '../common/types/backendTypes';
import { useQuery } from '@tanstack/react-query';
import { SUGGESTION_REFRESH_NOTICE_QUERY_KEY, SuggestionRefreshCounts } from '../common/queries/observationQueryKeys';
import { callBackend } from '../common/services/backendApi';
import './observationManager.css';
import './observationManagerLayout.css';

/**
 * Main container for the Observation Manager display.
 */
export const ObservationManager: React.FC = () => {
    const { setSelectedTarget, setPendingTarget, forceReload } = useTargetContext();
    const session = useOptionalAstrometrics()?.session;
    const isSessionOn = !!session?.controlsLocked;
    const library = useObservationLibrary();
    const tonight = useTonightPackage();
    useReportModeReady('Observation Manager', !tonight.isLoading);
    // The newest refresh result, written by App.tsx when `observations:changed` (kind refreshed) arrives.
    const refreshResult = useQuery<(SuggestionRefreshCounts & { receivedAt: number }) | null>({
        queryKey: SUGGESTION_REFRESH_NOTICE_QUERY_KEY,
        queryFn: () => null,
        enabled: false,
        staleTime: Infinity,
    }).data ?? null;
    const refreshNotice = refreshResult ? refreshNoticeText(refreshResult) : null;
    const libraryActions = useObservationActions();
    const editorActions = useObservationActions();

    /** Id of the observation shown in the editor, if any. */
    const [selectedId, setSelectedId] = React.useState<string | null>(null);
    /** The picked observation as last seen, used until a list or the queue contains it. */
    const [pickedSnapshot, setPickedSnapshot] = React.useState<Observation | null>(null);
    const [isAddModalOpen, setIsAddModalOpen] = React.useState(false);

    /** Text after Refresh suggestions started, shown until the result arrives or the next action. */
    const [refreshStartedText, setRefreshStartedText] = React.useState<string | null>(null);
    /** The suggestion last dismissed, offered for Undo. */
    const [dismissed, setDismissed] = React.useState<Observation | null>(null);
    /** The last read copy of the shown observation, kept so the form survives its removal. */
    const [lastSeen, setLastSeen] = React.useState<Observation | null>(null);

    const queued = React.useMemo(() => tonight.tonight?.observations ?? [], [tonight.tonight]);
    /** What the lists show: everything that is not in tonight's queue. */
    const listed = React.useMemo(() => {
        const ids = new Set(queued.map((item) => item.id));
        const targets = new Set(queued.map((item) => targetKey(item.target_id)));
        /** Drops an open observation of a queued target, by id or by name. */
        const open = (item: Observation) => !ids.has(item.id) && !targets.has(targetKey(item.target_id));
        return {
            suggested: library.lists.suggested.filter(open),
            planned: library.lists.planned.filter(open),
            // A past night of a queued target is a record of its own.
            complete: library.lists.complete.filter((item) => !ids.has(item.id)),
        };
    }, [library.lists, queued]);
    // The queue comes first: it has the newest copy of what it holds.
    const found = [
        ...queued, ...library.lists.suggested, ...library.lists.planned, ...library.lists.complete,
    ].find((candidate) => candidate.id === selectedId) ?? null;
    if (found && found !== lastSeen) setLastSeen(found);
    // A suggestion open in the editor can be deleted by a refresh. The refresh event names the
    // removed ids; when it names the open suggestion, keep the form and say so.
    const isOpenSuggestionRemoved = !!selectedId
        && (refreshResult?.deletedObservationIds ?? []).includes(selectedId)
        && pickedSnapshot?.id === selectedId && pickedSnapshot.status === 'suggested';
    const kept = lastSeen?.id === selectedId ? lastSeen : null;
    const shown = found ?? (isOpenSuggestionRemoved ? kept : null) ?? pickedSnapshot;
    const { draft, addExposure, updateExposure, removeExposure, setExposures, setDither, setTiming } =
        useObservationDraft(
        shown,
        isOpenSuggestionRemoved ? undefined : editorActions.editObservation
    );

    // A row changed in the editor shows on its card at once, before the plan is read again.
    const shownPackage = React.useMemo(() => tonight.tonight && {
        ...tonight.tonight,
        observations: (tonight.tonight.observations ?? []).map((item) => (
            draft && item.id === draft.id ? { ...item, plan: draft.plan } : item
        )),
    }, [tonight.tonight, draft]);

    /** Persists a newly created target and re-fetches the list. */
    const handleAddTargetSubmit = async (name: string, ra: string, dec: string) => {
        await createTarget(name, ra, dec);
        forceReload();
    };

    /** Shows an observation in the editor and makes its target the shared one. */
    const handleSelect = (observation: Observation) => {
        setSelectedId(observation.id);
        setPickedSnapshot(observation);
        setPendingTarget(observation.target_id);
        setSelectedTarget(observation.target_id);
    };

    // At the first opening the card being taken is picked, else nothing. Nothing is picked on its own
    // after that. It does not change the shared target; only the user's own pick does.
    const defaultChosen = React.useRef(false);
    React.useEffect(() => {
        if (defaultChosen.current || library.isLoading || tonight.isLoading) return;
        const liveId = liveCardId(
            queued, tonight.tonight?.night_events, isSessionOn ? session?.targetId : null
        );
        const running = queued.find((item) => item.id === liveId);
        defaultChosen.current = true;
        if (!running || selectedId) return;
        setSelectedId(running.id);
        setPickedSnapshot(running);
    }, [library.isLoading, tonight.isLoading, tonight.tonight, queued, isSessionOn, session?.targetId, selectedId]);

    /** The targets whose New Observation request is still running, so a second click cannot start another. */
    const newInFlight = React.useRef<Set<string>>(new Set());

    /**
     * Opens the target's waiting plan, else its suggestion (the library matches names its own way), and
     * plans the target only when it has neither. A second request for a target whose first request is
     * still running (a double click) is ignored, so one gesture never plans a target twice.
     */
    const handleNewObservation = async (targetId: string) => {
        if (newInFlight.current.has(targetId)) return;
        newInFlight.current.add(targetId);
        try {
            let waiting: Observation[];
            try {
                waiting = await callBackend(
                    'plan:list_observations', { target: targetId, status: ['planned', 'suggested'] }, { silent: true }
                );
            } catch {
                waiting = [];
            }
            const existing = waiting.find((candidate) => candidate.status === 'planned') ?? waiting[0];
            const opened = existing ?? await libraryActions.createObservation(targetId);
            if (opened) handleSelect(opened);
        } finally {
            newInFlight.current.delete(targetId);
        }
    };

    /** Plans the target of a past observation again and shows the new one. */
    const handlePlanAgain = async (observation: Observation) => {
        const again = await libraryActions.planAgain(observation);
        if (again) handleSelect(again);
    };

    /** Deletes an observation (after the panel's confirmation), and clears the selection if it was picked. */
    const handleDelete = async (observation: Observation) => {
        if (await editorActions.deleteObservation(observation) && observation.id === selectedId) {
            setSelectedId(null);
            setPickedSnapshot(null);
        }
    };

    /** Saves the form of a removed suggestion as a new observation and shows it. */
    const handleSaveRemoved = async () => {
        if (!draft) return;
        const created = await editorActions.createObservation(draft.target_id, {
            exposures: draft.plan?.exposures ?? [],
            ...(draft.plan?.dither ? { dither: draft.plan.dither } : {}),
        });
        if (created) handleSelect(created);
    };

    /** Dismisses a suggestion and offers Undo. */
    const handleDismiss = async (observation: Observation) => {
        const saved = await libraryActions.setSuggestionStatus(observation, 'dismissed');
        if (saved) setDismissed(saved);
    };

    /** Takes back the last dismissal. */
    const handleUndoDismiss = async () => {
        if (dismissed && await libraryActions.setSuggestionStatus(dismissed, 'suggested')) setDismissed(null);
    };

    /** Asks the library to refresh the suggestions and says it started. */
    const handleRefreshSuggestions = async () => {
        setRefreshStartedText(null);
        if (await libraryActions.refreshSuggestions()) setRefreshStartedText('Refresh started. Changes will appear here.');
    };

    // The started text goes away when the result arrives.
    React.useEffect(() => {
        if (refreshResult) setRefreshStartedText(null);
    }, [refreshResult]);

    /** The exposure row loaded into the Image Planner, of which observation. */
    const [editing, setEditing] = React.useState<{ id: string; index: number } | null>(null);

    const isDisplayActive = useIsDisplayActive();
    const clearSelection = React.useCallback(() => {
        setSelectedId(null);
        setPickedSnapshot(null);
    }, []);
    useDeselect(isDisplayActive && !!selectedId, !!editing && editing.id === selectedId, clearSelection);

    /** Picks the observation and loads one of its rows into the Image Planner. */
    const handleEditRow = (observation: Observation, index: number) => {
        if (observation.id !== selectedId) handleSelect(observation);
        setEditing({ id: observation.id, index });
    };

    // Picking another target leaves the row without saving.
    React.useEffect(() => {
        setEditing((current) => (current && current.id !== selectedId ? null : current));
    }, [selectedId]);

    /** Removes one exposure row; the picked observation shows it at once. */
    const handleRemoveRow = (observation: Observation, index: number) => {
        setEditing(null);
        if (observation.id === selectedId) {
            removeExposure(index);
            return;
        }
        const rows = (observation.plan?.exposures ?? []).filter((_, position) => position !== index);
        void editorActions.editObservation(observation.id, { exposures: rows }, observation.revision);
    };

    /** Saves tonight's observations as a new list of ids. */
    const saveTonight = (observationIds: string[]) => {
        if (tonight.tonight) void tonight.setObservationIds(tonight.tonight, observationIds);
    };

    /** Takes the dark rows out of every observation of tonight that has them. */
    const handleRemoveDarks = async () => {
        for (const item of queued) {
            const rows = item.plan?.exposures ?? [];
            const lights = rows.filter((row) => row.frameType !== FrameType.DARK);
            if (lights.length === rows.length) continue;
            await editorActions.editObservation(item.id, { exposures: lights }, item.revision);
        }
    };

    /**
     * Moves an observation to tonight's queue. A target planned once more gets a new id there, and a
     * selection of the old one goes with it.
     */
    const handleAddToTonight = async (observation: Observation) => {
        const saved = await tonight.addToTonight(observation);
        const members = saved?.observations ?? [];
        if (!saved || selectedId !== observation.id || members.some((item) => item.id === observation.id)) return;
        const moved = [...members].reverse()
            .find((item) => targetKey(item.target_id) === targetKey(observation.target_id));
        if (moved) handleSelect(moved);
    };

    return (
        <div className="observation-manager">
            <AddTargetModal
                isOpen={isAddModalOpen}
                onClose={() => setIsAddModalOpen(false)}
                onAdd={handleAddTargetSubmit}
            />
            <div className="observation-manager__queue">
                <ExecutionQueue
                    tonight={shownPackage}
                    readAt={tonight.readAt}
                    selectedId={selectedId}
                    onEdit={handleSelect}
                    onRemove={(id) => saveTonight(
                        (tonight.tonight?.observations ?? []).map((item) => item.id).filter((itemId) => itemId !== id)
                    )}
                    onReorder={saveTonight}
                    onRemoveDarks={() => { void handleRemoveDarks(); }}
                    onEditRow={handleEditRow}
                    editingRow={editing}
                    isSaving={tonight.isSaving}
                    onSchedule={() => { void tonight.schedule(); }}
                    scheduleState={tonight.scheduleState}
                    onUndoSchedule={tonight.undoSchedule ? () => { void tonight.undoSchedule?.(); } : null}
                    nothingFits={tonight.nothingFits}
                    orderResets={tonight.orderResets}
                    failedRemovals={tonight.failedRemovals}
                    addStates={tonight.addStates}
                    isLoading={tonight.isLoading}
                    loadError={tonight.error}
                    onRetry={tonight.retry}
                />
            </div>
            <div className="observation-manager__body">
                <GenericDisplayLayout
                    leftPanel={
                        <ObservationLibraryPanel
                            lists={listed}
                            isLoading={library.isLoading}
                            isCompleteLoading={library.isCompleteLoading}
                            error={library.error}
                            onRetry={library.retry}
                            selectedObservationId={selectedId}
                            onSelectObservation={handleSelect}
                            onNewObservation={handleNewObservation}
                            onAddTarget={() => setIsAddModalOpen(true)}
                            actionError={libraryActions.actionError}
                            onDismissActionError={libraryActions.dismissActionError}
                            onDismissSuggestion={handleDismiss}
                            draft={draft}
                            onEditRow={handleEditRow}
                            editingRow={editing}
                            onRemoveRow={handleRemoveRow}
                            onDelete={(observation) => { void handleDelete(observation); }}
                            onPlanAgain={handlePlanAgain}
                            isTonightLocked={isSessionOn}
                            addStates={tonight.addStates}
                            onAddToTonight={(observation) => { void handleAddToTonight(observation); }}
                            onRefreshSuggestions={handleRefreshSuggestions}
                            refreshStartedText={refreshStartedText}
                            refreshNotice={refreshNotice}
                            undoNotice={dismissed ? {
                                text: `Dismissed the suggestion for ${dismissed.target_id}.`,
                                onUndo: handleUndoDismiss,
                                onClose: () => setDismissed(null),
                            } : null}
                        />
                    }
                    centerPanel={
                        <ObservationEditor
                            edited={draft}
                            beside={<WeatherPanel tonight={shownPackage} selectedId={selectedId} />}
                            onAddExposure={addExposure}
                            onUpdateExposure={updateExposure}
                            onRemoveExposure={removeExposure}
                            onChangeDither={setDither}
                            onChangeTiming={setTiming}
                            onSetExposures={setExposures}
                            isTonight={queued.some((item) => item.id === selectedId)}
                            onPlanAgain={handlePlanAgain}
                            errorMessage={editorActions.actionError}
                            onDismissError={editorActions.dismissActionError}
                            editingIndex={editing && editing.id === selectedId ? editing.index : null}
                            onEditingIndexChange={(index) => setEditing(
                                index === null || !selectedId ? null : { id: selectedId, index }
                            )}
                            removedNotice={isOpenSuggestionRemoved ? {
                                text: 'The library removed this suggestion because it no longer asks for these frames. Your form is still open.',
                                onSave: handleSaveRemoved,
                            } : null}
                        />
                    }
                />
            </div>
        </div>
    );
};

export default ObservationManager;
