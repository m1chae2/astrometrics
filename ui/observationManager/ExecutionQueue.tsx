/**
 * @file ExecutionQueue.tsx
 * @description The Observation Schedule row: tonight's cards in the order they run, the night's times at
 * its two ends and the buttons of the session. A finished target has no card here; the Complete tab lists
 * it. It stays in the night's plan, and a new order still names it.
 */
import React, { useState } from 'react';
import { DarksCard, formatTotalTime, ImagingCard } from './ImagingCard';
import { NightPanel } from './NightPanel';
import { GapCard } from './GapCard';
import { SetupCard } from './SetupCard';
import { liveCardId } from './liveCard';
import { beforeTargets } from './nightEvents';
import { darkLines, formatAsOfTime, plainMessage } from './observationModel';
import type { ObservingSession } from '../common/hooks/useObservingSession';
import { Observation, ObservationSchedule } from '../common/types/backendTypes';
import { SectionPanel } from '../common/components/SectionPanel';
import { useAstrometrics } from '../common/context/AstrometricsContext';
import { tellRefusal } from '../common/utils/sessionFailures';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import {
    beginImagingSession, pauseImagingSession, skipImagingTarget, stopImagingSession,
} from '../common/services/sequencerService';
import '../common/styles/panels.css';
import './executionQueue.css';
import './observationManagerLayout.css';
import './queueProgress.css';
import { Button } from '../common/components/Button';

/** How near an end of the row a dragged card scrolls it, and by how much. */
const SCROLL_EDGE_PX = 40;
const SCROLL_STEP_PX = 20;

interface Props {
    /** Tonight's package, or null when none exists yet. */
    tonight: ObservationSchedule | null;
    /** When the package was read, in milliseconds since 1970. */
    readAt?: number;
    /** Takes an observation out of the package. */
    onRemove: (id: string) => void;
    /** Takes the dark rows out of every observation of tonight. */
    onRemoveDarks?: () => void;
    /** Loads an exposure row of an observation into the Image Planner. */
    onEditRow?: (observation: Observation, index: number) => void;
    /** The exposure row loaded into the Image Planner, or null. */
    editingRow?: { id: string; index: number } | null;
    /** Shows an observation in the editor. */
    onEdit: (observation: Observation) => void;
    /** Id of the observation shown in the editor, or null. Only its card shows the selected look. */
    selectedId?: string | null;
    /** Saves a new order, as the ids of the observations. */
    onReorder: (observationIds: string[]) => void;
    /** True while a new order or a removal is being saved. */
    isSaving?: boolean;
    /** Goes up when a change of the order was not saved, so the plan's order shows again. */
    orderResets?: number;
    /** Observations whose removal was refused: their button offers to try again. */
    failedRemovals?: ReadonlySet<string>;
    /** Observations whose add is slow to answer. */
    addStates?: ReadonlyMap<string, 'adding' | 'failed'>;
    /** Fills tonight's plan, or puts it in the best order. Left out, the button is not shown. */
    onSchedule?: () => void;
    scheduleState?: 'idle' | 'busy' | 'failed';
    /** Takes back the last schedule or sort, or null when the plan changed since. */
    onUndoSchedule?: (() => void) | null;
    /** True when the schedule found nothing to put in the night. */
    nothingFits?: boolean;
    isLoading?: boolean;
    /** Text of a failed read, or null. */
    loadError?: string | null;
    onRetry?: () => void;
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
    if (session?.night_ends_at) {
        const doneAt = new Date(session.night_ends_at);
        return `Done about ${doneAt.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
    }
    return session?.night_left_s ? `${formatTotalTime(session.night_left_s)} planned` : null;
}

/**
 * Says whether a target has a card in the row. A finished one has none, unless the session is still on it.
 * @param item The observation.
 * @param liveId The id of the card under way, if any.
 * @return True when its card is shown.
 */
function hasCard(item: Observation, liveId: string | undefined): boolean {
    return item.status !== 'complete' || item.id === liveId;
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
    tonight, readAt, onRemove, onEdit, onReorder, selectedId = null, isSaving = false, orderResets = 0, failedRemovals, addStates,
    onSchedule, scheduleState = 'idle', onUndoSchedule = null, nothingFits = false,
    isLoading = false, loadError = null, onRetry,
    onRemoveDarks, onEditRow, editingRow = null,
}) => {
    const observations = React.useMemo(() => tonight?.observations ?? [], [tonight]);

    const [draggedIdx, setDraggedIdx] = useState<number | null>(null);
    const [localQueue, setLocalQueue] = useState<Observation[]>(observations);
    /** The button whose question is open, or null. */
    const [asking, setAsking] = useState<'skip' | 'stop' | null>(null);
    const { session = null } = useAstrometrics();
    const can = session?.can ?? { start: false, pause: false, skip: false, stop: true, park: true };
    const timeText = queueTimeText(observations, readAt, session);
    /** While a session runs or is paused, tonight's order and exposures cannot change. */
    const isLocked = !!session?.controls_locked;
    /** The target shown when Next target was pressed, so a late confirm cannot end another one. */
    const [skipTargetId, setSkipTargetId] = useState<string | null>(null);
    const darks = tonight?.night_darks ?? [];
    /** What the session does with the darks: it names them "Darks". */
    let darkState: 'waiting' | 'taking' | null = null;
    const isDarks = session?.target_name === 'Darks';
    // Named with nothing going on, the darks were not taken.
    if (isDarks && session.state !== 'idle') darkState = session.state === 'paused' ? 'waiting' : 'taking';
    /** The id of the card under way, if any. None while the dark frames are taken. */
    const liveId = darkState ? undefined : liveCardId(observations, tonight?.night_events, session?.target_id);
    // Takes the plan's order, except while a card is being dragged. A change that was not saved takes
    // it again.
    React.useEffect(() => {
        if (draggedIdx === null) {
            setLocalQueue(observations);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps -- a drag that ends takes no order by itself
    }, [observations, orderResets]);

    /** The gap and setup before each target. */
    const before = beforeTargets(tonight?.night_events, observations);
    /** The darkness left after the last target, or nothing. */
    const darkLeft = tonight?.night_events?.find((event) => event.kind === 'dark');
    /** Which event runs now, so the row can follow it. */
    const runningKey = (tonight?.night_events ?? [])
        .filter((event) => event.state === 'running')
        .map((event) => `${event.kind}:${event.observation_id}`)
        .join();

    /** True from a drop on the strip until the drag ends, so a drag given up changes nothing. */
    const wasDropped = React.useRef(false);
    /** The scrolling row of cards. */
    const listRef = React.useRef<HTMLDivElement>(null);
    // The running event scrolls into view when it changes.
    React.useEffect(() => {
        if (!runningKey) return;
        listRef.current
            ?.querySelector('[data-running="true"], [aria-current="step"]')
            ?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }, [runningKey]);
    // While the session waits for the darks, their card says what to do, so it is brought into view.
    React.useEffect(() => {
        if (darkState !== 'waiting') return;
        listRef.current
            ?.querySelector('[role="group"][aria-label="Darks"]')
            ?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }, [darkState, darks.length]);
    /** Where a card was just moved to by keyboard, read out once. */
    const [movedText, setMovedText] = useState('');
    /** The card to focus after a move by keyboard. */
    const movedId = React.useRef<string | null>(null);

    React.useEffect(() => {
        if (movedId.current === null) return;
        const cards = listRef.current?.querySelectorAll<HTMLElement>('.imaging-card') ?? [];
        cards[localQueue.filter((item) => hasCard(item, liveId)).findIndex((item) => item.id === movedId.current)]
            ?.focus();
        movedId.current = null;
    }, [localQueue, liveId]);

    /**
     * Saves an order with one call. Every observation of the plan is sent, so that none leaves the night:
     * one added since the order was taken goes at the end.
     * @param order The cards as shown.
     */
    const saveOrder = (order: Observation[]) => {
        const planned = observations.map((item) => item.id);
        const ids = order.map((item) => item.id).filter((id) => planned.includes(id));
        const all = [...ids, ...planned.filter((id) => !ids.includes(id))];
        if (all.join('|') !== planned.join('|')) onReorder(all);
    };

    const handleDragStart = (e: React.DragEvent, index: number) => {
        wasDropped.current = false;
        setDraggedIdx(index);
        e.dataTransfer.effectAllowed = 'move';
    };

    const handleDragEnd = () => {
        setDraggedIdx(null);
        if (!wasDropped.current) setLocalQueue(observations);
    };

    const handleDrop = (e: React.DragEvent) => {
        e.preventDefault();
        if (draggedIdx === null) return;
        wasDropped.current = true;
        saveOrder(localQueue);
    };

    const handleDragEnter = (targetIdx: number) => {
        if (draggedIdx === null || draggedIdx === targetIdx) return;

        // Show at once where the card will land.
        const newQueue = [...localQueue];
        const [movedItem] = newQueue.splice(draggedIdx, 1);
        newQueue.splice(targetIdx, 0, movedItem);
        setDraggedIdx(targetIdx);
        setLocalQueue(newQueue);
    };

    const handleDragOver = (e: React.DragEvent) => {
        if (draggedIdx === null) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const list = listRef.current;
        if (!list) return;
        // The row scrolls while a card is held near one of its ends.
        const { left, right } = list.getBoundingClientRect();
        if (e.clientX > right - SCROLL_EDGE_PX) list.scrollLeft += SCROLL_STEP_PX;
        else if (e.clientX < left + SCROLL_EDGE_PX) list.scrollLeft -= SCROLL_STEP_PX;
    };

    /**
     * Moves one card one place earlier or later, by keyboard, and saves the new order.
     * @param index The observation's place now, counting those with no card.
     * @param step -1 for earlier, 1 for later.
     */
    const moveEntry = (index: number, step: -1 | 1) => {
        let target = index + step;
        // A finished target has no card, so the move passes over it.
        while (localQueue[target] && !hasCard(localQueue[target], liveId)) target += step;
        if (target < 0 || target >= localQueue.length) return;
        const next = [...localQueue];
        const [moved] = next.splice(index, 1);
        next.splice(target, 0, moved);
        movedId.current = moved.id;
        setLocalQueue(next);
        const shown = next.filter((item) => hasCard(item, liveId));
        setMovedText(`${moved.target_id} is now ${shown.indexOf(moved) + 1} of ${shown.length}`);
        saveOrder(next);
    };

    /**
     * Sends one button of the session. A refusal goes to the notifications.
     * @param action The call to make.
     * @param failure What could not be done, to start the message with.
     */
    const send = async (action: () => Promise<void>, failure: string) => {
        setAsking(null);
        try {
            await action();
        } catch (error) {
            const message = plainMessage(error);
            tellRefusal(message === null ? `${failure}. Try again.` : `${failure}: ${message}`);
        }
    };

    /** Starts the session, or goes on with it after a pause. */
    const handleStart = async () => {
        await send(() => beginImagingSession(session), 'Could not start');
    };

    const hasTargets = observations.length > 0;
    let scheduleLabel = hasTargets ? 'Auto sort' : 'Auto schedule';
    if (scheduleState === 'busy') scheduleLabel = hasTargets ? 'Sorting' : 'Scheduling';
    if (scheduleState === 'failed') scheduleLabel = 'Try again';

    const startLabel = session?.state === 'paused' || session?.state === 'pausing' ? 'Resume' : 'Start';

    return (
        <SectionPanel
            title="Observation Schedule"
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
                    {onSchedule && (
                        <Button
                            size="small"
                            onClick={onSchedule}
                            disabled={isLocked || scheduleState === 'busy' || isSaving || isLoading || !!loadError}
                        >
                            {scheduleLabel}
                        </Button>
                    )}
                    {onUndoSchedule && !isLocked && (
                        <Button size="small" onClick={onUndoSchedule} disabled={isSaving}>Undo</Button>
                    )}
                    <Button variant="primary" size="small" onClick={handleStart} disabled={!can.start}>
                        {startLabel}
                    </Button>
                    <Button
                        size="small"
                        onClick={() => send(pauseImagingSession, 'Could not pause')}
                        disabled={!can.pause}
                    >
                        {session?.state === 'pausing' ? 'Pausing after this picture' : 'Pause'}
                    </Button>
                    <Button size="small" onClick={() => { setSkipTargetId(session?.target_id ?? null); setAsking('skip'); }} disabled={!can.skip}>
                        Next target
                    </Button>
                    <Button variant="danger" size="small" onClick={() => setAsking('stop')} disabled={!can.stop}>
                        Stop
                    </Button>
                    <Button
                        variant="danger"
                        size="small"
                        repeatable
                        onClick={() => send(() => stopImagingSession(true), 'Could not park the telescope')}
                        disabled={!can.park}
                    >
                        Park
                    </Button>
                </span>
            }
        >
            <ConfirmDialog
                open={asking === 'skip'}
                title="Next target"
                message={`${session?.target_name ?? 'This target'} ends for tonight, and ${session?.next_target_name ?? 'the next target'} starts.`}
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
            <span className="queue-moved" role="status" aria-live="polite">{movedText}</span>
            <div className={isSaving ? 'queue-row queue-row--stale' : 'queue-row'}>
                <NightPanel
                    edge="start"
                    times={[
                        { icon: 'sunset', word: 'Sunset', at: tonight?.sunset_utc },
                        { icon: 'dark', word: 'Dark', at: tonight?.dark_starts_utc },
                    ]}
                />
                <div className="queue-list" ref={listRef} onDragOver={handleDragOver} onDrop={handleDrop}>
                    {!localQueue.some((item) => hasCard(item, liveId)) && !darkLeft && darks.length === 0 && (
                        <div className="queue-empty">
                            {nothingFits ? 'Nothing fits tonight' : 'Nothing planned for tonight'}
                        </div>
                    )}
                    {localQueue.map((item, idx) => hasCard(item, liveId) && (
                        <React.Fragment key={item.id}>
                        {before.get(item.id)?.gap && (
                            <GapCard
                                seconds={before.get(item.id)!.gap!.duration_s ?? 0}
                                startsAt={before.get(item.id)!.gap!.start_utc}
                                endsAt={before.get(item.id)!.gap!.end_utc}
                                isHidden={draggedIdx !== null}
                            />
                        )}
                        {before.get(item.id)?.setup && (
                            <SetupCard
                                isPaused={session?.state === 'paused'}
                                seconds={before.get(item.id)!.setup!.duration_s ?? 0}
                                target={item.target_id}
                                step={before.get(item.id)!.setup!.state !== 'running' ? null
                                    : session?.state === 'paused' ? 'Paused'
                                        : session?.step_label ?? before.get(item.id)!.setup!.step}
                            />
                        )}
                        <ImagingCard
                            observation={item}
                            live={item.id === liveId ? session : null}
                            isCurrent={item.id === liveId}
                            onRemove={onRemove}
                            onEdit={() => onEdit(item)}
                            onEditRow={onEditRow ? (index) => onEditRow(item, index) : undefined}
                            editingIndex={editingRow?.id === item.id ? editingRow.index : null}
                            onMove={isLocked ? undefined : (step) => moveEntry(idx, step)}
                            isSelected={selectedId === item.id}
                            isLocked={isLocked}
                            hasFailedRemoval={failedRemovals?.has(item.id)}
                            mark={before.get(item.id)?.setup?.state === 'running'
                                || item.id !== liveId || !(isLocked || item.status === 'running')
                                ? null
                                : session?.state === 'paused' ? 'paused' : 'running'}
                            // An interrupted target runs in parts; the first flip among them is shown.
                            flipAt={tonight?.night_events?.find((event) => event.kind === 'target'
                                && event.observation_id === item.id && event.meridian_flip_utc)?.meridian_flip_utc}
                            queue={observations}
                            isAdding={addStates?.get(item.id) === 'adding'}
                            draggable={!isLocked}
                            onDragStart={(e) => handleDragStart(e, idx)}
                            onDragEnd={handleDragEnd}
                            onDragEnter={() => handleDragEnter(idx)}
                            className={`imaging-card ${draggedIdx === idx ? 'dragging' : ''}`}
                        />
                        </React.Fragment>
                    ))}
                    {darkLeft && (
                        <GapCard
                            kind="dark"
                            seconds={darkLeft.duration_s ?? 0}
                            startsAt={darkLeft.start_utc}
                            endsAt={darkLeft.end_utc}
                            isHidden={draggedIdx !== null}
                        />
                    )}
                    {darks.length > 0 && (
                        <DarksCard
                            lines={darkLines(darks)}
                            taken={darks.reduce((total, row) => total + row.frames_taken, 0)}
                            asked={darks.reduce((total, row) => total + row.count, 0)}
                            state={darkState}
                            isNotTaken={isDarks && session.state === 'idle'}
                            isLocked={isLocked}
                            onRemove={() => onRemoveDarks?.()}
                        />
                    )}
                </div>
                <NightPanel
                    edge="end"
                    times={[
                        { icon: 'darkEnds', word: 'Dark ends', at: tonight?.dark_ends_utc },
                        { icon: 'sunrise', word: 'Sunrise', at: tonight?.sunrise_utc },
                    ]}
                />
            </div>
        </SectionPanel>
    );
};
