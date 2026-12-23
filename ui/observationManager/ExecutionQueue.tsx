import React, { useState } from 'react';
import { ImagingCard } from './ImagingCard';
import { ChecklistDialog } from './ChecklistDialog';
import { formatAsOfTime } from './observationModel';
import { Observation, ObservationPackage, ObservatoryCapability } from '../common/types/backendTypes';
import { SectionPanel } from '../common/components/SectionPanel';
import { InfoButton } from '../common/components/InfoButton';
import { useCommandAvailability } from '../common/hooks/useCommandAvailability';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { beginImagingSession, pauseImagingSession, stopImagingSession } from '../common/services/sequencerService';
import '../common/styles/panels.css';
import './executionQueue.css';
import './observationManagerLayout.css';
import './queueProgress.css';
import { Button } from '../common/components/Button';

interface Props {
    /** Tonight's package, or null when none exists yet. */
    tonight: ObservationPackage | null;
    /** When the package was read, in milliseconds since 1970. */
    readAt?: number;
    /** Takes an observation out of the package. */
    onRemove: (id: string) => void;
    /** Shows an observation in the editor. */
    onEdit: (observation: Observation) => void;
    /** Id of the observation shown in the editor, or null. Only its card shows the selected look. */
    selectedId?: string | null;
    /** Saves a new order, as the ids of the observations. */
    onReorder: (observationIds: string[]) => void;
    /** Text of a refused change to the package, or null. */
    changeError?: string | null;
    onDismissChangeError?: () => void;
    isLoading?: boolean;
    /** Text of a failed read, or null. */
    loadError?: string | null;
    onRetry?: () => void;
    /** Called with the item id when the user ticks a checklist item. */
    onTickChecklistItem?: (itemId: string) => void;
    /** Text of a refused tick, or null. */
    tickError?: string | null;
}

/**
 * The Execution Queue strip: tonight's observations as cards in a row, with Start Imaging Session,
 * Pause Session and Stop Session. All three command the telescope. While Ekos controls the
 * equipment, Start Imaging Session is greyed and the other two are left out.
 */
export const ExecutionQueue: React.FC<Props> = ({
    tonight, readAt, onRemove, onEdit, onReorder, selectedId = null, changeError = null, onDismissChangeError,
    isLoading = false, loadError = null, onRetry,
    onTickChecklistItem, tickError = null,
}) => {
    const [isChecklistOpen, setIsChecklistOpen] = useState(false);
    /** The Checklist button, so focus can return to it when the dialog closes. */
    const checklistButtonRef = React.useRef<HTMLButtonElement>(null);
    const observations = React.useMemo(() => tonight?.observations ?? [], [tonight]);
    const asOfTime = tonight ? formatAsOfTime(readAt) : null;
    const checklist = tonight?.checklist ?? [];

    /** Closes the checklist dialog and puts focus back on the button that opened it. */
    const closeChecklist = React.useCallback(() => {
        setIsChecklistOpen(false);
        window.setTimeout(() => checklistButtonRef.current?.focus(), 0);
    }, []);

    const [draggedIdx, setDraggedIdx] = useState<number | null>(null);
    const [localQueue, setLocalQueue] = useState<Observation[]>(observations);
    const [isStarting, setIsStarting] = useState(false);
    /** Text of a refused start, shown as an alert until dismissed, or null. */
    const [startError, setStartError] = useState<string | null>(null);
    /** True while the Stop Session confirmation is open. */
    const [isStopConfirmOpen, setIsStopConfirmOpen] = useState(false);
    /** Text of a refused pause or stop, shown as an alert until dismissed, or null. */
    const [stopError, setStopError] = useState<string | null>(null);
    const availability = useCommandAvailability();
    // A session moves the mount and uses the camera, so the app needs command of both.
    const canRunSession = availability.canCommand
        && availability.canCommandCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION);
    const unavailableReason = availability.canCommand
        ? availability.reasonForCapability(ObservatoryCapability.CAPTURE_ORCHESTRATION)
        : availability.reason;
    const canStart = canRunSession && !isStarting && observations.length > 0;

    // Sync local queue when prop changes from outside (e.g. initial load or other users)
    // but only if we are not currently dragging
    React.useEffect(() => {
        if (draggedIdx === null) {
            setLocalQueue(observations);
        }
    }, [observations, draggedIdx]);

    const handleDragStart = (e: React.DragEvent, index: number) => {
        setDraggedIdx(index);
        e.dataTransfer.effectAllowed = "move";

        // Make the item being dragged look lighter
        const target = e.currentTarget as HTMLElement;
        setTimeout(() => {
            target.classList.add('dragging');
        }, 0);
    };

    const handleDragEnd = (e: React.DragEvent) => {
        const target = e.currentTarget as HTMLElement;
        target.classList.remove('dragging');

        setDraggedIdx(null);
        setDraggedIdx(null);
        // Persist the final order to the server
        onReorder(localQueue.map((item) => item.id));
    };

    const handleDragEnter = (e: React.DragEvent, targetIdx: number) => {
        if (draggedIdx === null || draggedIdx === targetIdx) return;

        // Perform the swap in local state
        const newQueue = [...localQueue];
        const [movedItem] = newQueue.splice(draggedIdx, 1);
        newQueue.splice(targetIdx, 0, movedItem);

        const updateState = () => {
            setDraggedIdx(targetIdx);
            setLocalQueue(newQueue);
        };

        // Use View Transition API for smooth layout animations if supported
        if ((document as any).startViewTransition) {
            (document as any).startViewTransition(updateState);
        } else {
            updateState();
        }
    };

    const handleDragOver = (e: React.DragEvent) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
    };

    /**
     * Moves one observation one place earlier or later and saves the new order.
     * @param index The observation's place in the queue now.
     * @param step -1 for earlier, 1 for later.
     */
    const moveEntry = (index: number, step: -1 | 1) => {
        const target = index + step;
        if (target < 0 || target >= localQueue.length) return;
        const next = [...localQueue];
        const [moved] = next.splice(index, 1);
        next.splice(target, 0, moved);
        setLocalQueue(next);
        onReorder(next.map((item) => item.id));
    };

    /** Starts the session. Guarded as well as disabled, so a refused policy never sends the command. */
    const handleStartSession = async () => {
        if (!canStart) return;
        setIsStarting(true);
        setStartError(null);
        try {
            await beginImagingSession();
        } catch (error) {
            setStartError(`Could not start the imaging session: ${error instanceof Error ? error.message : String(error)}`);
        } finally {
            setIsStarting(false);
        }
    };

    /** Pauses the session after the observation now being taken. A refusal is shown to the user. */
    const handlePauseSession = async () => {
        setStopError(null);
        try {
            await pauseImagingSession();
        } catch (error) {
            setStopError(`Could not pause the imaging session: ${error instanceof Error ? error.message : String(error)}`);
        }
    };

    /**
     * Stops the session the way the user picked. A refusal is shown to the user.
     * @param park Whether to park the telescope too.
     */
    const handleStopSession = async (park: boolean) => {
        setIsStopConfirmOpen(false);
        setStopError(null);
        try {
            await stopImagingSession(park);
        } catch (error) {
            setStopError(`${park ? 'Could not park the telescope' : 'Could not stop the imaging session'}: ${error instanceof Error ? error.message : String(error)}`);
        }
    };

    return (
        <SectionPanel
            title="Execution Queue"
            className="execution-queue-panel execution-queue-strip"
            headerContent={
                <span className="queue-header">
                    {isLoading && <span className="queue-header__status" role="status" aria-busy="true">Reading progress</span>}
                    {!isLoading && loadError && (
                        <span className="queue-header__error" role="alert">
                            Could not load progress.
                            <Button size="small" onClick={onRetry}>Try again</Button>
                        </span>
                    )}
                    {!isLoading && !loadError && asOfTime && (
                        <span className="queue-header__status">as of {asOfTime}</span>
                    )}
                    <Button
                        size="small"
                        ref={checklistButtonRef}
                        onClick={() => setIsChecklistOpen(true)}
                    >
                        Checklist ({checklist.length})
                    </Button>
                    <Button
                        variant="primary"
                        size="small"
                        onClick={handleStartSession}
                        disabled={!canStart}
                        aria-disabled={!canStart}
                    >
                        {isStarting ? 'Starting...' : 'Start Imaging Session'}
                    </Button>
                    {canRunSession && (
                        <>
                            <Button size="small" onClick={handlePauseSession}>Pause Session</Button>
                            <Button variant="danger" size="small" onClick={() => setIsStopConfirmOpen(true)}>
                                Stop Session
                            </Button>
                        </>
                    )}
                    {!canRunSession && <InfoButton label="Why unavailable?" text={unavailableReason} />}
                </span>
            }
        >
            {startError && (
                <div className="queue-header__error" role="alert">
                    <span>{startError}</span>
                    <Button size="small" onClick={() => setStartError(null)}>Dismiss</Button>
                </div>
            )}
            {stopError && (
                <div className="queue-header__error" role="alert">
                    <span>{stopError}</span>
                    <Button size="small" onClick={() => setStopError(null)}>Dismiss</Button>
                </div>
            )}
            {changeError && (
                <div className="queue-header__error" role="alert">
                    <span>{changeError}</span>
                    <Button size="small" onClick={onDismissChangeError}>Dismiss</Button>
                </div>
            )}
            <ConfirmDialog
                open={isStopConfirmOpen}
                title="Stop Session"
                message={'Stop Exposures ends the picture being taken now. The telescope keeps following the sky, and guiding goes on. If it is moving to a target, it stops where it is.\n\nPark Telescope also stops guiding and moves the telescope to its park position.\n\nPictures not yet taken stay planned. Start Imaging Session goes on with them.'}
                alternativeLabel="Stop Exposures"
                onAlternative={() => handleStopSession(false)}
                confirmLabel="Park Telescope"
                cancelLabel="Keep Imaging"
                onConfirm={() => handleStopSession(true)}
                onCancel={() => setIsStopConfirmOpen(false)}
            />
            <div className="queue-list">
                {localQueue.length === 0 && (
                    <div className="queue-empty">
                        Nothing is planned for tonight yet. Pick an observation and choose Add to Tonight.
                    </div>
                )}
                {localQueue.map((item, idx) => (
                    <ImagingCard
                        key={item.id}
                        observation={item}
                        onRemove={onRemove}
                        onEdit={() => onEdit(item)}
                        onMoveEarlier={idx > 0 ? () => moveEntry(idx, -1) : undefined}
                        onMoveLater={idx < localQueue.length - 1 ? () => moveEntry(idx, 1) : undefined}
                        isSelected={selectedId === item.id}
                        draggable
                        onDragStart={(e) => handleDragStart(e, idx)}
                        onDragEnd={handleDragEnd}
                        onDragEnter={(e) => handleDragEnter(e, idx)}
                        onDragOver={handleDragOver}
                        className={`imaging-card ${draggedIdx === idx ? 'dragging' : ''}`}
                        style={{
                            viewTransitionName: item.id.replace(/[^a-zA-Z0-9]/g, '_')
                        } as React.CSSProperties}
                    />
                ))}
            </div>
            {isChecklistOpen && (
                <ChecklistDialog
                    items={checklist}
                    hasPackage={tonight !== null}
                    onTick={(itemId) => onTickChecklistItem?.(itemId)}
                    errorMessage={tickError}
                    onClose={closeChecklist}
                />
            )}
        </SectionPanel>
    );
};
