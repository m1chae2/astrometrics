/**
 * @file test_lastFocusedWindow.test.ts
 * @description Checks that a window acts on a request from outside only when the desktop app says it is the window
 * used last, and that a plain browser, or a failed answer, still acts.
 */

import { afterEach, describe, expect, it } from 'vitest';
import { isLastFocusedWindow } from '../utils/lastFocusedWindow';

describe('isLastFocusedWindow', () => {
  afterEach(() => {
    delete (window as any).astrometrics;
  });

  /** A plain browser has one window, which acts. */
  it('acts when there is no desktop app', async () => {
    expect(await isLastFocusedWindow()).toBe(true);
  });

  /** The desktop app's answer decides. */
  it('follows the desktop app answer', async () => {
    (window as any).astrometrics = { app: { isLastFocusedWindow: async () => false } };
    expect(await isLastFocusedWindow()).toBe(false);
    (window as any).astrometrics = { app: { isLastFocusedWindow: async () => true } };
    expect(await isLastFocusedWindow()).toBe(true);
  });

  /** A failed answer never loses the request. */
  it('acts when the answer fails', async () => {
    (window as any).astrometrics = {
      app: {
        isLastFocusedWindow: async () => {
          throw new Error('no answer');
        },
      },
    };
    expect(await isLastFocusedWindow()).toBe(true);
  });
});
