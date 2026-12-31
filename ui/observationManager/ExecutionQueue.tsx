/**
 * @file ExecutionQueue.tsx
 * @description The Observation Schedule row: tonight's cards in the order they run, the night's times at
 * its two ends and the buttons of the session. A finished target has no card here; the Complete tab lists
 * it. An observation that plans only calibration frames has none either: the Calibration card stands for
 * it. Both stay in the night's plan, and a new order still names them. The night may hold dark, flat and
 * bias frames of its own, with no target: Add Calibration sets them, and their line of the Calibration card
 * changes them.
 */
import React, { useState } from 'react';
import { DarksCard, formatTotalTime, ImagingCard } from './ImagingCard';
import { NightPanel } from './NightPanel';
import { GapCard } from './GapCard';
import { SetupCard } from './SetupCard';
import { DarksForm, DarkValues, STARTING_COUNTS } from './DarksForm';
import { liveCardId } from './liveCard';
import { beforeTargets } from './nightEvents';
import {
    darkLines, darkRowSource, formatAsOfTime, isCalibrationOnly, isOfDarkLine, isOwnDarkLine, plainMessage,
} from './observationModel';
import type { ObservingSession } from '../common/hooks/useObservingSession';
import {
    DarkRow, ExposureRequest, FilterType, FrameType, Observation, ObservationSchedule,
} from '../common/types/backendTypes';
import { SectionPanel } from '../common/components/SectionPanel';
import { useAstrometrics } from '../common/context/AstrometricsContext';
import { tellRefusal } from '../common/utils/sessionFailures';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import {
    beginImagingSession, finishObservation, pauseImagingSession, skipImagingTarget, stopImagingSession,
    takeSessionDarks,
} from '../common/services/sequencerService';
import '../common/styles/panels.css';
import './executionQueue.css';
import './observationManagerLayout.css';
import './queueProgress.css';
import { Button } from '../common/components/Button';

/** The exposure the form starts darks with when tonight has no pictures to match. */
const NEW_DARK_EXPOSURE_S = 60;

/** The session's name for the calibration frames, in place of a target. */
const CALIBRATION_NAME = 'Calibration';

/**
 * The backend's sentences while the session waits for the light: the card writes them without the period.
 * With any other sentence it waits for the cover.
 */
const LIGHT_SENTENCES = [
    'Put the light on the telescope, then press Resume.',
    'Too bright. Dim the light, then press Resume.',
    'Too dim. Brighten the light, then press Resume.',
];

/** The backend's sentence after the calibration, while a target added meanwhile waits for the cover to come off. */
const UNCOVER_SENTENCE = 'Uncover the telescope, then press Resume.';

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
    /** Takes the night's calibration out: its own rows and those of every observation. */
    onRemoveDarks?: () => void;
    /** Adds calibration frames to the night, or changes a line of the Calibration card. Left out, neither is
     * offered. */
    onSaveDarks?: (values: DarkValues, line: DarkRow | null) => void;
    /** Takes one line of the Calibration card out. */
    onRemoveDarkLine?: (line: DarkRow) => void;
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
 * @param hasDarks True when the night holds dark frames.
 * @param readAt When the package was read, in milliseconds since 1970.
 * @param session The session, with tonight's totals.
 * @return Text such as "Done about 2:40 AM" or "6 h 10 min planned", or null to show nothing.
 */
function queueTimeText(
    observations: Observation[], hasDarks: boolean, readAt: number | undefined, session: ObservingSession | null
): string | null {
    if (observations.length === 0 && !hasDarks) return null;
    if (observations.length > 0 && observations.every((item) => item.remaining === undefined)) {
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
 * Says whether an observation has a card in the row. One that plans only calibration has none, because no
 * picture of its target is planned. A finished one has none either, unless the session is still on it.
 * @param item The observation.
 * @param liveId The id of the card under way, if any.
 * @return True when its card is shown.
 */
function hasCard(item: Observation, liveId: string | undefined): boolean {
    if (isCalibrationOnly(item)) return false;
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
    onRemoveDarks, onEditRow, editingRow = null, onSaveDarks, onRemoveDarkLine,
}) => {
    const observations = React.useMemo(() => tonight?.observations ?? [], [tonight]);

    const [draggedIdx, setDraggedIdx] = useState<number | null>(null);
    const [localQueue, setLocalQueue] = useState<Observation[]>(observations);
    /** The button whose question is open, or null. */
    const [asking, setAsking] = useState<'skip' | 'stop' | null>(null);
    const { session = null } = useAstrometrics();
    const can = session?.can
        ?? { start: false, pause: false, skip: false, stop: true, park: true, take_darks: false };
    /** While a session runs or is paused, tonight's order and exposures cannot change. */
    const isLocked = !!session?.controls_locked;
    /** The target shown when Next target was pressed, so a late confirm cannot end another one. */
    const [skipTargetId, setSkipTargetId] = useState<string | null>(null);
    const darks = tonight?.night_darks ?? [];
    const timeText = queueTimeText(observations, darks.length > 0, readAt, session);
    /** The night's own dark rows. A backend that knows none names none. */
    const ownDarks = tonight?.calibration ?? [];
    /** False for a plan from a backend that cannot keep darks of the night's own. */
    const canKeepDarks = !!onSaveDarks && !(tonight && tonight.calibration === undefined);
    /** The darks form in the title bar: null when closed, else the line it changes, or none when it adds. */
    const [darkForm, setDarkForm] = useState<{ line: DarkRow | null } | null>(null);
    /** The line being changed in the form, which closes when a session takes the controls. */
    const formLine = isLocked ? null : darkForm?.line ?? null;
    /** What the session does with the calibration: it names it "Calibration", and after it says to uncover. */
    let darkState: 'waiting' | 'paused' | 'taking' | 'uncover' | null = null;
    const isDarks = session?.target_name === CALIBRATION_NAME;
    /** What the card says while the session waits: for the light, or else for the cover. */
    const waitingText = LIGHT_SENTENCES.includes(session?.message ?? '')
        ? session!.message!.slice(0, -1) : 'Cover the telescope, then press Resume';
    // Named with nothing going on, the calibration was not taken. Paused with no sentence, the pause is
    // yours; with one, the session waits for you.
    if (isDarks && session.state !== 'idle') {
        darkState = session.state !== 'paused' ? 'taking' : session.message ? 'waiting' : 'paused';
    }
    if (session?.state === 'paused' && session.message === UNCOVER_SENTENCE) darkState = 'uncover';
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

    /** For each row of the Darks card, whether the night's own darks hold what it says. */
    const isOwnLine = darks.map((dark) => canKeepDarks && isOwnDarkLine(dark, observations, ownDarks));
    /** For each row of the Darks card, the plan row that it edits, or null when none can change. */
    const darkSources = darks.map((dark, line) => (isOwnLine[line] ? null : darkRowSource(dark, observations)));
    /** The row of the Darks card that is being changed, in the form or in the Image Planner, or -1. */
    const pickedDarkLine = formLine
        // A backend that names no frame type knows darks alone.
        ? darks.findIndex((dark) => isOfDarkLine(
            { ...formLine, frame_type: formLine.frame_type ?? FrameType.DARK } as ExposureRequest, dark,
        ))
        : darkSources.findIndex(
            (source) => !!source && source.observation.id === editingRow?.id && source.index === editingRow?.index
        );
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
    // While the session waits for you about the calibration, its card says what to do, so it is brought into
    // view.
    React.useEffect(() => {
        if (darkState !== 'waiting' && darkState !== 'uncover') return;
        listRef.current
            ?.querySelector('[role="group"][aria-label="Calibration"]')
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
     * Opens a row of the Calibration card: the night's own in the form of the title bar, else the plan row
     * behind it in the Image Planner.
     * @param line The row of the card.
     */
    const editDarkRow = (line: number) => {
        if (isOwnLine[line]) {
            setDarkForm({ line: darks[line] });
            return;
        }
        setDarkForm(null);
        const source = darkSources[line];
        if (source) onEditRow?.(source.observation, source.index);
    };

    /**
     * Moves one card one place earlier or later, by keyboard, and saves the new order.
     * @param index The observation's place now, counting those with no card.
     * @param step -1 for earlier, 1 for later.
     */
    const moveEntry = (index: number, step: -1 | 1) => {
        let target = index + step;
        // An observation with no card is passed over.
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

    // Calibration alone leaves the night without a target.
    const hasTargets = observations.some((item) => !isCalibrationOnly(item));
    let scheduleLabel = hasTargets ? 'Auto sort' : 'Auto schedule';
    if (scheduleState === 'busy') scheduleLabel = hasTargets ? 'Sorting' : 'Scheduling';
    if (scheduleState === 'failed') scheduleLabel = 'Try again';

    /** Tonight's rows of pictures of the sky. */
    const lightRows = observations.flatMap((item) => (item.plan?.exposures ?? [])
        .filter((row) => (row.frame_type ?? FrameType.LIGHT) === FrameType.LIGHT));
    /** The longest exposure of tonight's pictures, which new darks most likely match; 0 with none. */
    const longestLightS = Math.max(0, ...lightRows.map((row) => row.exposure_s ?? 0));
    /** The filter of tonight's pictures, which new flats most likely are for. */
    const tonightFilter = String(lightRows.find((row) => row.filter && row.filter !== FilterType.NONE)?.filter
        ?? FilterType.NONE);
    /** What the form starts with: the line being changed, else darks that match tonight. */
    const formValues: DarkValues = formLine
        ? {
            frameType: (formLine.frame_type ?? FrameType.DARK) as FrameType,
            exposureS: formLine.exposure_s ?? (longestLightS || NEW_DARK_EXPOSURE_S),
            filter: String(formLine.filter ?? tonightFilter),
            count: formLine.count,
        }
        : {
            frameType: FrameType.DARK,
            exposureS: longestLightS || NEW_DARK_EXPOSURE_S,
            filter: tonightFilter,
            count: STARTING_COUNTS[FrameType.DARK],
        };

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
                    {canKeepDarks && darkForm && !isLocked && (
                        <DarksForm
                            // A new line starts the fields again.
                            key={formLine
                                ? `${formLine.frame_type}-${formLine.filter}-${formLine.exposure_s}-${formLine.count}`
                                : 'new'}
                            initial={formValues}
                            isEditing={!!formLine}
                            onSave={(values) => { onSaveDarks?.(values, formLine); setDarkForm(null); }}
                            onRemove={formLine && onRemoveDarkLine
                                ? () => { onRemoveDarkLine(formLine); setDarkForm(null); }
                                : undefined}
                            onCancel={() => setDarkForm(null)}
                        />
                    )}
                    {canKeepDarks && (!darkForm || isLocked) && (
                        <Button
                            size="small"
                            onClick={() => setDarkForm({ line: null })}
                            disabled={isLocked || isSaving || isLoading || !!loadError}
                        >
                            Add Calibration
                        </Button>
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
                alternativeLabel={can.take_darks ? 'Stop and Take Calibration' : undefined}
                onAlternative={() => send(takeSessionDarks, 'Could not stop')}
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
                            onFinish={(id) => send(() => finishObservation(id), 'Could not finish')}
                            canEndCurrent={can.skip}
                            onEdit={() => onEdit(item)}
                            onEditRow={onEditRow ? (index) => onEditRow(item, index) : undefined}
                            editingIndex={editingRow?.id === item.id ? editingRow.index : null}
                            onMove={isLocked && item.is_plan_fixed ? undefined : (step) => moveEntry(idx, step)}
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
                            // While a session runs, only what the telescope has not begun moves.
                            draggable={!(isLocked && item.is_plan_fixed)}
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
                            waitingText={waitingText}
                            isNotTaken={isDarks && session.state === 'idle'}
                            isLocked={isLocked}
                            onRemove={() => onRemoveDarks?.()}
                            onPickRow={onEditRow || canKeepDarks ? editDarkRow : undefined}
                            pickedLine={pickedDarkLine < 0 ? null : pickedDarkLine}
                            fixedLines={new Set(
                                darkSources.flatMap((source, line) => (source || isOwnLine[line] ? [] : [line]))
                            )}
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
