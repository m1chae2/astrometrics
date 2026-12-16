/**
 * @fileoverview Splits the backend's printed output into lines and picks a log level for each line.
 *
 * The backend writes its log lines to stderr, and so does the web server it runs on (uvicorn), even for plain
 * start-up messages. If the desktop app logged everything on stderr as an error, `main.log` would be full of
 * `[error]` lines that are not errors. This module reads the level the backend wrote into each line instead.
 * It knows two line formats:
 *  - the backend's own: `2026-12-15 18:29:19,243 - __main__ - INFO - Starting ...`
 *  - uvicorn's: `INFO:     Started server process [9912]`
 * DEBUG and VERBOSE become `debug`, INFO becomes `info`, WARNING becomes `warn`, and ERROR and CRITICAL become
 * `error`. A line with no level (for example one line of a Python traceback) keeps the level of the last line that
 * had one on the same stream. On stderr that is `error` when no line has had a level yet; on stdout it is
 * always `info`. A traceback that does not follow a warning starts an error, since it is an uncaught
 * exception such as a crash.
 *
 * Output arrives in chunks that do not line up with lines, so each stream keeps the unfinished last line until
 * the next chunk (or the end of the process) completes it. Nothing here writes to the log; the caller does.
 */

import { StringDecoder } from 'string_decoder';

/** Level names the backend and uvicorn write, mapped to the matching electron-log call. */
const LEVEL_NAMES = {
  DEBUG: 'debug',
  VERBOSE: 'debug',
  TRACE: 'debug',
  INFO: 'info',
  WARNING: 'warn',
  ERROR: 'error',
  CRITICAL: 'error',
};

/** The backend's own format: date, time, logger name, then the level. */
const APP_LINE = /^\d{4}-\d\d-\d\d [\d:,.]+ - \S+ - ([A-Z]+) - /;

/** Uvicorn's format: the level, a colon, then spaces. */
const UVICORN_LINE = /^([A-Z]+):\s+/;

/**
 * Reads the level written at the start of one line of backend output.
 *
 * @param {string} line - One line, without its line ending.
 * @return {'debug' | 'info' | 'warn' | 'error' | null} The electron-log level, or null when the line has no known level.
 */
export function levelOfLine(line) {
  const match = APP_LINE.exec(line) ?? UVICORN_LINE.exec(line);
  if (!match) return null;
  return LEVEL_NAMES[match[1]] ?? null;
}

/**
 * Turns one output stream of the backend (stdout or stderr) into whole lines with a level each.
 */
export class BackendLineReader {
  /**
   * Makes a reader for one stream.
   *
   * @param {'stdout' | 'stderr'} streamName - Which stream this reader handles. It decides the level of lines with none.
   */
  constructor(streamName) {
    this.streamName = streamName;
    this.decoder = new StringDecoder('utf8');
    this.partialLine = '';
    this.lastLevel = null;
  }

  /**
   * Adds a chunk of output and gives back every line it completed.
   *
   * @param {Buffer | string} chunk - The data the stream just sent.
   * @return {{line: string, level: 'debug' | 'info' | 'warn' | 'error'}[]} The finished, non-empty lines, in order.
   */
  push(chunk) {
    const text = typeof chunk === 'string' ? chunk : this.decoder.write(chunk);
    const pieces = (this.partialLine + text).split(/\r?\n/);
    this.partialLine = pieces.pop();
    return this._withLevels(pieces);
  }

  /**
   * Gives back the unfinished last line, if any. Call it once the process has closed.
   *
   * @return {{line: string, level: 'debug' | 'info' | 'warn' | 'error'}[]} The last line, or an empty list.
   */
  flush() {
    const rest = this.partialLine + this.decoder.end();
    this.partialLine = '';
    return this._withLevels(rest.split(/\r?\n/));
  }

  /**
   * Picks a level for each line and drops empty lines.
   *
   * @private
   * @param {string[]} lines - Whole lines, without line endings.
   * @return {{line: string, level: 'debug' | 'info' | 'warn' | 'error'}[]} The non-empty lines with their levels.
   */
  _withLevels(lines) {
    const result = [];
    for (const rawLine of lines) {
      const line = rawLine.replace(/\r$/, '');
      if (line.trim() === '') continue;
      result.push({ line, level: this._levelFor(line) });
    }
    return result;
  }

  /**
   * Picks the level of one line, using the last known level for a line that has none.
   *
   * @private
   * @param {string} line - One non-empty line.
   * @return {'debug' | 'info' | 'warn' | 'error'} The electron-log level for the line.
   */
  _levelFor(line) {
    const level = levelOfLine(line);
    if (level) {
      this.lastLevel = level;
      return level;
    }
    if (this.streamName === 'stdout') return 'info';
    // A traceback that follows a warning or an error belongs to it (`exc_info=True`). Any other
    // traceback is an uncaught exception, such as a crash, so it and the lines after it are errors.
    if (line.startsWith('Traceback (most recent call last):') && this.lastLevel !== 'warn') {
      this.lastLevel = 'error';
    }
    return this.lastLevel ?? 'error';
  }
}
