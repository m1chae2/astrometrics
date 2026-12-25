/**
 * @file ObservationManager.tsx
 * @description Main container for the Observation Manager display. The Execution Queue spans the top;
 * under it are the observations (left) and the editor. One
 * observation is picked at a time, in the lists or in the queue, and the editor shows it.
 */
import React from 'react';
import { ObservationLibraryPanel } from './ObservationLibraryPanel';
import { ObservationEditor } from './ObservationEditor';
import { ExecutionQueue } from './ExecutionQueue';
import { useObservationLibrary, useObservationActions } from './hooks/useObservationLibrary';
import { useTonightPackage } from './hooks/useTonightPackage';
import { useLiveGuiding } from './hooks/useLiveGuiding';
import { useTargetVisibility } from './hooks/useTargetVisibility';
import { useObservationDraft } from './hooks/useObservationDraft';
import { refreshNoticeText } from './observationModel';
import { useOptionalAstrometrics } from '../common/context/AstrometricsContext';
import { useTargetContext } from '../common/context/TargetContext';
import { AddTargetModal } from '../common/components/AddTargetModal';
import { createTarget } from '../common/services/targetService';
import { GenericDisplayLayout } from '../common/components/GenericDisplayLayout';
import { useReportModeReady } from '../common/utils/appBootReadiness';
import { Observation } from '../common/types/backendTypes';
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
    const isSessionOn = !!useOptionalAstrometrics()?.session?.controlsLocked;
    const library = useObservationLibrary();
    const tonight = useTonightPackage();
    useReportModeReady('Observation Manager', !tonight.isLoading);
    // The guiding and the setting time matter only while an observation is being taken.
    const isImaging = !!tonight.tonight?.observations?.some((item) => item.status === 'running');
    const guidingNow = useLiveGuiding(isImaging);
    const { visibleTargets, altitudeLimits } = useTargetVisibility(isImaging);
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

    const found = [
        ...library.lists.suggested, ...library.lists.planned, ...library.lists.complete,
        ...(tonight.tonight?.observations ?? []),
    ].find((candidate) => candidate.id === selectedId) ?? null;
    if (found && found !== lastSeen) setLastSeen(found);
    // A suggestion open in the editor can be deleted by a refresh. The refresh event names the
    // removed ids; when it names the open suggestion, keep the form and say so.
    const isOpenSuggestionRemoved = !!selectedId
        && (refreshResult?.deletedObservationIds ?? []).includes(selectedId)
        && pickedSnapshot?.id === selectedId && pickedSnapshot.status === 'suggested';
    const kept = lastSeen?.id === selectedId ? lastSeen : null;
    const shown = found ?? (isOpenSuggestionRemoved ? kept : null) ?? pickedSnapshot;
    const { draft, addExposure, updateExposure, removeExposure, setDither } = useObservationDraft(
        shown,
        isOpenSuggestionRemoved ? undefined : editorActions.editObservation
    );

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

    // Opening with nothing picked: show the first one in the list the panel opens on (Planned), else
    // the first Suggested, else the first Complete, so the editor is never empty. This runs once. It
    // does not change the shared target; only the user's own pick does.
    const defaultChosen = React.useRef(false);
    React.useEffect(() => {
        if (defaultChosen.current || library.isLoading) return;
        const first = library.lists.planned[0] ?? library.lists.suggested[0] ?? library.lists.complete[0];
        if (!first) return;
        defaultChosen.current = true;
        if (selectedId) return;
        setSelectedId(first.id);
        setPickedSnapshot(first);
    }, [library.isLoading, library.lists, selectedId]);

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

    /** Deletes the shown observation (after the editor's confirmation) and clears the selection. */
    const handleDelete = async (observation: Observation) => {
        if (await editorActions.deleteObservation(observation)) {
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

    /** Saves tonight's observations as a new list of ids. */
    const saveTonight = (observationIds: string[]) => {
        if (tonight.tonight) void tonight.setObservationIds(tonight.tonight, observationIds);
    };

    const tonightIds = React.useMemo(
        () => new Set((tonight.tonight?.observations ?? []).map((item) => item.id)),
        [tonight.tonight]
    );

    const tonightLeftS = React.useMemo(() => new Map(
        (tonight.tonight?.observations ?? []).flatMap((item) => (
            item.remaining ? [[item.id, item.remaining.time_s] as const] : []
        ))
    ), [tonight.tonight]);

    return (
        <div className="observation-manager">
            <AddTargetModal
                isOpen={isAddModalOpen}
                onClose={() => setIsAddModalOpen(false)}
                onAdd={handleAddTargetSubmit}
            />
            <div className="observation-manager__queue">
                <ExecutionQueue
                    tonight={tonight.tonight}
                    readAt={tonight.readAt}
                    visibleTargets={visibleTargets}
                    altitudeLimits={altitudeLimits}
                    guidingNow={guidingNow}
                    selectedId={selectedId}
                    onEdit={handleSelect}
                    onRemove={(id) => saveTonight(
                        (tonight.tonight?.observations ?? []).map((item) => item.id).filter((itemId) => itemId !== id)
                    )}
                    onReorder={saveTonight}
                    changeError={tonight.changeError}
                    onDismissChangeError={tonight.dismissChangeError}
                    isLoading={tonight.isLoading}
                    loadError={tonight.error}
                    onRetry={tonight.retry}
                    onTickChecklistItem={(itemId) => {
                        if (tonight.tonight) void tonight.tickChecklistItem(tonight.tonight, itemId);
                    }}
                    tickError={tonight.tickError}
                />
            </div>
            <div className="observation-manager__body">
                <GenericDisplayLayout
                    leftPanel={
                        <ObservationLibraryPanel
                            lists={library.lists}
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
                            onPlanAgain={handlePlanAgain}
                            tonightIds={tonightIds}
                            tonightLeftS={tonightLeftS}
                            isTonightLocked={isSessionOn}
                            onAddToTonight={(observation) => { void tonight.addToTonight(observation.id); }}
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
                            onAddExposure={addExposure}
                            onUpdateExposure={updateExposure}
                            onRemoveExposure={removeExposure}
                            onChangeDither={setDither}
                            onAddToTonight={(observation) => { void tonight.addToTonight(observation.id); }}
                            isTonight={(tonight.tonight?.observations ?? []).some((item) => item.id === selectedId)}
                            onPlanAgain={handlePlanAgain}
                            errorMessage={editorActions.actionError}
                            onDismissError={editorActions.dismissActionError}
                            onDelete={isOpenSuggestionRemoved ? undefined : handleDelete}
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
