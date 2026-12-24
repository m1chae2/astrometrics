/**
 * What the start screen says when Astrometrics does not start as it should.
 *
 * The message takes the place of the logo in the start screen's own panel, so it looks like
 * the rest of the app. The panel and its buttons are drawn by `splash.html`.
 */

/**
 * One message with its buttons. The first button is the main one.
 *
 * @typedef {{heading: string, detail: string, buttons: {id: 'retry' | 'logs' | 'quit', label: string}[]}} StartMessage
 */

const OPEN_LOGS = { id: 'logs', label: 'Open Logs' };
const QUIT = { id: 'quit', label: 'Quit' };

/**
 * Chooses the message for the reason the wait ended.
 *
 * A start that crashed offers no "Try Again": looking again at a program that has ended finds
 * the same thing.
 *
 * @param {string} reason `warmUpFailureReason` of the backend manager.
 * @returns {StartMessage | null} Null when the app can open anyway.
 */
export function startMessage(reason) {
  switch (reason) {
    case 'starting':
      return {
        heading: 'Still Starting',
        detail: 'Astrometrics is taking longer than usual.',
        buttons: [{ id: 'retry', label: 'Keep Waiting' }, QUIT],
      };
    case 'unreachable':
      return {
        heading: 'Astrometrics Could Not Start',
        detail: 'Try again, or quit and open it again.',
        buttons: [{ id: 'retry', label: 'Try Again' }, OPEN_LOGS, QUIT],
      };
    case 'exited':
      return {
        heading: 'Astrometrics Could Not Start',
        detail: 'Quit and open it again. If this keeps happening, the logs say why.',
        buttons: [QUIT, OPEN_LOGS],
      };
    default:
      return null;
  }
}

/**
 * Shows a message on the start screen and waits for a button. Closing the window counts as Quit.
 *
 * @param {import('electron').BrowserWindow} splashWindow The start screen.
 * @param {StartMessage} message What to show.
 * @returns {Promise<string>} The id of the pressed button.
 */
export async function askOnSplash(splashWindow, message) {
  // A start screen floats above everything; a message must not cover the logs it opens.
  splashWindow.setAlwaysOnTop(false);
  splashWindow.setSkipTaskbar(false);
  splashWindow.show();
  let onClosed;
  const closed = new Promise((resolve) => {
    onClosed = () => resolve('quit');
    splashWindow.once('closed', onClosed);
  });
  const pressed = splashWindow.webContents.executeJavaScript(`askUser(${JSON.stringify(message)})`);
  try {
    return await Promise.race([pressed, closed]);
  } catch {
    // The page went away with its window.
    return 'quit';
  } finally {
    splashWindow.removeListener('closed', onClosed);
  }
}
