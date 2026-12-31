/**
 * @file useDeselect.ts
 * @description Clears the Observation Manager's selection on a press outside the Image Planner, and on
 * Escape. A press on a card or a row picks that one by itself, so it does not clear first.
 */
import { useEffect } from 'react';

/** Places where a press leaves the selection as it is. */
const KEEPS_SELECTION = [
    // The Image Planner and what acts on the picked target elsewhere.
    '.target-planner__planner', '.target-planner .observation-library__error', '.last-image-viewer__head',
    // What the planner or a card draws elsewhere: select lists, dialogs, messages.
    '.popover__menu', '[role="dialog"]', '.toast-container',
    // Another target picks itself, and so does a row of the Calibration card.
    '.imaging-card:not([aria-label="Calibration"])', '.imaging-card .exposure-rows__pick', '.observation-row-wrap',
].join(', ');

/** Says whether a press is on an element's scrollbar. */
function isOnScrollbar(event: PointerEvent, element: Element): boolean {
    const scrolls = element.scrollHeight > element.clientHeight || element.scrollWidth > element.clientWidth;
    return scrolls && element.clientWidth > 0
        && (event.offsetX >= element.clientWidth || event.offsetY >= element.clientHeight);
}

/**
 * Listens while the display is shown.
 * @param isActive Whether a selection can be cleared now.
 * @param isEditingRow True while a row is loaded: Escape then only leaves the row.
 * @param clear Clears the selection.
 */
export function useDeselect(isActive: boolean, isEditingRow: boolean, clear: () => void): void {
    useEffect(() => {
        if (!isActive) return undefined;
        /** Clears on a press outside. */
        const handlePress = (event: PointerEvent) => {
            const pressed = event.target;
            if (!(pressed instanceof Element) || pressed.closest(KEEPS_SELECTION)) return;
            if (!isOnScrollbar(event, pressed)) clear();
        };
        /** Clears on Escape, unless a field, a row edit, a list or a dialog takes the key. */
        const handleKey = (event: KeyboardEvent) => {
            if (event.key !== 'Escape' || event.defaultPrevented || isEditingRow) return;
            const focused = event.target;
            if (focused instanceof Element && focused.closest('input, textarea, select')) return;
            if (document.querySelector('[role="dialog"], .popover__menu')) return;
            clear();
        };
        document.addEventListener('pointerdown', handlePress, true);
        document.addEventListener('keydown', handleKey, true);
        return () => {
            document.removeEventListener('pointerdown', handlePress, true);
            document.removeEventListener('keydown', handleKey, true);
        };
    }, [isActive, isEditingRow, clear]);
}
