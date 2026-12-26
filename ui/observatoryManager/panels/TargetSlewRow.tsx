/**
 * @file TargetSlewRow.tsx
 * @description The row at the top of the Mount tab: pick a target from the library, then slew to it.
 * The picked target is the app's shared target, so Start Alignment and the other displays use it too.
 * The choices are what the mount would take now; they hold still while the list is open.
 */

import React, { useState } from 'react';
import { Button } from '../../common/components/Button';
import { PopoverSelect, type PopoverSelectOption } from '../../common/components/PopoverSelect';
import { targetListId, type TargetListEntry } from '../../common/hooks/targetListFiltering';
import { CommandGate } from '../CommandGate';

/** Properties of {@link TargetSlewRow}. */
export interface TargetSlewRowProps {
    /** The targets to offer, from {@link targetOptions}. */
    options: PopoverSelectOption[];
    /** The id of the app's picked target, or null when there is none. */
    selectedId: string | null;
    /** Picks a target. */
    onSelect: (targetId: string) => void;
    /** Moves the mount to the picked target. */
    onSlew: (targetId: string) => Promise<unknown> | void;
    /** True when the app may not command the mount. */
    disabled: boolean;
    /** Why the app may not command the mount. */
    disabledReason: string;
}

/**
 * Turns the library's targets into the picker's choices, in name order ("M 9" before "M 13").
 * The picked target is added when the library does not list it, so the button always names what it slews to.
 * @param targets The library's targets.
 * @param selectedId The id of the picked target, or null.
 * @return The choices.
 */
export function targetOptions(targets: readonly (TargetListEntry | string)[], selectedId: string | null): PopoverSelectOption[] {
    const options = targets.map((target) => {
        const id = typeof target === 'string' ? target : targetListId(target);
        const name = typeof target === 'string' ? target : String(target.name || id);
        return { id, label: name.replace(/_/g, ' ') };
    }).filter((option) => option.id);
    if (selectedId && !options.some((option) => option.id === selectedId)) {
        options.push({ id: selectedId, label: selectedId.replace(/_/g, ' ') });
    }
    return options.sort((first, second) => first.label.localeCompare(second.label, undefined, { numeric: true }));
}

/**
 * Shows the target picker and the Slew to Target button.
 * @param props See {@link TargetSlewRowProps}.
 * @return The row.
 */
export const TargetSlewRow: React.FC<TargetSlewRowProps> = ({
    options, selectedId, onSelect, onSlew, disabled, disabledReason,
}) => {
    // A list that changes under the pointer would make the wrong target easy to hit.
    const [isOpen, setIsOpen] = useState(false);
    const [shown, setShown] = useState(options);
    if (!isOpen && shown !== options) setShown(options);
    // A picked target that is not offered is not slewed to.
    const offeredId = shown.some((option) => option.id === selectedId) ? selectedId : null;
    return (
        <div className="target-slew-row">
            <PopoverSelect
                label="Target"
                options={shown}
                onOpenChange={setIsOpen}
                selectedId={offeredId}
                onSelect={(id) => { if (id) onSelect(id); }}
                placeholder="Choose a target"
                size="compact"
                searchable
                fill
            />
            <CommandGate disabled={disabled} reason={disabledReason} className="command-gate--inline">
                <Button
                    variant="primary"
                    size="small"
                    disabled={disabled || !offeredId}
                    onClick={() => (offeredId ? onSlew(offeredId) : false)}
                >
                    Slew to Target
                </Button>
            </CommandGate>
        </div>
    );
};
