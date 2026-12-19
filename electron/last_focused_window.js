/**
 * @fileoverview Remembers which app window was focused last.
 *
 * A request from outside the app, such as `ui:show` or a link that reaches the
 * running app through the single-instance lock, goes to one window: the app
 * window the user used last. Electron's `browser-window-focus` event fires
 * only for the app's own windows, so focus moving to an outside program (a
 * launcher, for example) changes nothing here. The tracker holds windows
 * only; it does not touch Electron, so it is tested with fakes.
 */

/**
 * Creates a tracker of the last-focused app window.
 *
 * @param {() => ({isDestroyed: () => boolean}|null)} getMainWindow Gives the
 *   main window, which is the answer until another window has been focused.
 * @returns {{
 *   remember: (win: object) => void,
 *   current: () => (object|null),
 *   isCurrent: (webContents: object) => boolean
 * }} The tracker.
 */
export function createLastFocusedWindowTracker(getMainWindow) {
  let lastFocused = null;

  /**
   * Tells whether a window is still usable.
   * @param {{isDestroyed: () => boolean}|null} win The window.
   * @returns {boolean} True when it exists and is not destroyed.
   */
  const isAlive = (win) => Boolean(win) && !win.isDestroyed();

  /**
   * Gives the window that requests from outside should go to.
   * @returns {object|null} The last-focused window, else the main window, else null.
   */
  const current = () => {
    if (isAlive(lastFocused)) return lastFocused;
    const main = getMainWindow();
    return isAlive(main) ? main : null;
  };

  return {
    /**
     * Remembers a window the user just focused.
     * @param {object} win The window that got focus.
     */
    remember(win) {
      if (isAlive(win)) lastFocused = win;
    },
    current,
    /**
     * Tells whether a renderer belongs to the remembered window.
     * @param {object} webContents The renderer that asks.
     * @returns {boolean} True when it is the remembered window's renderer.
     */
    isCurrent(webContents) {
      const win = current();
      return Boolean(win) && win.webContents === webContents;
    },
  };
}
