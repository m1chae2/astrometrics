import React, { useState } from 'react';
import { EarlyEnd, formatTotalTime, ImagingCard, liveText } from './ImagingCard';
import { ChecklistDialog } from './ChecklistDialog';
import { formatAsOfTime, GuidingNow, hasExposures, nextSetTime, targetKey } from './observationModel';
import type { ObservingSession } from '../common/hooks/useObservingSession';
import { AltitudeLimits } from '../common/utils/observableText';
import { ObjectVisibility, Observation, ObservationPackage } from '../common/types/backendTypes';
import { SectionPanel } from '../common/components/SectionPanel';
import { useAstrometrics } from '../common/context/AstrometricsContext';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import {
    beginImagingSession, pauseImagingSession, skipImagingTarget, stopImagingSession,
} from '../common/services/sequencerService';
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
    /** Where the targets are, with when each sets or leaves the altitude limits. */
    visibleTargets?: ObjectVisibility[];
    /** The telescope's altitude limits, or null when they are not known. */
    altitudeLimits?: AltitudeLimits | null;
    /** How the guiding is now, or null when nothing guides. */
    guidingNow?: GuidingNow | null;
}

/**
 * Writes the line of the title bar about time, from the totals the backend sends with the session.
 * A backend that does not send the time left for an observation gets the time the package was read.
 * @param observations Tonight's observations.
 * @param readAt When the package was read, in milliseconds since 1970.
 * @param session The session, with tonight's totals.
 * @return Text such as "Done about 2:40 AM" or "6 h 10 min planned", or null to show nothing.
 */
function queueTimeText(
    observations: Observation[], readAt: number | undefined, session: ObservingSession | null
): string | null {
    if (observations.length === 0) return null;
    if (observations.every((item) => item.remaining === undefined)) {
        const asOfTime = formatAsOfTime(readAt);
        return asOfTime ? `as of ${asOfTime}` : null;
    }
    if (session?.nightEndsAt) {
        const doneAt = new Date(session.nightEndsAt);
        return `Done about ${doneAt.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
    }
    return session?.nightLeftS ? `${formatTotalTime(session.nightLeftS)} planned` : null;
}

/**
 * Says which limit a target leaves through. A target still rising at that moment (its next transit
 * is less than 12 hours later) can only leave above the maximum altitude.
 * @param target The library's answer for the target.
 * @param leavesAt When it leaves the limits, in milliseconds since 1970.
 * @param limits The telescope's altitude limits, or null when they are not known.
 * @return "Too high" or "Too low".
 */
function leavingReason(target: ObjectVisibility, leavesAt: number, limits: AltitudeLimits | null): string {
    if (!limits || limits.max >= 90) return 'Too low';
    const transit = nextSetTime(target.transit_utc, new Date(leavesAt));
    return transit !== null && transit - leavesAt < 12 * 60 * 60 * 1000 ? 'Too high' : 'Too low';
}

/**
 * Says how long before its end a target leaves the altitude limits, or sets for an older backend.
 * @param observation The observation being taken.
 * @param visibleTargets Where the targets are.
 * @param limits The telescope's altitude limits, or null when they are not known.
 * @param readAt When the time left was read, in milliseconds since 1970.
 * @return The missing time in seconds and why, or null when there is time enough or it is not known.
 */
function endsEarly(
    observation: Observation, visibleTargets: ObjectVisibility[], limits: AltitudeLimits | null,
    readAt: number | undefined
): EarlyEnd | null {
    if (observation.status !== 'running' || !observation.remaining) return null;
    const key = targetKey(observation.target_id);
    const target = visibleTargets.find((candidate) => targetKey(candidate.id) === key);
    if (!target) return null;
    const from = readAt || Date.now();
    // Undefined from an older backend, null when it does not leave or is not within the limits.
    let endsAt: number | null = null;
    if (target.observable_until === undefined) {
        endsAt = nextSetTime(target.set_utc, new Date(from));
    } else if (!target.observable_from && target.observable_until) {
        endsAt = Date.parse(target.observable_until);
    }
    if (endsAt === null) return null;
    const short = (from + observation.remaining.time_s * 1000 - endsAt) / 1000;
    // Less than a minute short is inside the error of the estimate.
    if (short < 60) return null;
    const reason = target.observable_until === undefined ? 'Sets' : leavingReason(target, endsAt, limits);
    return { reason, seconds: short };
}

/**
 * The Execution Queue strip: tonight's observations as cards in a row, with Start, Pause, Next
 * target, Stop and Park. The backend says which of the buttons are on, so the desktop app and a
 * phone grey out the same ones. Next target and Stop ask first; Park acts at once. Park and Stop
 * stay on while the backend has not reported the session.
 *
 * The title bar says when a running session will be done, or how long tonight's plan is. Both add up
 * the time left that the library gives for each observation that is not complete.
 */
export const ExecutionQueue: React.FC<Props> = ({
    tonight, readAt, onRemove, onEdit, onReorder, selectedId = null, changeError = null, onDismissChangeError,
    isLoading = false, loadError = null, onRetry,
    onTickChecklistItem, tickError = null, visibleTargets = [], altitudeLimits = null, guidingNow = null,
}) => {
    const [isChecklistOpen, setIsChecklistOpen] = useState(false);
    /** The Checklist button, so focus can return to it when the dialog closes. */
    const checklistButtonRef = React.useRef<HTMLButtonElement>(null);
    const observations = React.useMemo(() => tonight?.observations ?? [], [tonight]);
    const checklist = tonight?.checklist ?? [];

    /** Closes the checklist dialog and puts focus back on the button that opened it. */
    const closeChecklist = React.useCallback(() => {
        setIsChecklistOpen(false);
        window.setTimeout(() => checklistButtonRef.current?.focus(), 0);
    }, []);

    const [draggedIdx, setDraggedIdx] = useState<number | null>(null);
    const [localQueue, setLocalQueue] = useState<Observation[]>(observations);
    const [isStarting, setIsStarting] = useState(false);
    /** The button whose question is open, or null. */
    const [asking, setAsking] = useState<'skip' | 'stop' | null>(null);
    /** Text of a refused button, shown as an alert until dismissed, or null. */
    const [actionError, setActionError] = useState<string | null>(null);
    const { session = null } = useAstrometrics();
    const can = session?.can ?? { start: false, pause: false, skip: false, stop: true, park: true };
    const timeText = queueTimeText(observations, readAt, session);
    /** While a session runs or is paused, tonight's order and exposures cannot change. */
    const isLocked = !!session?.controlsLocked;
    /** The target shown when Next target was pressed, so a late confirm cannot end another one. */
    const [skipTargetId, setSkipTargetId] = useState<string | null>(null);
    /** The id of the card of the target the session is on, if any. */
    const liveId = observations.find(
        (item) => item.target_id === session?.targetId && item.status !== 'complete'
    )?.id;
    // A night that the app did not send matches no card, so its target is named here.
    const unmatchedText = session?.controlsLocked && !liveId && session.targetName
        ? [session.targetName, liveText(session, true)].filter(Boolean).join(' · ')
        : null;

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

    /**
     * Sends one button of the session. A refusal is shown to the user.
     * @param action The call to make.
     * @param failure What could not be done, to start the message with.
     */
    const send = async (action: () => Promise<void>, failure: string) => {
        setAsking(null);
        setActionError(null);
        try {
            await action();
        } catch (error) {
            setActionError(`${failure}: ${error instanceof Error ? error.message : String(error)}`);
        }
    };

    /** Starts the session, or goes on with it after a pause. */
    const handleStart = async () => {
        setIsStarting(true);
        await send(beginImagingSession, 'Could not start');
        setIsStarting(false);
    };

    let startLabel = session?.state === 'paused' ? 'Resume' : 'Start';
    if (isStarting) startLabel = 'Starting...';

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
                    {!isLoading && !loadError && timeText && (
                        <span className="queue-header__status">{timeText}</span>
                    )}
                    <Button
                        size="small"
                        ref={checklistButtonRef}
                        onClick={() => setIsChecklistOpen(true)}
                    >
                        Checklist ({checklist.length})
                    </Button>
                    <Button variant="primary" size="small" onClick={handleStart} disabled={!can.start || isStarting}>
                        {startLabel}
                    </Button>
                    <Button
                        size="small"
                        onClick={() => send(pauseImagingSession, 'Could not pause')}
                        disabled={!can.pause}
                    >
                        {session?.state === 'pausing' ? 'Pausing after this picture' : 'Pause'}
                    </Button>
                    <Button size="small" onClick={() => { setSkipTargetId(session?.targetId ?? null); setAsking('skip'); }} disabled={!can.skip}>
                        Next target
                    </Button>
                    <Button variant="danger" size="small" onClick={() => setAsking('stop')} disabled={!can.stop}>
                        Stop
                    </Button>
                    <Button
                        variant="danger"
                        size="small"
                        onClick={() => send(() => stopImagingSession(true), 'Could not park the telescope')}
                        disabled={!can.park}
                    >
                        Park
                    </Button>
                </span>
            }
        >
            {unmatchedText && <div className="queue-header__status">{unmatchedText}</div>}
            {session?.message && !session.failed && (
                <div className="queue-header__status" role="status">{session.message}</div>
            )}
            {session?.failed && !actionError && (
                <div className="queue-header__error" role="alert">
                    <span>{`The session failed: ${session.message}`}</span>
                </div>
            )}
            {actionError && (
                <div className="queue-header__error" role="alert">
                    <span>{actionError}</span>
                    <Button size="small" onClick={() => setActionError(null)}>Dismiss</Button>
                </div>
            )}
            {changeError && (
                <div className="queue-header__error" role="alert">
                    <span>{changeError}</span>
                    <Button size="small" onClick={onDismissChangeError}>Dismiss</Button>
                </div>
            )}
            <ConfirmDialog
                open={asking === 'skip'}
                title="Next target"
                message={`${session?.targetName ?? 'This target'} ends for tonight, and ${session?.nextTargetName ?? 'the next target'} starts.`}
                confirmLabel="Next target"
                cancelLabel="Keep imaging"
                onConfirm={() => send(() => skipImagingTarget(skipTargetId), 'Could not go to the next target')}
                onCancel={() => setAsking(null)}
            />
            <ConfirmDialog
                open={asking === 'stop'}
                title="Stop"
                message="The picture being taken ends now. Pictures not yet taken stay planned."
                confirmLabel="Stop"
                cancelLabel="Keep imaging"
                onConfirm={() => send(() => stopImagingSession(false), 'Could not stop')}
                onCancel={() => setAsking(null)}
            />
            <div className="queue-list">
                {localQueue.length === 0 && (
                    <div className="queue-empty">Nothing planned for tonight</div>
                )}
                {localQueue.map((item, idx) => (
                    <ImagingCard
                        key={item.id}
                        observation={item}
                        guidingNow={guidingNow}
                        live={item.id === liveId ? session : null}
                        earlyEnd={endsEarly(item, visibleTargets, altitudeLimits, readAt)}
                        onRemove={onRemove}
                        onEdit={() => onEdit(item)}
                        onMoveEarlier={idx > 0 ? () => moveEntry(idx, -1) : undefined}
                        onMoveLater={idx < localQueue.length - 1 ? () => moveEntry(idx, 1) : undefined}
                        isSelected={selectedId === item.id}
                        isLocked={isLocked}
                        draggable={!isLocked}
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
