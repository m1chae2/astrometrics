/**
 * @fileoverview Saves a picture of the app's main window, for the user guides.
 *
 * The backend's `ui:capture_window` call sends the `capture-window` event
 * with a PNG file path. The main window passes the path here over IPC. The
 * renderer must not be able to write a file just anywhere, so this module
 * accepts only:
 *
 * 1. a `.png` file name of letters, digits, `_` and `-`, and
 * 2. a folder that is exactly the user guides' picture folder in the source
 *    checkout, or the backend's scratch folder (after following links).
 *
 * An existing link at the file's place is refused too, so a link cannot send
 * the picture somewhere else. The picture is written to a temporary file and
 * then renamed, so the backend never reads half a file.
 */

import fs from 'fs';
import os from 'os';
import path from 'path';

/** The user guides' picture folder, from the top of the source checkout. */
export const GUIDE_ASSETS_FOLDER = path.join('documentation', 'user_interface', 'user_guides', 'assets');

/**
 * Gives the backend's scratch folder (`~/.cache/astrometrics`, or
 * `$XDG_CACHE_HOME/astrometrics` when that is set).
 *
 * This matches `scratch_directory()` in `astrometricslib/foundation/paths.py`.
 * Electron keeps the user's own environment, so under a launcher that moves
 * the cache (the simulator) the backend saves to the real cache folder it is
 * given in `ASTROMETRICS_REAL_CACHE_HOME`, which is this folder.
 *
 * @returns {string} The folder's path.
 */
export function scratchDirectory() {
  const cacheRoot = process.env.XDG_CACHE_HOME || path.join(os.homedir(), '.cache');
  return path.join(cacheRoot, 'astrometrics');
}

/** A picture file name: letters, digits, `_` and `-`, at most 80, then `.png`. */
const CAPTURE_FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}\.png$/;

/** Counts the saves, so two saves of one file never share a temporary file. */
let captureCounter = 0;

/**
 * Gives the folders a window picture may go to.
 *
 * @param {string} appRoot The app's folder (`app.getAppPath()`), which is the
 *   top of the source checkout when the app runs from it.
 * @returns {string[]} The user guides' picture folder and the scratch folder.
 */
export function captureFolders(appRoot) {
  return [path.join(appRoot, GUIDE_ASSETS_FOLDER), scratchDirectory()];
}

/**
 * Checks a window picture path and gives the path to write.
 *
 * @param {unknown} candidate The path the renderer sent.
 * @param {string[]} folders The allowed folders, from `captureFolders`.
 * @returns {string|null} The path to write (in the folder's real location),
 *   or null when it is refused.
 */
export function resolveCapturePath(candidate, folders) {
  if (typeof candidate !== 'string' || !candidate || !path.isAbsolute(candidate)) return null;
  const fileName = path.basename(candidate);
  if (!CAPTURE_FILE_NAME.test(fileName)) return null;
  let realParent;
  try {
    realParent = fs.realpathSync(path.dirname(candidate));
  } catch {
    return null;
  }
  const allowed = folders.some((folder) => {
    try {
      return fs.realpathSync(folder) === realParent;
    } catch {
      return false;
    }
  });
  if (!allowed) return null;
  const target = path.join(realParent, fileName);
  try {
    if (!fs.lstatSync(target).isFile()) return null;
  } catch {
    // No file there yet, which is fine.
  }
  return target;
}

/**
 * Saves a picture of a window to a checked path.
 *
 * @param {{webContents: {capturePage: () => Promise<{toPNG: () => Buffer}>}}} win
 *   The window to save.
 * @param {unknown} candidate The path the renderer sent.
 * @param {string[]} folders The allowed folders, from `captureFolders`.
 * @returns {Promise<string|null>} The path written, or null when the path was
 *   refused.
 */
export async function captureWindowToFile(win, candidate, folders) {
  const target = resolveCapturePath(candidate, folders);
  if (!target) return null;
  const image = await win.webContents.capturePage();
  captureCounter += 1;
  const temporary = `${target}.${process.pid}.${captureCounter}.tmp`;
  await fs.promises.writeFile(temporary, image.toPNG());
  await fs.promises.rename(temporary, target);
  return target;
}
