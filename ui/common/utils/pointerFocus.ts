/**
 * @fileoverview Keeps the keyboard's focus frame away from what the mouse clicked. Browsers draw the
 * frame as soon as any key is pressed, also the one for a screenshot, around the control that was
 * clicked last. Here a clicked control is marked, and `index.css` draws no frame on it. The mark goes
 * when a key moves the focus or acts on the control, so keyboard users always see where they are.
 */

/** The mark on a control that got the focus from the mouse. */
export const POINTER_FOCUS_ATTRIBUTE = 'data-pointer-focus';

/** The keys that use the focused control or move the focus. */
const NAVIGATION_KEYS = new Set([
  'Tab', 'Enter', ' ', 'Escape', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown',
]);

/**
 * Starts marking the controls that the mouse focuses.
 *
 * @param root The document to watch.
 * @returns A function that stops it.
 */
export function watchPointerFocus(root: Document = document): () => void {
  /** Takes the mark off every control but one. */
  const clear = (except?: Element | null) => {
    root.querySelectorAll(`[${POINTER_FOCUS_ATTRIBUTE}]`).forEach((element) => {
      if (element !== except) element.removeAttribute(POINTER_FOCUS_ATTRIBUTE);
    });
  };
  /** Marks what has the focus once the click is over. */
  const onClick = (event: MouseEvent) => {
    // A click made with Enter or Space has no click count.
    if (event.detail === 0) return;
    const focused = root.activeElement;
    clear(focused);
    if (focused && focused !== root.body) focused.setAttribute(POINTER_FOCUS_ATTRIBUTE, '');
  };
  /** Gives the frame back to the keyboard. */
  const onKeyDown = (event: KeyboardEvent) => {
    if (NAVIGATION_KEYS.has(event.key)) clear();
  };
  root.addEventListener('click', onClick);
  root.addEventListener('keydown', onKeyDown, true);
  return () => {
    root.removeEventListener('click', onClick);
    root.removeEventListener('keydown', onKeyDown, true);
    clear();
  };
}
