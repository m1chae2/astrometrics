/**
 * @file lastFocusedWindow.ts
 * @description Tells whether this window is the one a request from outside should act on. The backend sends a
 * request such as `ui:show` to every open window. In the desktop app, only the window the user used last acts
 * on it; the others ignore it. In a plain browser there is one window, so it always acts.
 */

/**
 * Asks whether this window is the app window the user used last.
 *
 * @returns True when this window should act on a request from outside. True too when the desktop app's answer is
 *     not available (a plain browser, an older desktop app, or a failed call), so a request is never lost.
 */
export async function isLastFocusedWindow(): Promise<boolean> {
  const ask = window.astrometrics?.app?.isLastFocusedWindow;
  if (!ask) return true;
  try {
    return await ask();
  } catch {
    return true;
  }
}
