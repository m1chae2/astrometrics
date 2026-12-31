/**
 * @file DarksForm.tsx
 * @description The small form in the title bar of the Observation Schedule for the night's calibration
 * frames: the type (darks, flats or bias) and what that type asks. Darks ask how long each one is and how
 * many, flats the filter and how many, bias frames how many. It adds them, or changes or removes a line
 * of the Calibration card. No target is chosen: they belong to the night. Enter saves and Escape cancels.
 */
import React, { useEffect, useState } from 'react';
import { Button } from '../common/components/Button';
import { NumberInput } from '../common/components/NumberInput';
import { PopoverSelect } from '../common/components/PopoverSelect';
import { FrameType } from '../common/types/backendTypes';
import { EXPOSURE_STEPS_S } from './exposureSteps';
import { useAvailableFilters } from './hooks/useAvailableFilters';
import { filterLabel } from './observationModel';

/** What the form asks for. */
export interface DarkValues {
    /** Darks, flats or bias. */
    frameType: FrameType;
    /** The exposure of one dark, in seconds. A flat and a bias ask none. */
    exposureS: number;
    /** The filter of a flat, as the library names it. */
    filter: string;
    /** How many frames. */
    count: number;
}

/** How many frames the form starts with, by type. */
export const STARTING_COUNTS: Record<string, number> = {
    [FrameType.DARK]: 20, [FrameType.FLAT]: 30, [FrameType.BIAS]: 30,
};

/** The entries of the Type menu. */
const TYPE_OPTIONS = [
    { id: FrameType.DARK, label: 'Darks' },
    { id: FrameType.FLAT, label: 'Flats' },
    { id: FrameType.BIAS, label: 'Bias' },
];

/**
 * The filter menu of flats. It reads the observatory's filters when it is shown; with none set up, it is
 * left out.
 * @param props The filter picked, and how to pick another.
 * @return The labeled menu, or nothing.
 */
const FlatFilter: React.FC<{ filter: string; onSelect: (name: string) => void }> = ({ filter, onSelect }) => {
    const { filters } = useAvailableFilters();
    // A filter that is not set up (any more) gives way to the first one that is.
    useEffect(() => {
        if (filters.length > 0 && !filters.includes(filter)) onSelect(filters[0]);
    }, [filters, filter, onSelect]);
    if (filters.length === 0) return null;
    return (
        <span className="darks-form__field">
            Filter
            <PopoverSelect
                label="Filter"
                size="compact"
                options={filters.map((name) => ({ id: name, label: filterLabel(name) }))}
                selectedId={filter}
                onSelect={(id) => onSelect(id ?? filter)}
            />
        </span>
    );
};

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
 * Shows the type menu, the fields of the type and the buttons.
 * @param props See {@link Props}.
 * @return The form element.
 */
export const DarksForm: React.FC<Props> = ({ initial, isEditing = false, onSave, onRemove, onCancel }) => {
    const [frameType, setFrameType] = useState(initial.frameType);
    const [exposure, setExposure] = useState(String(initial.exposureS));
    const [filter, setFilter] = useState(initial.filter);
    const [count, setCount] = useState(String(initial.count));
    const values = { frameType, exposureS: Number(exposure), filter, count: Number(count) };
    const isValid = (frameType !== FrameType.DARK || values.exposureS > 0)
        && Number.isInteger(values.count) && values.count > 0;

    /**
     * Changes the type. A count that the user left as it started follows the new type.
     * @param id The type picked in the menu.
     */
    const pickType = (id: string | null) => {
        const picked = id as FrameType;
        if (!isEditing && values.count === STARTING_COUNTS[frameType]) setCount(String(STARTING_COUNTS[picked]));
        setFrameType(picked);
    };

    /** Saves with Enter and gives up with Escape. */
    const handleKeyDown = (event: React.KeyboardEvent) => {
        if (event.key === 'Escape') onCancel();
        if (event.key === 'Enter' && isValid && event.target instanceof HTMLInputElement) onSave(values);
    };

    return (
        <span
            className="darks-form"
            role="group"
            aria-label={isEditing ? 'Change calibration' : 'Add calibration'}
            onKeyDown={handleKeyDown}
        >
            <span className="darks-form__field">
                Type
                <PopoverSelect
                    label="Type"
                    size="compact"
                    options={TYPE_OPTIONS}
                    selectedId={frameType}
                    onSelect={pickType}
                />
            </span>
            {frameType === FrameType.DARK && (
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
            )}
            {frameType === FrameType.FLAT && <FlatFilter filter={filter} onSelect={setFilter} />}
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
