/**
 * @file DarksForm.tsx
 * @description The small form in the title bar of the Observation Schedule for the night's dark frames:
 * how long each one is and how many. It adds them, or changes or removes a line of the Darks card. No
 * target is chosen: the darks belong to the night. Enter saves and Escape cancels.
 */
import React, { useState } from 'react';
import { Button } from '../common/components/Button';
import { NumberInput } from '../common/components/NumberInput';
import { EXPOSURE_STEPS_S } from './exposureSteps';

/** What the form asks for. */
export interface DarkValues {
    /** The exposure of one frame, in seconds. */
    exposureS: number;
    /** How many frames. */
    count: number;
}

interface Props {
    /** The values the fields start with. */
    initial: DarkValues;
    /** True when a line is being changed, not added. */
    isEditing?: boolean;
    onSave: (values: DarkValues) => void;
    /** Takes the line out. Left out, the button is not shown. */
    onRemove?: () => void;
    onCancel: () => void;
}

/**
 * Shows the two fields and their buttons.
 * @param props See {@link Props}.
 * @return The form element.
 */
export const DarksForm: React.FC<Props> = ({ initial, isEditing = false, onSave, onRemove, onCancel }) => {
    const [exposure, setExposure] = useState(String(initial.exposureS));
    const [count, setCount] = useState(String(initial.count));
    const values = { exposureS: Number(exposure), count: Number(count) };
    const isValid = values.exposureS > 0 && Number.isInteger(values.count) && values.count > 0;

    /** Saves with Enter and gives up with Escape. */
    const handleKeyDown = (event: React.KeyboardEvent) => {
        if (event.key === 'Escape') onCancel();
        if (event.key === 'Enter' && isValid && event.target instanceof HTMLInputElement) onSave(values);
    };

    return (
        <span
            className="darks-form"
            role="group"
            aria-label={isEditing ? 'Change darks' : 'Add darks'}
            onKeyDown={handleKeyDown}
        >
            <label className="darks-form__field">
                Exposure (s)
                <NumberInput
                    width="short"
                    size="small"
                    min="0"
                    steps={EXPOSURE_STEPS_S}
                    value={exposure}
                    onChange={(event) => setExposure(event.target.value)}
                    autoFocus
                />
            </label>
            <label className="darks-form__field">
                Count
                <NumberInput
                    width="short"
                    size="small"
                    min="1"
                    value={count}
                    onChange={(event) => setCount(event.target.value)}
                />
            </label>
            <Button variant="primary" size="small" onClick={() => onSave(values)} disabled={!isValid}>
                {isEditing ? 'Save' : 'Add'}
            </Button>
            {onRemove && <Button size="small" onClick={onRemove}>Remove</Button>}
            <Button size="small" onClick={onCancel}>Cancel</Button>
        </span>
    );
};
