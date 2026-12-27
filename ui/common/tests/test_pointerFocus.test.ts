/**
 * @fileoverview Tests that a control clicked with the mouse gets no keyboard frame when a key that has
 * nothing to do with it is pressed, such as the one for a screenshot, and that the keyboard's own keys
 * bring the frame back.
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { POINTER_FOCUS_ATTRIBUTE, watchPointerFocus } from '../utils/pointerFocus';

describe('watchPointerFocus', () => {
  let stop: () => void;
  let button: HTMLButtonElement;
  const press = (key: string) => button.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
  const click = (detail: number) => {
    button.focus();
    button.dispatchEvent(new MouseEvent('click', { bubbles: true, detail }));
  };

  beforeEach(() => {
    button = document.body.appendChild(document.createElement('button'));
    stop = watchPointerFocus();
  });
  afterEach(() => { stop(); button.remove(); });

  it('keeps the mark through the screenshot key and modifiers', () => {
    click(1);
    ['PrintScreen', 'Shift', 'Meta', 'Control'].forEach(press);
    expect(button.hasAttribute(POINTER_FOCUS_ATTRIBUTE)).toBe(true);
  });

  it('takes the mark off for a key that moves or uses the focus', () => {
    click(1);
    press('Tab');
    expect(button.hasAttribute(POINTER_FOCUS_ATTRIBUTE)).toBe(false);
  });

  it('does not mark a control used with the keyboard', () => {
    click(0);
    expect(button.hasAttribute(POINTER_FOCUS_ATTRIBUTE)).toBe(false);
  });
});
