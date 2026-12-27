/**
 * Tests for the messages the start screen shows when Astrometrics does not start as it should.
 */
import { EventEmitter } from 'node:events';
import { describe, expect, it, vi } from 'vitest';

import { askOnSplash, startMessage } from '../../electron/start_message.js';

/** A stand-in for the start screen's window, whose page answers as told. */
function fakeSplash(answer: Promise<string>) {
  return Object.assign(new EventEmitter(), {
    setAlwaysOnTop: vi.fn(),
    setSkipTaskbar: vi.fn(),
    show: vi.fn(),
    webContents: { executeJavaScript: vi.fn(() => answer) },
  });
}

describe('startMessage', () => {
  /** Verifies every message can be left and uses no developer words */
  it.each(['starting', 'unreachable', 'exited'])('speaks to the user and offers Quit when %s', (reason) => {
    const message = startMessage(reason);
    expect(message?.buttons.map((button) => button.id)).toContain('quit');
    expect(JSON.stringify(message)).not.toMatch(/backend/i);
  });

  /** Verifies a crashed start does not offer a button that cannot help */
  it('offers Try Again only when it can help', () => {
    expect(startMessage('unreachable')?.buttons.map((button) => button.id)).toContain('retry');
    expect(startMessage('exited')?.buttons.map((button) => button.id)).not.toContain('retry');
  });

  /** Verifies the app opens without a message after a slow warm-up */
  it('says nothing when the app can open anyway', () => {
    expect(startMessage('timeout')).toBeNull();
  });
});

describe('askOnSplash', () => {
  const message = startMessage('unreachable')!;

  /** Verifies the pressed button is handed back and the window no longer floats above the logs */
  it('returns the pressed button', async () => {
    const splash = fakeSplash(Promise.resolve('logs'));
    expect(await askOnSplash(splash as never, message)).toBe('logs');
    expect(splash.setAlwaysOnTop).toHaveBeenCalledWith(false);
    expect(splash.listenerCount('closed')).toBe(0);
  });

  /** Verifies closing the window ends the app instead of leaving it waiting unseen */
  it('counts a closed window as Quit', async () => {
    const splash = fakeSplash(new Promise(() => {}));
    const choice = askOnSplash(splash as never, message);
    splash.emit('closed');
    expect(await choice).toBe('quit');
  });
});
