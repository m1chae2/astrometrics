/**
 * @file useDisplayShortcuts.ts
 * @description Keyboard switching between displays, in this window only. Ctrl+1 to Ctrl+6 (Cmd on a Mac)
 * open the enabled displays in the menu's order, and Ctrl+Tab goes back to the display shown before. They do
 * nothing while a dialog that blocks the window is open.
 */

import { useEffect, useRef } from 'react';
import { getEnabledDisplayModes } from '../constants/displayFlags';

/** A dialog that holds the window until it is answered or closed. */
const BLOCKING_DIALOG = '[aria-modal="true"]';

/**
 * Tells whether this computer is a Mac, where the Cmd key does what Ctrl does elsewhere.
 * @return True on a Mac.
 */
const isMac = (): boolean => /Mac/i.test(navigator.platform);

/**
 * Listens for the display shortcuts.
 * @param mode The display shown now.
 * @param config The app settings, which say which displays are on.
 */
export function useDisplayShortcuts(mode: string, config: Record<string, Record<string, unknown>> | null | undefined): void {
    const shown = useRef({ current: mode, previous: null as string | null });
    useEffect(() => {
        if (shown.current.current !== mode) shown.current = { current: mode, previous: shown.current.current };
    }, [mode]);

    useEffect(() => {
        /**
         * Switches display on a shortcut, the same way the menu does.
         * @param event The key press.
         */
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.defaultPrevented || event.altKey || event.shiftKey) return;
            let wanted: string | null | undefined;
            if (event.ctrlKey && !event.metaKey && event.key === 'Tab') {
                wanted = shown.current.previous;
            } else if (/^[1-9]$/.test(event.key) && (isMac() ? event.metaKey : event.ctrlKey)) {
                wanted = getEnabledDisplayModes(config ?? {})[Number(event.key) - 1];
            }
            if (!wanted || document.querySelector(BLOCKING_DIALOG)) return;
            event.preventDefault();
            window.dispatchEvent(new CustomEvent('astrometrics:modeChange', { detail: wanted }));
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [config]);
}
