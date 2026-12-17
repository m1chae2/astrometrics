/**
 * @fileoverview Unit tests for electron/window_capture.js. A window picture
 * may be written only as a plain `.png` name directly inside the user guides'
 * picture folder or the scratch folder. These tests check that every other
 * path is refused, and that an accepted path gets the picture.
 */

import fs from 'fs';
import os from 'os';
import path from 'path';
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import {
  GUIDE_ASSETS_FOLDER,
  captureFolders,
  captureWindowToFile,
  resolveCapturePath,
} from '../../electron/window_capture.js';

describe('window_capture', () => {
  let root: string;
  let allowed: string;
  let outside: string;

  beforeEach(() => {
    root = fs.mkdtempSync(path.join(os.tmpdir(), 'window-capture-'));
    allowed = path.join(root, 'assets');
    outside = path.join(root, 'outside');
    fs.mkdirSync(path.join(allowed, 'deeper'), { recursive: true });
    fs.mkdirSync(outside);
  });

  afterEach(() => {
    fs.rmSync(root, { recursive: true, force: true });
  });

  /** The guides folder is under the app folder, and the scratch folder follows. */
  it('lists the guides folder and the scratch folder', () => {
    const folders = captureFolders('/repo');
    expect(folders[0]).toBe(path.join('/repo', GUIDE_ASSETS_FOLDER));
    expect(folders).toHaveLength(2);
  });

  /** A plain .png name directly in an allowed folder is accepted. */
  it('accepts a png name in an allowed folder', () => {
    const accepted = resolveCapturePath(path.join(allowed, 'planetarium.png'), [allowed]);
    expect(accepted).toBe(path.join(fs.realpathSync(allowed), 'planetarium.png'));
  });

  /** Other folders, subfolders, endings, odd names and links are refused. */
  it('refuses every other path', () => {
    fs.symlinkSync(outside, path.join(allowed, 'linked'));
    fs.symlinkSync(path.join(outside, 'x.png'), path.join(allowed, 'trap.png'));
    for (const bad of [
      path.join(outside, 'shot.png'),
      path.join(allowed, 'deeper', 'shot.png'),
      path.join(allowed, 'linked', 'shot.png'),
      path.join(allowed, '..', 'outside', 'shot.png'),
      path.join(allowed, 'trap.png'),
      path.join(allowed, 'shot.jpg'),
      path.join(allowed, '.hidden.png'),
      path.join(allowed, 'a b.png'),
      path.join(allowed, `${'x'.repeat(81)}.png`),
      'relative/shot.png',
      '',
      42,
      null,
    ]) {
      expect(resolveCapturePath(bad, [allowed])).toBeNull();
    }
  });

  /** An accepted path gets the window's PNG bytes, replacing an old file. */
  it('writes the picture to an accepted path', async () => {
    const target = path.join(allowed, 'shot.png');
    fs.writeFileSync(target, 'old');
    const win = { webContents: { capturePage: async () => ({ toPNG: () => Buffer.from('png-bytes') }) } };
    const written = await captureWindowToFile(win, target, [allowed]);
    expect(written).toBe(path.join(fs.realpathSync(allowed), 'shot.png'));
    expect(fs.readFileSync(target, 'utf8')).toBe('png-bytes');
    expect(fs.readdirSync(allowed).filter((name) => name.endsWith('.tmp'))).toEqual([]);
  });

  /** A refused path never asks the window for a picture. */
  it('does not capture for a refused path', async () => {
    let captured = false;
    const win = {
      webContents: {
        capturePage: async () => {
          captured = true;
          return { toPNG: () => Buffer.from('') };
        },
      },
    };
    expect(await captureWindowToFile(win, path.join(outside, 'shot.png'), [allowed])).toBeNull();
    expect(captured).toBe(false);
  });

  /** Two saves of one file at once each use their own temporary file. */
  it('saves the same file twice at once without a clash', async () => {
    const target = path.join(allowed, 'shot.png');
    const win = { webContents: { capturePage: async () => ({ toPNG: () => Buffer.from('png-bytes') }) } };
    const results = await Promise.all([
      captureWindowToFile(win, target, [allowed]),
      captureWindowToFile(win, target, [allowed]),
    ]);
    expect(results[0]).toBe(results[1]);
    expect(fs.readFileSync(target, 'utf8')).toBe('png-bytes');
    expect(fs.readdirSync(allowed).filter((name) => name.endsWith('.tmp'))).toEqual([]);
  });
});
