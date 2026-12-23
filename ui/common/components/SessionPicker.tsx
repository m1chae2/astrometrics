/**
 * Description: A picker for choosing which observing night a view shows.
 * It is the shared PopoverSelect with a first "live" choice (no night picked, so the view
 * shows what is happening now). Below it come the past nights the caller lists.
 * The Planetarium toolbar and the Observatory Manager both use it.
 */

import React from 'react';
import { PopoverSelect, PopoverSelectOption } from './PopoverSelect';

/** One past night the picker can offer. */
export type SessionPickerOption = PopoverSelectOption;

export interface SessionPickerProps {
    /** The name of the picker for screen readers, such as "Night". */
    label: string;
    /** The past nights to offer, in the order to show them. */
    options: SessionPickerOption[];
    /** The id of the picked night, or null for the live choice. */
    selectedId: string | null;
    /** Called with the picked id, or null when the live choice is picked. */
    onSelect: (id: string | null) => void;
    /** The text of the live choice. Defaults to "Live". */
    liveLabel?: string;
    /** The heading the live choice is listed under, when the options have groups. Optional. */
    liveGroup?: string;
    /** Makes the picker fill the width of its container. */
    fill?: boolean;
    /** "regular" (the default), or "compact": a small button for toolbars. */
    size?: 'regular' | 'compact';
    /** Extra class names for the outer element, for layout. */
    className?: string;
}

/**
 * Shows the night picker: a PopoverSelect whose empty choice is the live one.
 *
 * @param props See {@link SessionPickerProps}.
 * @returns The picker.
 */
export const SessionPicker: React.FC<SessionPickerProps> = ({ liveLabel = 'Live', liveGroup, ...rest }) => (
    <PopoverSelect {...rest} emptyLabel={liveLabel} emptyGroup={liveGroup} />
);
