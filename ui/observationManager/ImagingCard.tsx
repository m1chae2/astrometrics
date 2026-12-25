/**
 * @file ImagingCard.tsx
 * @description One observation in the Execution Queue, kept minimal: target name, total exposure,
 * status, picture progress, and the Move earlier, Move later, Edit and Remove buttons. One that has
 * pictures has no Edit and no Remove, because its plan is fixed. The exposure rows are not repeated
 * here; the editor shows them. One with no exposures says "No exposures" in place of the time. Dragging
 * also reorders, from the Execution Queue.
 *
 * When the library says how much time is left, a card shows that time. The card of the observation
 * being taken then shows one line for each unfinished exposure row in place of the progress bar, a
 * word about the guiding, and a line when the target gets too low or too high before it would be done.
 */
import React, { useState } from 'react';
import { Button } from '../common/components/Button';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { ProgressBar } from '../common/components/ProgressBar';
import { StatusChip } from '../common/components/StatusChip';
import { Observation } from '../common/types/backendTypes';
import type { ObservingSession } from '../common/hooks/useObservingSession';
import {
    GuidingNow, hasExposures, isPlanFixed, pictureCounts, statusDisplay, unfinishedRows,
} from './observationModel';
import './queueProgress.css';

/** A target that can no longer be imaged before all its pictures are taken. */
export interface EarlyEnd {
    /** "Too low" or "Too high"; "Sets" from a backend that knows only the setting time. */
    reason: string;
    /** How many seconds before the end. */
    seconds: number;
}

interface Props extends React.HTMLAttributes<HTMLDivElement> {
    observation: Observation;
    /** True when this card is the one shown in the editor (the display's single selection). */
    isSelected?: boolean;
    /** True while a session runs or is paused: the card cannot be moved, edited or removed. */
    isLocked?: boolean;
    onRemove: (id: string) => void;
    /** Shows the observation in the editor. */
    onEdit: () => void;
    /** Moves the card one place earlier in the queue. Omit for the first card. */
    onMoveEarlier?: () => void;
    /** Moves the card one place later in the queue. Omit for the last card. */
    onMoveLater?: () => void;
    /** How the guiding is now, or null when nothing guides. Shown only on the card being taken. */
    guidingNow?: GuidingNow | null;
    /** Why and how long before the end the target can no longer be imaged, or null. */
    earlyEnd?: EarlyEnd | null;
    /** The session, on the card of the target it is on, else null. */
    live?: ObservingSession | null;
}

/** The most exposure rows a card shows before it only counts the rest. */
const MAX_ROWS = 4;

/**
 * Writes what the session does now: the step, and where the card lists no rows, the pictures taken
 * of those planned and the time left.
 * @param session The session on this card's target.
 * @param withCounts Whether to add the pictures and the time.
 * @param withStep Whether to start with the step. A card leaves it out, because its chip says it.
 * @return The line, or an empty string when the session says nothing.
 */
export function liveText(session: ObservingSession, withCounts: boolean, withStep = true): string {
    const { stepLabel, exposure, remainingS } = session;
    const parts = withStep && stepLabel ? [stepLabel] : [];
    if (withCounts && exposure) parts.push(`${exposure.framesTaken} of ${exposure.framesPlanned} pictures`);
    if (withCounts && typeof remainingS === 'number') parts.push(`${formatTimeLeft(remainingS)} left`);
    return parts.join(' · ');
}

/**
 * Writes a run time in seconds as a short phrase: "3 min", or "1 h 20 min" from one hour on.
 * @param seconds Total run time in seconds.
 * @return The short phrase.
 */
export function formatTotalTime(seconds: number): string {
    const minutes = Math.max(1, Math.round((seconds || 0) / 60));
    if (minutes < 60) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/**
 * Writes a time that is left or missing: "under 1 min" below one minute, else as {@link formatTotalTime}.
 * @param seconds The time in seconds.
 * @return The short phrase.
 */
export function formatTimeLeft(seconds: number): string {
    return seconds < 60 ? 'under 1 min' : formatTotalTime(seconds);
}

/**
 * Shows one observation of tonight as a card.
 * @param props See {@link Props}.
 * @return The card element.
 */
export const ImagingCard: React.FC<Props> = ({
    observation, isSelected = false, isLocked = false, onRemove, onEdit, onMoveEarlier, onMoveLater,
    guidingNow = null, earlyEnd = null, live = null, ...divProps
}) => {
    const [showConfirm, setShowConfirm] = useState(false);

    const isEmpty = !hasExposures(observation);
    const { remaining } = observation;
    let totalTimeText = formatTotalTime(observation.plan?.exposure_s ?? 0);
    // A skipped observation needs no time, so no time left is written for it.
    const isSkipped = remaining?.time_s === 0 && observation.status === 'incomplete';
    // A complete one has no time left to write.
    if (remaining && !isSkipped && observation.status !== 'complete') totalTimeText = `${formatTimeLeft(remaining.time_s)} left`;
    if (isEmpty) totalTimeText = 'No exposures';

    const handleRemoveClick = (e: React.MouseEvent) => {
        e.stopPropagation();
        setShowConfirm(true);
    };

    const confirmRemove = () => {
        onRemove(observation.id);
        setShowConfirm(false);
    };

    /** A click on the card loads it in the editor. A click inside the open confirm dialog does not. */
    const handleCardClick = () => {
        if (!showConfirm) onEdit();
    };

    const shownStatus = statusDisplay(observation);
    const isImagingNow = observation.status === 'running';
    const isFixed = isPlanFixed(observation);
    // The chip says enough for one that is complete or being taken.
    // One with no exposures says so in place of its time, so its reason would only say it again.
    const showsReason = !isEmpty && !observation.left_out_label
        && (observation.status === 'incomplete' || observation.status === 'planned');
    const { captured, requested } = pictureCounts(observation);
    // With the time left known, the card being taken lists its rows and needs no progress bar.
    const showsRows = isImagingNow && !!remaining;
    const rows = showsRows ? unfinishedRows(observation) : [];
    const shownRows = rows.length > MAX_ROWS ? rows.slice(0, MAX_ROWS - 1) : rows;
    const isLive = !!live?.controlsLocked;
    const nowText = isLive ? liveText(live!, !showsRows, false) : '';
    // On the card being taken the chip says the step itself, in the backend's words. A finished one
    // reads "Done", as on a phone.
    let chip = observation.status === 'complete' ? { ...shownStatus, word: 'Done' } : shownStatus;
    if (isLive && live!.stepLabel) chip = { status: 'info', word: live!.stepLabel };
    else if (isLive && live!.state === 'paused') chip = { status: 'neutral', word: 'Paused' };

    return (
        <div
            {...divProps}
            aria-current={isImagingNow ? 'step' : undefined}
            className={`imaging-card ${isSelected ? 'imaging-card--selected' : ''} ${divProps.className || ''}`}
            data-selected={isSelected ? 'true' : undefined}
            onClick={handleCardClick}
        >
            <div className="card-header">
                <span className="card-title">{observation.target_id}</span>
                <div className="card-meta">
                    <span className="card-duration">{totalTimeText}</span>
                    {onMoveEarlier && (
                        <Button
                            variant="ghost"
                            size="square"
                            className="card-edit-btn"
                            disabled={isLocked}
                            onClick={(e) => { e.stopPropagation(); onMoveEarlier(); }}
                            aria-label={`Move ${observation.target_id} earlier`}
                        >
                            <span aria-hidden="true">←</span>
                        </Button>
                    )}
                    {onMoveLater && (
                        <Button
                            variant="ghost"
                            size="square"
                            className="card-edit-btn"
                            disabled={isLocked}
                            onClick={(e) => { e.stopPropagation(); onMoveLater(); }}
                            aria-label={`Move ${observation.target_id} later`}
                        >
                            <span aria-hidden="true">→</span>
                        </Button>
                    )}
                    {!isFixed && (
                        <>
                            <Button
                                variant="ghost"
                                size="square"
                                className="card-edit-btn"
                                disabled={isLocked}
                                onClick={(e) => { e.stopPropagation(); onEdit(); }}
                                aria-label={`Edit ${observation.target_id}`}
                            >
                                <span aria-hidden="true">✎</span>
                            </Button>
                            <Button
                                variant="ghost"
                                size="square"
                                className="card-remove-btn"
                                disabled={isLocked}
                                onClick={handleRemoveClick}
                                aria-label={`Remove ${observation.target_id}`}
                            >
                                <span aria-hidden="true">✕</span>
                            </Button>
                        </>
                    )}
                </div>
            </div>
            <div className="card-progress">
                <div className="card-chips">
                    <StatusChip status={chip.status} label={chip.word} />
                    {showsRows && guidingNow && (
                        <StatusChip
                            status={guidingNow.level === 'high' ? 'warning' : guidingNow.level === 'good' ? 'ok' : 'neutral'}
                            label={`Guiding ${guidingNow.errorArcsec.toFixed(2)}″`}
                        />
                    )}
                </div>
                {nowText && <span className="card-progress__note">{nowText}</span>}
                {shownRows.length > 0 && (
                    <ul className="card-rows" aria-label={`Exposures left for ${observation.target_id}`}>
                        {shownRows.map((row, index) => (
                            <li key={index}>
                                {`${row.name}: ${row.framesTaken} of ${row.framesPlanned} · ${formatTimeLeft(row.timeS)} left`}
                            </li>
                        ))}
                        {rows.length > shownRows.length && <li>{`${rows.length - shownRows.length} more`}</li>}
                    </ul>
                )}
                {showsRows && earlyEnd !== null && (
                    <span className="card-progress__sets">
                        {`${earlyEnd.reason} ${formatTimeLeft(earlyEnd.seconds)} before it is done`}
                    </span>
                )}
                {!showsRows && requested > 0 && (
                    <ProgressBar
                        value={captured}
                        max={requested}
                        unit="frames"
                        label={`Frames captured for ${observation.target_id}`}
                    />
                )}
                {showsReason && observation.reason && <span className="card-progress__note">{observation.reason}</span>}
            </div>
            <ConfirmDialog
                open={showConfirm}
                title="Remove from Tonight"
                message={`Take ${observation.target_id} out of tonight's package? It stays in the list as Planned.`}
                confirmLabel="Remove"
                onConfirm={confirmRemove}
                onCancel={() => setShowConfirm(false)}
            />
        </div>
    );
};
