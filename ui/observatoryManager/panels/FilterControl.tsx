/**
 * @file FilterControl.tsx
 * @description The filter row of the Camera panel. It shows which filter is in place and changes it.
 * With no filter wheel it shows a dash.
 */

import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { PopoverSelect } from '../../common/components/PopoverSelect';
import { callBackend } from '../../common/services/backendApi';
import { emitToast } from '../../common/utils/emitToast';
import { deviceNumber, INDI_DEVICES_QUERY_KEY, type IndiDevice, useIndiDevices } from '../hooks/useIndiDevices';

/** The names of a wheel's slots look like this, followed by the slot number. */
const SLOT_NAME_PREFIX = 'FILTER_SLOT_NAME_';

export interface FilterControlProps {
    /** True when the app may not command the equipment. The picker is off. */
    disabled?: boolean;
}

/**
 * Finds the filter wheel. A camera can list filters too (the camera simulator does), so a device with no
 * camera settings is picked first.
 * @param devices The devices.
 * @return The device that lists filter names, or undefined when none does.
 */
function findFilterWheel(devices: IndiDevice[]): IndiDevice | undefined {
    const withFilters = devices.filter((device) => device.properties['FILTER_NAME']);
    return withFilters.find((device) => !device.properties['CCD_TEMPERATURE'] && !device.properties['CCD_EXPOSURE'])
        ?? withFilters[0];
}

/**
 * Lists the named filters of a wheel in slot order.
 * @param wheel The filter wheel.
 * @return The slot number and name of each slot that has a name.
 */
function filterSlots(wheel: IndiDevice | undefined): { slot: number; name: string }[] {
    return Object.entries(wheel?.properties['FILTER_NAME']?.elements ?? {})
        .map(([element, name]) => ({ slot: Number(element.replace(SLOT_NAME_PREFIX, '')), name: String(name ?? '').trim() }))
        .filter(({ name }) => name !== '')
        .sort((first, second) => first.slot - second.slot);
}

/**
 * Shows the filter in place with a picker to change it.
 * @param props See {@link FilterControlProps}.
 * @return The row.
 */
export const FilterControl: React.FC<FilterControlProps> = ({ disabled = false }) => {
    const [changing, setChanging] = useState(false);
    const queryClient = useQueryClient();
    const { data: devices = [] } = useIndiDevices();
    const wheel = findFilterWheel(devices);
    const slots = filterSlots(wheel);
    const current = slots.find(({ slot }) => slot === deviceNumber(wheel, 'FILTER_SLOT', 'FILTER_SLOT_VALUE'))?.name ?? null;

    /** Sends the picked filter, unless it is already in place, then reads the devices again. */
    const pick = async (name: string | null): Promise<void> => {
        if (disabled || changing || name === null || name === current) return;
        setChanging(true);
        try {
            const accepted = await callBackend('telescope:set_filter', { filter_name: name });
            if (!accepted) emitToast('The filter did not change', 'error');
        } catch {
            // callBackend has already shown the error message, so no second one is added here.
        } finally {
            await queryClient.invalidateQueries({ queryKey: INDI_DEVICES_QUERY_KEY });
            setChanging(false);
        }
    };

    return (
        <div className="camera-control__row">
            <h4 className="limits-tab__heading">Filter</h4>
            {slots.length === 0 ? <output aria-label="Filter">—</output> : (
                <div className="camera-control__picker">
                    <PopoverSelect
                        label="Filter"
                        options={slots.map(({ name }) => ({ id: name, label: name }))}
                        selectedId={current}
                        onSelect={(name) => { void pick(name); }}
                        disabled={disabled || changing}
                        size="compact"
                        fill
                    />
                </div>
            )}
        </div>
    );
};
