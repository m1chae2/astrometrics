/**
 * @fileoverview Tests for electron/last_focused_window.js, which remembers the app window used last so a request
 * from outside (`ui:show`, a link through the single-instance lock) goes to that one window. The windows are fakes.
 */

import { describe, expect, it } from 'vitest';
import { createLastFocusedWindowTracker } from '../../electron/last_focused_window.js';

/** A fake window with a renderer and a destroyed flag. */
class FakeWindow {
  destroyed = false;
  webContents = {};
  isDestroyed() {
    return this.destroyed;
  }
}

describe('last focused window tracker', () => {
  /** Before any focus event, requests go to the main window. */
  it('answers with the main window until another window is focused', () => {
    const main = new FakeWindow();
    const tracker = createLastFocusedWindowTracker(() => main);
    expect(tracker.current()).toBe(main);
    expect(tracker.isCurrent(main.webContents)).toBe(true);
  });

  /** Focusing a second app window moves the answer to it, and only that window's renderer counts. */
  it('remembers the last app window that got focus', () => {
    const main = new FakeWindow();
    const other = new FakeWindow();
    const tracker = createLastFocusedWindowTracker(() => main);
    tracker.remember(other);
    expect(tracker.current()).toBe(other);
    expect(tracker.isCurrent(other.webContents)).toBe(true);
    expect(tracker.isCurrent(main.webContents)).toBe(false);
  });

  /** Focus on an outside program raises no app event, so nothing calls remember and the answer stays. */
  it('keeps its answer when no app window gets focus', () => {
    const main = new FakeWindow();
    const other = new FakeWindow();
    const tracker = createLastFocusedWindowTracker(() => main);
    tracker.remember(other);
    // (An outside program takes focus: no event reaches the tracker.)
    expect(tracker.current()).toBe(other);
  });

  /** A closed window is forgotten; the main window is the fallback, and with none there is no window. */
  it('falls back to the main window, then to nothing, when windows are gone', () => {
    const main = new FakeWindow();
    const other = new FakeWindow();
    const tracker = createLastFocusedWindowTracker(() => main);
    tracker.remember(other);
    other.destroyed = true;
    expect(tracker.current()).toBe(main);
    main.destroyed = true;
    expect(tracker.current()).toBeNull();
    expect(tracker.isCurrent(main.webContents)).toBe(false);
  });
});
