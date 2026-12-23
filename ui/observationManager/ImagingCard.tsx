/**
 * @file ImagingCard.tsx
 * @description One observation in the Execution Queue, kept minimal: target name, total exposure,
 * status, picture progress, and the Move earlier, Move later, Edit and Remove buttons. One that has
 * pictures has no Edit and no Remove, because its plan is fixed. The exposure rows are not repeated
 * here; the editor shows them. Dragging also reorders, from the Execution Queue.
 */
import React, { useState } from 'react';
import { Button } from '../common/components/Button';
import { ConfirmDialog } from '../common/components/ConfirmDialog';
import { ProgressBar } from '../common/components/ProgressBar';
import { StatusChip } from '../common/components/StatusChip';
import { Observation } from '../common/types/backendTypes';
import { isPlanFixed, pictureCounts, statusDisplay } from './observationModel';
import './queueProgress.css';

interface Props extends React.HTMLAttributes<HTMLDivElement> {
    observation: Observation;
    /** True when this card is the one shown in the editor (the display's single selection). */
    isSelected?: boolean;
    onRemove: (id: string) => void;
    /** Shows the observation in the editor. */
    onEdit: () => void;
    /** Moves the card one place earlier in the queue. Omit for the first card. */
    onMoveEarlier?: () => void;
    /** Moves the card one place later in the queue. Omit for the last card. */
    onMoveLater?: () => void;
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
 * Shows one observation of tonight as a card.
 * @param props See {@link Props}.
 * @return The card element.
 */
export const ImagingCard: React.FC<Props> = ({ observation, isSelected = false, onRemove, onEdit, onMoveEarlier, onMoveLater, ...divProps }) => {
    const [showConfirm, setShowConfirm] = useState(false);

    const totalTimeText = formatTotalTime(observation.plan?.exposure_s ?? 0);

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

    const shownStatus = statusDisplay(observation.status);
    const isImagingNow = observation.status === 'running';
    const isFixed = isPlanFixed(observation);
    // The chip says enough for one that is complete or being taken.
    const showsReason = observation.status === 'incomplete' || observation.status === 'planned';
    const { captured, requested } = pictureCounts(observation);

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
                                onClick={(e) => { e.stopPropagation(); onEdit(); }}
                                aria-label={`Edit ${observation.target_id}`}
                            >
                                <span aria-hidden="true">✎</span>
                            </Button>
                            <Button
                                variant="ghost"
                                size="square"
                                className="card-remove-btn"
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
                <StatusChip status={shownStatus.status} label={shownStatus.word} />
                {requested > 0 && (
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
                message={`Take ${observation.target_id} out of tonight's package? It stays in the Planned list.`}
                confirmLabel="Remove"
                onConfirm={confirmRemove}
                onCancel={() => setShowConfirm(false)}
            />
        </div>
    );
};
