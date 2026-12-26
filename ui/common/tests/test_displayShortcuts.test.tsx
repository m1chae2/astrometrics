/**
 * @file test_displayShortcuts.test.tsx
 * @description Tests of the keyboard switching between displays.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, renderHook } from '@testing-library/react';
import { useDisplayShortcuts } from '../hooks/useDisplayShortcuts';

/** Listens for the switches asked for, as the app does. */
function switches() {
    const asked = vi.fn();
    const listener = (event: Event) => asked((event as CustomEvent).detail);
    window.addEventListener('astrometrics:modeChange', listener);
    return { asked, stop: () => window.removeEventListener('astrometrics:modeChange', listener) };
}

describe('the display shortcuts', () => {
    let stop = () => {};
    afterEach(() => { stop(); document.body.innerHTML = ''; });

    it('opens the enabled displays by number, in the menu\'s order', () => {
        const heard = switches();
        stop = heard.stop;
        renderHook(() => useDisplayShortcuts('Image Viewer', { Frontend: { enable_image_processing: 'false' } }));
        fireEvent.keyDown(window, { key: '2', ctrlKey: true });
        fireEvent.keyDown(window, { key: '6', ctrlKey: true });
        fireEvent.keyDown(window, { key: '2' });
        expect(heard.asked.mock.calls).toEqual([['Astronomy Manager']]);
    });

    it('goes back to the display shown before', () => {
        const heard = switches();
        stop = heard.stop;
        const { rerender } = renderHook(({ mode }) => useDisplayShortcuts(mode, {}), { initialProps: { mode: 'Image Viewer' } });
        fireEvent.keyDown(window, { key: 'Tab', ctrlKey: true });
        expect(heard.asked).not.toHaveBeenCalled();
        rerender({ mode: 'Planetarium' });
        fireEvent.keyDown(window, { key: 'Tab', ctrlKey: true });
        rerender({ mode: 'Image Viewer' });
        fireEvent.keyDown(window, { key: 'Tab', ctrlKey: true });
        expect(heard.asked.mock.calls).toEqual([['Image Viewer'], ['Planetarium']]);
    });

    it('does nothing while a dialog is open', () => {
        const heard = switches();
        stop = heard.stop;
        document.body.innerHTML = '<div role="dialog" aria-modal="true"></div>';
        renderHook(() => useDisplayShortcuts('Image Viewer', {}));
        fireEvent.keyDown(window, { key: '3', ctrlKey: true });
        expect(heard.asked).not.toHaveBeenCalled();
    });
});
