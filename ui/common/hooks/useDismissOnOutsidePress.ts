/**
 * @fileoverview useDismissOnOutsidePress: closes an open menu when the user presses anywhere else in
 * the window. Every menu of the app uses it.
 *
 * The bars at the top move the window, and the system keeps their clicks from the app. So while a menu
 * is open, the page is marked (`data-menu-open`), and the bars' stylesheets take their clicks back.
 */

import { useEffect, useRef, type RefObject } from 'react';

/** The mark on the page while a menu is open. */
export const MENU_OPEN_ATTRIBUTE = 'data-menu-open';

/** How many menus are open. */
let openMenus = 0;

/**
 * Closes a menu on a press outside it, or when the window loses the focus.
 *
 * @param isOpen True while the menu is shown.
 * @param insideRefs What belongs to the menu: the menu itself, and the control that opens it.
 * @param onDismiss Called for a press outside all of them.
 */
export function useDismissOnOutsidePress(
    isOpen: boolean,
    insideRefs: readonly RefObject<HTMLElement | null>[],
    onDismiss: () => void,
): void {
    // Read at the press, so a new array or function on each render does not start the listening again.
    const latest = useRef({ insideRefs, onDismiss });
    useEffect(() => { latest.current = { insideRefs, onDismiss }; });

    useEffect(() => {
        if (!isOpen) return undefined;
        const dismiss = () => latest.current.onDismiss();
        const handlePress = (event: Event) => {
            const isInside = latest.current.insideRefs.some((ref) => ref.current?.contains(event.target as Node));
            if (!isInside) dismiss();
        };
        openMenus += 1;
        document.documentElement.setAttribute(MENU_OPEN_ATTRIBUTE, '');
        // In the capture phase, so a press counts also where it is handled and stopped, as on the sky map.
        document.addEventListener('mousedown', handlePress, true);
        window.addEventListener('blur', dismiss);
        return () => {
            openMenus -= 1;
            if (openMenus === 0) document.documentElement.removeAttribute(MENU_OPEN_ATTRIBUTE);
            document.removeEventListener('mousedown', handlePress, true);
            window.removeEventListener('blur', dismiss);
        };
    }, [isOpen]);
}
