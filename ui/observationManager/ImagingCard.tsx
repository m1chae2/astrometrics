/**
 * @file ImagingCard.tsx
 * @description The cards of the Execution Queue, all of one size. The top bar holds the name, one chip
 * when there is something to say, and the Edit and Remove buttons. The chip is, most important first:
 * why the night left the target behind, what the telescope does or Paused, in red a run outside full
 * darkness, a problem ("No exposures", "Sets at 9:20 PM"), missing calibration frames, or Done; with none of
 * these, Suggested for what the app made. Below are when the target is expected to run, up to two lines of light exposure
 * rows and the pictures taken of those planned. A free row holds the first line of the user's note. An observation that has pictures has no Edit and no
 * Remove, because its plan is fixed. A card is dragged by its top bar; Alt + Left and Right arrow
 * move it too. `DarksCard` is the same card for the calibration frames taken after the targets; its rows load
 * into the Image Planner too. An observation that plans only calibration has no card of its own.
 */
import React, { useState } from 'react';
import { BaseModal } from '../common/components/BaseModal';
import { Button } from '../common/components/Button';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { Skeleton } from '../common/components/Skeleton';
import { ProgressBar } from '../common/components/ProgressBar';
import { StatusChip } from '../common/components/StatusChip';
import { Observation } from '../common/types/backendTypes';
import type { ObservingSession } from '../common/hooks/useObservingSession';
import {
    chipText, exposureLines, hasExposures, lightSeconds, pictureCounts,
    timeRangeText, clockTime, shownRows, MOST_ROWS,
} from './observationModel';
import { ExposureRows } from './ExposureRows';
import { ObservationFrames } from './ObservationFrames';
import { LIVE_PROBLEM_WORDS } from '../common/utils/frameStatus';
import { formatTotalTime } from '../common/utils/totalTime';
import './queueProgress.css';

export { formatTotalTime };

interface Props extends React.HTMLAttributes<HTMLDivElement> {
    observation: Observation;
    /** True when this card is the one shown in the editor (the display's single selection). */
    isSelected?: boolean;
    /** True while a session runs or is paused: the card cannot be moved, edited or removed. */
    isLocked?: boolean;
    /** True after its removal was refused. */
    hasFailedRemoval?: boolean;
    /** True while its add has not been answered for a while. */
    isAdding?: boolean;
    /** How the session stands on this card, or null when it is not the event under way. */
    mark?: EventMark;
    /** When the mount changes sides during its pictures, or null. */
    flipAt?: string | null;
    /** Tonight's observations, for the words of a card that runs into another one. */
    queue?: Observation[];
    onRemove: (id: string) => void;
    /** Marks a target that has pictures finished, dropping the ones left. Without it the card has no ✕. */
    onFinish?: (id: string) => void;
    /** Whether the target being taken may be ended now. */
    canEndCurrent?: boolean;
    /** Shows the observation in the editor. */
    onEdit: () => void;
    /** Moves the card one place (Alt + Left or Right arrow). Omit while the order is locked. */
    onMove?: (step: -1 | 1) => void;
    /** Loads an exposure row into the Image Planner. */
    onEditRow?: (index: number) => void;
    /** The exposure row loaded into the Image Planner, or null. */
    editingIndex?: number | null;
    /** The session, on the card of the target it is on, else null. */
    live?: ObservingSession | null;
    /**
     * Whether this is the card being taken. A target can be in the queue twice, and both may be marked
     * running; left out, the observation's own status says.
     */
    isCurrent?: boolean;
}

/**
 * Writes what the session does now: the step, the pictures taken of those planned and the time left.
 * The queue writes it for a night whose target has no card.
 * @param session The session.
 * @return The line, or an empty string when the session says nothing.
 */
export function liveText(session: ObservingSession): string {
    const { step_label: stepLabel, exposure, remaining_s: remainingS } = session;
    const parts = stepLabel ? [stepLabel] : [];
    if (exposure) parts.push(`${exposure.frames_taken} of ${exposure.frames_planned} pictures`);
    if (typeof remainingS === 'number') parts.push(`${formatTimeLeft(remainingS)} left`);
    return parts.join(' · ');
}

/**
 * Writes a time that is left or missing: "under 1 min" below one minute, else as {@link formatTotalTime}.
 * @param seconds The time in seconds.
 * @return The short phrase.
 */
export function formatTimeLeft(seconds: number): string {
    return seconds < 60 ? 'under 1 min' : formatTotalTime(seconds);
}

/** The event under way: being done, or standing still. */
export type EventMark = 'running' | 'paused' | null;

/** The one chip of a card. */
interface CardChip {
    status: React.ComponentProps<typeof StatusChip>['status'];
    word: string;
}

interface FrameProps extends React.HTMLAttributes<HTMLDivElement> {
    name: string;
    chip?: CardChip | null;
    /** The line under the top bar. */
    timeText: string;
    /** A short mark after the time, left out when the line is too narrow for it. */
    timeMark?: string | null;
    /** The exposure lines. */
    rows: React.ReactNode;
    /** The classes of the place the lines stand in. */
    rowsClassName?: string;
    /** The count of pictures with a problem, such as "3 clouded", above the progress line. */
    problemCount?: string | null;
    /** Opens the pictures, those with a problem first. A click on the count calls it. */
    onShowProblems?: () => void;
    /** The progress bar and its count, under the exposure lines. */
    progress?: React.ReactNode;
    /** The buttons, at the right of the top bar. */
    controls: React.ReactNode;
    mark?: EventMark;
    /** True when all its pictures are taken: dimmed, with a check mark before the name. */
    isDone?: boolean;
    /** True when the night left it behind: dimmed, its chip as ever. */
    isPast?: boolean;
}

/** The places for exposure rows in one column of a card. */
const ROW_PLACES = 3;

/**
 * Writes how many of the running observation's pictures have a problem, and which, such as
 * "2 clouded, 1 stretched".
 * @param verdicts Each word of the live check and how many pictures got it.
 * @return The text, or null when no picture has a problem.
 */
function problemCountText(verdicts: Record<string, number> = {}): string | null {
    const found = Object.entries(LIVE_PROBLEM_WORDS)
        .filter(([code]) => (verdicts[code] ?? 0) > 0)
        .map(([code, word]) => `${verdicts[code]} ${word.toLowerCase()}`);
    return found.length === 0 ? null : found.join(', ');
}

/**
 * The parts every card of the queue has, in the same places.
 * @param props See {@link FrameProps}.
 * @return The card element.
 */
const QueueCard: React.FC<FrameProps> = ({
    name, chip = null, timeText, rows, rowsClassName = 'queue-card__rows', timeMark = null, progress = null, problemCount = null, onShowProblems, controls, children,
    mark = null, isDone = false, isPast = false, className = '',
    onPointerDown, onDragStart, ...divProps
}) => {
    /** Whether the pointer went down on the bar itself: only there does a drag take the card. */
    const onBar = React.useRef(false);
    return (
        <div
            {...divProps}
            className={[
                className,
                mark && `queue-event queue-event--${mark}`,
                (isDone || isPast) && 'queue-card--past',
            ].filter(Boolean).join(' ')}
            role="group"
            tabIndex={0}
            aria-label={name}
            onPointerDown={(event) => {
                const pressed = event.target as Element;
                onBar.current = !!pressed.closest('.queue-card__bar') && !pressed.closest('button, .status-chip');
                onPointerDown?.(event);
            }}
            onDragStart={(event) => {
                if (onBar.current) onDragStart?.(event);
                else event.preventDefault();
            }}
        >
            <div className="queue-card__bar">
                <span className="queue-card__name">
                    {isDone && <span className="queue-card__check" aria-hidden="true">✓ </span>}
                    {name}
                </span>
                {chip && <StatusChip
                    status={chip.status}
                    label={chip.word}
                    // A long target name must not push the card's name away.
                    truncate
                    // On the cyan bar of the event under way, a blue chip is hard to read.
                    plain={mark === 'running' && chip.status === 'info'}
                />}
                <div className="queue-card__controls">{controls}</div>
            </div>
            <span className="queue-card__time">
                <span>{timeText}</span>
                {timeMark && <span className="queue-card__mark">{timeMark}</span>}
            </span>
            <div className="queue-card__plan">
                <div className={rowsClassName}>{rows}</div>
            </div>
            {problemCount && (
                <Button
                    variant="ghost"
                    size="small"
                    fit
                    className="queue-card__problems"
                    onClick={(event) => {
                        // A click on the count opens the pictures; it does not pick the card.
                        event.stopPropagation();
                        onShowProblems?.();
                    }}
                >
                    <span className="queue-card__problems-text">{problemCount}</span>
                </Button>
            )}
            <div className="queue-card__progress">{progress}</div>
            {children}
        </div>
    );
};

interface DarksProps {
    /** The calibration frames to take, such as "20 × 300 s Dark". */
    lines: string[];
    /** Frames taken tonight and asked for, over all rows. */
    taken: number;
    asked: number;
    /**
     * What the session does with them now, or null before and after. 'waiting' is for you to do something,
     * 'paused' is a pause of yours, and 'uncover' is after them, while a target added meanwhile waits for the
     * cover to come off.
     */
    state?: 'waiting' | 'paused' | 'taking' | 'uncover' | null;
    /** What to do while the session waits: put the light on the telescope, or cover it. */
    waitingText?: string;
    /** True when the session ended without taking them. */
    isNotTaken?: boolean;
    /** Takes the calibration rows out of every observation. */
    onRemove: () => void;
    /** True while a session runs or is paused. */
    isLocked?: boolean;
    /** Loads the plan row behind a line into the Image Planner. Omit when no row can change. */
    onPickRow?: (line: number) => void;
    /** The line whose row is loaded into the Image Planner, or null. */
    pickedLine?: number | null;
    /** The lines with no row that can change: they stay plain text. */
    fixedLines?: ReadonlySet<number>;
}

/**
 * The calibration frames taken after the targets, as the last card of the queue. It cannot be moved. A line
 * of it can be picked, which loads the row into the Image Planner.
 * @param props See {@link DarksProps}.
 * @return The card element.
 */
export const DarksCard: React.FC<DarksProps> = ({
    lines, taken, asked, state = null, waitingText = 'Cover the telescope, then press Resume', isNotTaken = false,
    onRemove, isLocked = false, onPickRow, pickedLine = null, fixedLines,
}) => {
    const [showConfirm, setShowConfirm] = useState(false);
    let chip: CardChip | null = null;
    const isWaiting = state === 'waiting' || state === 'paused' || state === 'uncover';
    if (isWaiting) chip = { status: 'warning', word: 'Paused' };
    if (state === 'taking') chip = { status: 'info', word: 'Taking pictures' };
    if (state === null && isNotTaken) chip = { status: 'warning', word: 'Not taken' };
    return (
        <QueueCard
            name="Calibration"
            mark={state === 'taking' ? 'running' : isWaiting ? 'paused' : null}
            // A card that asks for something is not dimmed.
            isDone={state !== 'uncover' && asked > 0 && taken >= asked}
            chip={chip}
            // A pause of yours says nothing more than its chip.
            timeText={state === 'waiting' ? waitingText
                : state === 'paused' ? ''
                : state === 'uncover' ? 'Uncover the telescope, then press Resume' : 'After the targets'}
            rows={(
                <ExposureRows
                    lines={lines.map((text, index) => ({ text, index, isFixed: fixedLines?.has(index) }))}
                    target="Calibration"
                    onPick={isLocked ? undefined : onPickRow}
                    pickedIndex={pickedLine}
                />
            )}
            className="imaging-card"
            progress={<ProgressBar value={taken} max={asked} unit="" label="Calibration frames taken" />}
            controls={(
                <Button
                    variant="ghost"
                    size="square"
                    className="card-remove-btn"
                    disabled={isLocked}
                    onClick={() => setShowConfirm(true)}
                    aria-label="Remove Calibration"
                >
                    <span aria-hidden="true">✕</span>
                </Button>
            )}
        >
            <ConfirmDialog
                open={showConfirm}
                title="Remove Calibration"
                message="Take the calibration frames out of tonight?"
                confirmLabel="Remove"
                onConfirm={() => { setShowConfirm(false); onRemove(); }}
                onCancel={() => setShowConfirm(false)}
            />
        </QueueCard>
    );
};

/**
 * Shows one observation of tonight as a card.
 * @param props See {@link Props}.
 * @return The card element.
 */
export const ImagingCard: React.FC<Props> = ({
    observation, isSelected = false, isLocked = false, hasFailedRemoval = false, isAdding = false, mark = null, flipAt = null, onRemove, onFinish, canEndCurrent = false, onEdit, onMove, onEditRow, editingIndex = null,
    live = null, isCurrent, queue, ...divProps
}) => {
    const [showConfirm, setShowConfirm] = useState(false);
    const [showPictures, setShowPictures] = useState(false);

    const isEmpty = !hasExposures(observation);
    const { remaining, expected_start_utc: startsAt, expected_end_utc: endsAt } = observation;
    const isImagingNow = observation.status === 'running' && (isCurrent ?? true);
    // The time line: when it runs, and how long its pictures take, or how long is left once it has started.
    // Darks are taken after all targets, so they count for none.
    let timeText = formatTotalTime(lightSeconds(observation.plan?.exposures));
    const leftSeconds = observation.light_left_s ?? 0;
    const hasTimeLeft = leftSeconds > 0 && observation.status !== 'complete';
    const hasStarted = isImagingNow || (observation.light_frames_taken ?? 0) > 0;
    if (hasTimeLeft && hasStarted) timeText = `${formatTimeLeft(leftSeconds)} left`;
    if (startsAt && endsAt) {
        const range = timeRangeText(startsAt, endsAt);
        timeText = hasTimeLeft ? `${range} · ${timeText}` : range;
    }
    if (isEmpty) timeText = '';

    // A target with pictures is not taken out of tonight: its ✕ finishes it.
    const isFixed = observation.is_plan_fixed;
    const canFinish = isFixed && !!onFinish && observation.status !== 'complete';

    const handleRemoveClick = (e: React.MouseEvent) => {
        e.stopPropagation();
        // Only ending pictures that are being taken asks first.
        if (canFinish && !isImagingNow) onFinish?.(observation.id);
        else setShowConfirm(true);
    };

    const confirmRemove = () => {
        if (isFixed) onFinish?.(observation.id);
        else onRemove(observation.id);
        setShowConfirm(false);
    };

    /** A click on the card loads it in the editor. A click inside the open confirm dialog does not. */
    const handleCardClick = () => {
        if (!showConfirm) onEdit();
    };

    const { captured, requested } = pictureCounts(observation);
    // What finishing ends: the count the card shows, and the picture being exposed, if one is.
    const isExposing = isImagingNow && live?.step === 'imaging' && live.state !== 'paused';
    const finishText = `${captured} of ${requested} ${requested === 1 ? 'picture' : 'pictures'} taken.`
        + (isExposing ? ' The current one is lost.' : '');
    // One chip: why it was left behind, else what the run does now, else what the backend says of it.
    const step = live?.controls_locked ? live.step_label : null;
    const said = observation.chip;
    let chip: CardChip | null = said ? { status: said.tone, word: chipText(said) } : null;
    // Another card is the one being taken.
    if (said?.code === 'running' && !isImagingNow) chip = null;
    if (isAdding) chip = { status: 'neutral', word: 'Adding' };
    else if (observation.status !== 'incomplete') {
        if (mark === 'paused' || (live?.controls_locked && live.state === 'paused')) chip = { status: 'warning', word: 'Paused' };
        else if (step) chip = { status: live?.step_is_held ? 'warning' : 'info', word: step };
    }
    // What the app made says so. The top bar has room for one chip, so any other comes first.
    if (!chip && observation.suggestion) chip = { status: 'info', word: 'Suggested' };

    /** Enter or Space on the card itself shows it in the editor, as a click does. */
    const handleKeyDown = (event: React.KeyboardEvent) => {
        if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
            event.preventDefault();
            onMove?.(event.key === 'ArrowLeft' ? -1 : 1);
            return;
        }
        if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return;
        event.preventDefault();
        handleCardClick();
    };

    const lines = exposureLines(observation, true);
    // What the telescope has not begun can be changed, also while a session runs.
    const canChangeRows = !isFixed;
    // The card does not grow: the note takes a row place only when one is left. It is the user's own text:
    // the app's reason is never stored as a note.
    const noteLine = lines.length < ROW_PLACES ? observation.notes?.trim().split('\n')[0] : undefined;

    return (
        <>
            <QueueCard
                {...divProps}
                mark={mark}
                isDone={observation.status === 'complete'}
                isPast={observation.status === 'incomplete'}
                name={observation.target_id}
                chip={chip}
                timeText={timeText}
                timeMark={flipAt && observation.status !== 'complete' ? `Flip ${clockTime(flipAt)}` : null}
                rows={(
                    <>
                        <ExposureRows
                            lines={shownRows(lines)}
                            target={observation.target_id}
                            onPick={canChangeRows ? onEditRow : undefined}
                            pickedIndex={editingIndex}
                            more={lines.length > MOST_ROWS && (
                                // Its click reaches the card, which picks it: the planner lists every row.
                                <Button variant="ghost" size="small" className="exposure-rows__more">
                                    +{lines.length - shownRows(lines).length} more
                                </Button>
                            )}
                        />
                        {noteLine && <span className="queue-card__note">{noteLine}</span>}
                    </>
                )}
                rowsClassName={noteLine ? 'queue-card__rows queue-card__rows--noted' : 'queue-card__rows'}
                problemCount={problemCountText(observation.frame_verdicts)}
                onShowProblems={() => setShowPictures(true)}
                aria-current={isImagingNow || mark ? 'step' : undefined}
                className={`imaging-card ${isSelected ? 'imaging-card--selected' : ''} ${divProps.className || ''}`}
                data-selected={isSelected ? 'true' : undefined}
                onClick={handleCardClick}
                onKeyDown={handleKeyDown}
                progress={requested > 0 && (
                    <ProgressBar
                        value={captured}
                        max={requested}
                        unit=""
                        label={`Frames captured for ${observation.target_id}`}
                    />
                )}
                controls={(
                    <>
                        {(!isFixed || canFinish) && (
                            <>
                                <Button
                                    variant="ghost"
                                    size={hasFailedRemoval ? 'small' : 'square'}
                                    fit
                                    className="card-remove-btn"
                                    // During a session the target being imaged needs the session to let it go.
                                    disabled={isLocked && isImagingNow && !canEndCurrent}
                                    onClick={handleRemoveClick}
                                    aria-label={`${canFinish ? 'Finish' : 'Remove'} ${observation.target_id}`}
                                >
                                    {hasFailedRemoval ? 'Try again' : <span aria-hidden="true">✕</span>}
                                </Button>
                            </>
                        )}
                    </>
                )}
            >
                <ConfirmDialog
                    open={showConfirm}
                    title={isFixed ? `Finish ${observation.target_id}?` : 'Remove from Tonight'}
                    message={isFixed
                        ? finishText
                        : `Take ${observation.target_id} out of tonight's schedule? It goes back to Observations.`}
                    confirmLabel={isFixed ? 'Finish' : 'Remove'}
                    onConfirm={confirmRemove}
                    onCancel={() => setShowConfirm(false)}
                />
            </QueueCard>
            {/* Beside the card, so a click in it neither picks nor drags the card. */}
            <BaseModal
                isOpen={showPictures}
                onClose={() => setShowPictures(false)}
                title={`Pictures of ${observation.target_id}`}
            >
                <ObservationFrames
                    observation={observation}
                    problemsFirst
                    reading={<Skeleton variant="list" count={3} label="Reading the pictures" />}
                    fallback={<p>These pictures are no longer on this computer.</p>}
                />
            </BaseModal>
        </>
    );
};
