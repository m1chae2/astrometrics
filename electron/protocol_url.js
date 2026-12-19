/**
 * @fileoverview Reads astrometrics:// links into the message the window gets.
 * Kept apart from main.js so it can be tested without Electron.
 */

/** The view a target link opens when it names none. */
export const DEFAULT_TARGET_LINK_MODE = 'Image Processing';

/**
 * Reads an astrometrics:// link.
 * Examples:
 *   astrometrics://mode/Planetarium          -> 'Planetarium'
 *   astrometrics://target/M31?mode=Planetarium -> { mode: 'Planetarium', target: 'M31' }
 *   astrometrics://target/M31                -> { mode: 'Image Processing', target: 'M31' }
 *
 * The result is the payload of one `navigate-mode` message. The window
 * handles the view and the target together, as it does for a script's
 * `app.show(view, target=...)`.
 *
 * @param {string} rawUrl The link.
 * @returns {string|{mode: string, target: string}|null} The payload, or null when the link asks for nothing.
 */
export function parseProtocolUrl(rawUrl) {
  const parsed = new URL(rawUrl);
  const host = parsed.hostname || parsed.host;
  const pathname = parsed.pathname.replace(/^\/+/, '');

  if (host === 'mode' || pathname.startsWith('mode/')) {
    const mode = decodeURIComponent(host === 'mode' ? pathname : pathname.replace(/^mode\//, ''));
    return mode || null;
  }
  if (host === 'target' || pathname.startsWith('target/')) {
    const target = decodeURIComponent(host === 'target' ? pathname : pathname.replace(/^target\//, ''));
    if (!target) return null;
    return { mode: parsed.searchParams.get('mode') || DEFAULT_TARGET_LINK_MODE, target };
  }
  return null;
}
