/**
 * @fileoverview Unit tests for how the desktop app logs the backend's output.
 *
 * The backend and its web server write even normal start-up messages to stderr, so the app must read the level
 * written in each line instead of logging all of stderr as errors. These tests cover the line reader in
 * `electron/backend_log_level.js` and how `BackendManager` uses it.
 */

import { EventEmitter } from 'events';
import { describe, it, expect, vi, beforeEach } from 'vitest';

const logMock = vi.hoisted(() => ({ debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() }));
vi.mock('electron-log', () => ({ default: logMock }));

import { BackendLineReader, levelOfLine } from '../../electron/backend_log_level.js';
import { BackendManager } from '../../electron/backend_manager.js';

/** A stand-in for a spawned child process with stdout and stderr streams. */
function fakeProcess() {
  const proc = new EventEmitter() as EventEmitter & { stdout: EventEmitter; stderr: EventEmitter };
  proc.stdout = new EventEmitter();
  proc.stderr = new EventEmitter();
  return proc;
}

/** Wires a BackendManager to a fake process and returns both, with the readiness callback. */
function managerWithFakeProcess() {
  const manager = new BackendManager({}, {} as any);
  const proc = fakeProcess();
  manager.backendProcess = proc as any;
  const onReady = vi.fn();
  (manager as any)._setupListeners(onReady);
  return { manager, proc, onReady };
}

/** The backend lines logged at one level, without the `[Backend]: ` prefix. */
function backendLines(level: 'debug' | 'info' | 'warn' | 'error') {
  return logMock[level].mock.calls
    .map((call) => String(call[0]))
    .filter((text) => text.startsWith('[Backend]: '))
    .map((text) => text.slice('[Backend]: '.length));
}

describe('levelOfLine', () => {
  /** Reads the level from the backend's own log format, with or without a request id suffix. */
  it('reads the backend format', () => {
    expect(levelOfLine('2026-12-15 18:29:19,243 - __main__ - DEBUG - x')).toBe('debug');
    expect(levelOfLine('2026-12-15 18:29:19,243 - __main__ - VERBOSE - x')).toBe('debug');
    expect(levelOfLine('2026-12-15 18:29:19,243 - __main__ - INFO - Starting backend [request_id=abc]')).toBe('info');
    expect(levelOfLine('2026-12-15 18:29:22,815 - wayfindinglib.x - WARNING - No location')).toBe('warn');
    expect(levelOfLine('2026-12-15 18:29:22,815 - a.b - ERROR - failed')).toBe('error');
    expect(levelOfLine('2026-12-15 18:29:22,815 - a.b - CRITICAL - failed')).toBe('error');
  });

  /** Reads the level from uvicorn's log format. */
  it('reads the uvicorn format', () => {
    expect(levelOfLine('INFO:     Started server process [9912]')).toBe('info');
    expect(levelOfLine('WARNING:  something')).toBe('warn');
    expect(levelOfLine('ERROR:    Traceback follows')).toBe('error');
    expect(levelOfLine('DEBUG:    detail')).toBe('debug');
  });

  /** Gives no level for a line with none, such as a traceback line. */
  it('gives null for an untagged line', () => {
    expect(levelOfLine('Traceback (most recent call last):')).toBeNull();
    expect(levelOfLine('  File "x.py", line 3, in <module>')).toBeNull();
  });
});

describe('BackendLineReader', () => {
  /** Logs an untagged stderr line as an error when no level came before it. */
  it('treats an untagged stderr line as an error', () => {
    const reader = new BackendLineReader('stderr');
    expect(reader.push('Traceback (most recent call last):\n')).toEqual([
      { line: 'Traceback (most recent call last):', level: 'error' },
    ]);
  });

  /** Logs an untagged stdout line as info. */
  it('treats an untagged stdout line as info', () => {
    const reader = new BackendLineReader('stdout');
    expect(reader.push('hello\n')).toEqual([{ line: 'hello', level: 'info' }]);
  });

  /** Skips empty lines and handles Windows line endings. */
  it('skips empty lines and strips carriage returns', () => {
    const reader = new BackendLineReader('stderr');
    expect(reader.push('INFO:     a\r\n\r\n\nINFO:     b\r\n')).toEqual([
      { line: 'INFO:     a', level: 'info' },
      { line: 'INFO:     b', level: 'info' },
    ]);
  });
});

describe('BackendManager backend output logging', () => {
  beforeEach(() => {
    for (const fn of Object.values(logMock)) fn.mockReset();
  });

  /** Sends each line format to the matching electron-log call. */
  it('logs each format at its own level', () => {
    const { proc } = managerWithFakeProcess();
    proc.stderr.emit(
      'data',
      Buffer.from(
        [
          '2026-12-15 18:29:19,243 - __main__ - INFO - Starting Astrometrics backend on 127.0.0.1:5000',
          'INFO:     Started server process [9912]',
          '2026-12-15 18:29:22,815 - wayfindinglib.data_access.site_profile_reader - WARNING - No latitude',
          '2026-12-15 18:29:22,900 - a.b - DEBUG - detail [request_id=1]',
          '2026-12-15 18:29:23,000 - a.b - ERROR - it broke',
          '',
        ].join('\n'),
      ),
    );
    expect(backendLines('info')).toEqual([
      '2026-12-15 18:29:19,243 - __main__ - INFO - Starting Astrometrics backend on 127.0.0.1:5000',
      'INFO:     Started server process [9912]',
    ]);
    expect(backendLines('warn')).toEqual([
      '2026-12-15 18:29:22,815 - wayfindinglib.data_access.site_profile_reader - WARNING - No latitude',
    ]);
    expect(backendLines('debug')).toEqual(['2026-12-15 18:29:22,900 - a.b - DEBUG - detail [request_id=1]']);
    expect(backendLines('error')).toEqual(['2026-12-15 18:29:23,000 - a.b - ERROR - it broke']);
  });

  /** Logs a traceback that follows an ERROR line as errors. */
  it('logs a traceback after an ERROR line as error', () => {
    const { proc } = managerWithFakeProcess();
    proc.stderr.emit('data', 'INFO:     fine\n2026-12-15 18:29:23,000 - a.b - ERROR - boom\nTraceback (most recent call last):\n  File "x.py"\n');
    expect(backendLines('error')).toEqual([
      '2026-12-15 18:29:23,000 - a.b - ERROR - boom',
      'Traceback (most recent call last):',
      '  File "x.py"',
    ]);
  });

  /** Logs a traceback that follows a WARNING line as warnings. */
  it('logs a traceback after a WARNING line as warn', () => {
    const { proc } = managerWithFakeProcess();
    proc.stderr.emit('data', '2026-12-15 18:29:23,000 - a.b - WARNING - odd\nTraceback (most recent call last):\n');
    expect(backendLines('warn')).toEqual(['2026-12-15 18:29:23,000 - a.b - WARNING - odd', 'Traceback (most recent call last):']);
    expect(backendLines('error')).toEqual([]);
  });

  /** Logs an uncaught exception's traceback after an INFO line as errors, as a crash is one. */
  it('logs a traceback after an INFO line as error', () => {
    const { proc } = managerWithFakeProcess();
    proc.stderr.emit('data', 'INFO:     Started server process [9912]\nTraceback (most recent call last):\n  File "x.py"\nValueError: bad\n');
    expect(backendLines('info')).toEqual(['INFO:     Started server process [9912]']);
    expect(backendLines('error')).toEqual(['Traceback (most recent call last):', '  File "x.py"', 'ValueError: bad']);
  });

  /** Logs a chunk that holds several lines once per line. */
  it('logs a multi-line chunk once per line', () => {
    const { proc } = managerWithFakeProcess();
    proc.stdout.emit('data', 'one\ntwo\nthree\n');
    expect(backendLines('info')).toEqual(['one', 'two', 'three']);
  });

  /** Joins a line that arrives split over two chunks. */
  it('joins a line split across chunks', () => {
    const { proc } = managerWithFakeProcess();
    proc.stderr.emit('data', 'INFO:     Started ser');
    expect(backendLines('info')).toEqual([]);
    proc.stderr.emit('data', 'ver process [9912]\n');
    expect(backendLines('info')).toEqual(['INFO:     Started server process [9912]']);
    expect(backendLines('error')).toEqual([]);
  });

  /** Logs an unfinished last line when the process closes. */
  it('flushes a partial line on close', () => {
    const { manager, proc } = managerWithFakeProcess();
    proc.stderr.emit('data', '2026-12-15 18:29:23,000 - a.b - WARNING - no newline');
    proc.stdout.emit('data', 'last words');
    expect(backendLines('warn')).toEqual([]);
    proc.emit('close', 1);
    expect(backendLines('warn')).toEqual(['2026-12-15 18:29:23,000 - a.b - WARNING - no newline']);
    expect(backendLines('info')).toEqual(['last words']);
    expect(manager.backendExited).toBe(true);
  });

  /** Signals readiness once when the readiness text is split across chunks. */
  it('fires readiness when its text is split across chunks', () => {
    const { proc, onReady } = managerWithFakeProcess();
    proc.stderr.emit('data', 'INFO:     Waiting for application startup.\nINFO:     Application start');
    expect(onReady).not.toHaveBeenCalled();
    proc.stderr.emit('data', 'up complete.\n');
    expect(onReady).toHaveBeenCalledTimes(1);
  });
});
