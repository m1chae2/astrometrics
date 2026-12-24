/**
 * @fileoverview Starts, watches and stops the Python backend that the desktop app talks to.
 *
 * It spawns the backend, logs its output, waits for it to finish warming up and ends it when the app quits.
 */

import { spawn } from 'child_process';
import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import os from 'os';
import log from 'electron-log';
import { getPlatform } from './platforms/index.js';
import { checkReady, readyUrl as backendReadyUrl, setSessionToken } from './backend_client.js';
import { isHarnessRun } from './harness_mode.js';
import { BackendLineReader } from './backend_log_level.js';

/**
 * Manages the backend process lifecycle.
 */
export class BackendManager {
  constructor(app, platform = getPlatform()) {
    this.app = app;
    this.platform = platform;
    this.backendProcess = null;

    /**
     * Session token for the backend's WebSocket endpoints.
     *
     * Minted here rather than by the backend because the renderer may run
     * under `file://`, whose opaque origin cannot read the CORS-protected
     * `/api/session-token` endpoint. Generating it in the main process lets
     * it be passed down to the backend by environment variable and out to
     * the renderer over IPC, with neither path crossing a browser origin.
     */
    this.sessionToken = crypto.randomBytes(32).toString('base64url');
    // The main process sends the same token with its own RPC requests.
    setSessionToken(this.sessionToken);

    /** Set once a backend this manager spawned has exited, so waiting on it can stop early. */
    this.backendExited = false;

    /**
     * Why the last `waitUntilWarm` call returned false: 'exited' (spawned backend died),
     * 'unreachable' (nothing answered for `unreachableTimeoutMs`), 'starting' (the start script's
     * backend is alive but has not answered for `startingTimeoutMs`) or 'timeout'
     * (answered but never reported ready). Null when it returned true.
     */
    this.warmUpFailureReason = null;
  }

  /**
   * Returns the environment for a spawned backend, carrying the session token
   * and enforcing OpenMP/BLAS thread quotas so heavy tasks like Siril stacking
   * and astrometry solvers do not consume 100% of host CPU cores.
   *
   * @return {NodeJS.ProcessEnv} Environment with ASTROMETRICS_SESSION_TOKEN and thread limits.
   */
  _backendEnv() {
    const totalCores = os.cpus()?.length || 4;
    // Cap thread usage to 75% of available cores, leaving at least 1-2 cores free for the OS and UI
    const maxWorkerThreads = String(Math.max(1, Math.min(totalCores - 1, Math.floor(totalCores * 0.75))));

    return {
      ...process.env,
      ASTROMETRICS_SESSION_TOKEN: this.sessionToken,
      OMP_NUM_THREADS: maxWorkerThreads,
      OPENBLAS_NUM_THREADS: maxWorkerThreads,
      MKL_NUM_THREADS: maxWorkerThreads,
      NUMEXPR_NUM_THREADS: maxWorkerThreads,
      VECLIB_MAXIMUM_THREADS: maxWorkerThreads
    };
  }

  start(onReady) {
    if (process.env.SKIP_BACKEND) {
      log.info('SKIP_BACKEND is set; not starting backend.');
      // A backend started elsewhere mints its own session token, so the one
      // generated here was never handed to anything. Discard it rather than
      // let the renderer present a token no backend will accept; with none
      // offered over IPC the renderer falls back to /api/session-token, which
      // reports whatever the running backend actually holds.
      this.sessionToken = '';
      setSessionToken('');
      if (onReady) onReady();
      return;
    }

    log.info('Starting astrometrics-backend...');
    const isDev = !this.app.isPackaged;
    const workingDir = this.app.getAppPath();
    const env = this._backendEnv();

    const resolved = this.platform.resolveBackendExecutable(workingDir, !isDev);
    if (!resolved) {
      // No bundled backend and no virtual environment: the install is
      // incomplete. Marking the backend as exited makes waitUntilWarm stop at
      // once, and the "backend not running" dialog then says how to start it.
      log.error(`No backend found in ${workingDir}: no bundled backend and no virtual environment.`);
      this.backendExited = true;
      if (onReady) onReady();
      return;
    }
    log.info(`Spawning backend: command=${resolved.command}, args=${JSON.stringify(resolved.args)}, maxThreads=${env.OMP_NUM_THREADS}`);

    const spawnCwd = resolved.isBinary ? path.dirname(resolved.command) : workingDir;
    this.backendProcess = spawn(resolved.command, resolved.args, {
      cwd: spawnCwd,
      stdio: 'pipe',
      env
    });

    if (this.backendProcess) {
      // Lower CPU scheduling priority of the backend process tree so telescope tracking
      // and UI event loops are prioritized by the OS scheduler ahead of heavy background compute
      if (this.backendProcess.pid) {
        try {
          os.setPriority(this.backendProcess.pid, os.constants.priority.PRIORITY_BELOW_NORMAL);
        } catch (err) {
          log.debug('Could not adjust backend process priority:', err);
        }
      }
      this._setupListeners(onReady);
    }
  }

  /**
   * Waits until the backend reports that its startup warm-up has finished.
   *
   * The backend starts accepting requests as soon as it is listening, but it
   * then loads the whole star catalog into memory, and until that is done the
   * first Planetarium load sits empty for tens of seconds. Polling here lets
   * the splash screen cover that time instead. Works whether this manager
   * spawned the backend or `SKIP_BACKEND` pointed it at one started elsewhere.
   *
   * Never blocks the app indefinitely: it gives up after `timeoutMs`, when a
   * spawned backend has exited (or the backend the start script launched has died), when nothing has answered at all for
   * `unreachableTimeoutMs` (no backend is running), or if the backend has no
   * `/api/ready` route (an older build). The reason for giving up is left in
   * `warmUpFailureReason` so the caller can tell a missing backend from a slow one.
   *
   * A backend from the start script may first build the simulated telescope, and it answers
   * nothing while it does. As long as its process is alive this is a start, not a missing backend,
   * so neither limit counts until the first answer; only `startingTimeoutMs` does.
   *
   * @param {{timeoutMs?: number, pollIntervalMs?: number, unreachableTimeoutMs?: number, startingTimeoutMs?: number}} [options] - Polling limits.
   * @return {Promise<boolean>} True if the backend reported ready, false if it gave up waiting.
   */
  async waitUntilWarm({ timeoutMs = 180000, pollIntervalMs = 500, unreachableTimeoutMs = 120000, startingTimeoutMs = 900000 } = {}) {
    const readyUrl = backendReadyUrl();
    const startedAt = Date.now();
    let deadline = startedAt + timeoutMs;
    let lastAnsweredAt = startedAt;
    let hasAnswered = false;
    this.warmUpFailureReason = null;

    while (Date.now() < deadline) {
      if (this.backendExited || this._externalBackendHasDied()) {
        log.warn('Backend exited before finishing warm-up; not waiting any longer.');
        this.warmUpFailureReason = 'exited';
        return false;
      }
      try {
        const response = await checkReady({ timeoutMs: 2000 });
        lastAnsweredAt = Date.now();
        hasAnswered = true;
        if (response.ok) {
          log.info('Backend finished warm-up.');
          return true;
        }
        if (response.status === 404) {
          log.warn('Backend has no /api/ready route; not waiting for warm-up.');
          return true;
        }
      } catch {
        // Not listening yet, or too busy loading the catalog to answer in time; keep polling,
        // but give up if nothing has answered for so long that no backend is running.
        if (!hasAnswered && this._externalBackendState() === 'alive') {
          if (Date.now() - startedAt >= startingTimeoutMs) {
            log.warn(`The backend has been starting for ${startingTimeoutMs}ms.`);
            this.warmUpFailureReason = 'starting';
            return false;
          }
          lastAnsweredAt = Date.now();
          deadline = lastAnsweredAt + timeoutMs;
        } else if (Date.now() - lastAnsweredAt >= unreachableTimeoutMs) {
          log.error(`No backend answered at ${readyUrl} for ${unreachableTimeoutMs}ms.`);
          this.warmUpFailureReason = 'unreachable';
          return false;
        }
      }
      await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
    }

    log.warn(`Backend did not report ready within ${timeoutMs}ms; opening the window anyway.`);
    this.warmUpFailureReason = 'timeout';
    return false;
  }

  /**
   * Tells whether the backend started by `run_astrometrics.sh` is alive or has since died.
   *
   * Under `SKIP_BACKEND` this manager spawned nothing, and Electron starts
   * before the backend is listening, so a dead backend would otherwise look
   * the same as a slow one until `unreachableTimeoutMs` ran out. The start
   * script writes the backend's process id to `.run_pids/backend.pid` before it
   * starts Electron, so a process id that no longer exists means the backend
   * crashed during start-up. Without that file there is nothing to check.
   *
   * A TPM harness run never reads the file. The harness starts its own backend,
   * so the file belongs to the user's real app, and an old file there would
   * make the harness think its backend had died.
   *
   * @private
   * @return {'alive' | 'dead' | 'unknown'} 'unknown' when there is no file to check.
   */
  _externalBackendState() {
    if (!process.env.SKIP_BACKEND || !this.app?.getAppPath) return 'unknown';
    // The harness owns its backend; a run must not depend on the real app's files.
    if (isHarnessRun(process.env)) return 'unknown';
    try {
      const pidFile = path.join(this.app.getAppPath(), '.run_pids', 'backend.pid');
      const pid = parseInt(fs.readFileSync(pidFile, 'utf8').trim(), 10);
      if (!pid || Number.isNaN(pid)) return 'unknown';
      try {
        process.kill(pid, 0);
        return 'alive';
      } catch (err) {
        return err.code === 'ESRCH' ? 'dead' : 'alive';
      }
    } catch {
      return 'unknown';
    }
  }

  /**
   * Tells whether the start script's backend has died (see `_externalBackendState`).
   *
   * @private
   * @return {boolean} True only when the file names a process that is gone.
   */
  _externalBackendHasDied() {
    return this._externalBackendState() === 'dead';
  }

  /**
   * Terminates the backend process.
   *
   * If the backend was spawned by this manager, terminates its process tree.
   * Also sweeps up any `.run_pids/` entries orphaned by a previous run of
   * this same workflow -- but only when `SKIP_BACKEND` is unset. With
   * `SKIP_BACKEND` set (dev mode, pointed at a backend `run_astrometrics.sh`
   * started separately), this manager spawned nothing, so it leaves
   * `.run_pids/` alone (see `_cleanupOrphanedRunPids`'s own doc for why).
   */
  stop() {
    if (this.backendProcess && !this.backendProcess.killed) {
      log.info('Terminating backend process tree...');
      this.platform.terminateProcessTree(this.backendProcess);
    }

    if (!process.env.SKIP_BACKEND) {
      this._cleanupOrphanedRunPids();
    }
  }

  /**
   * Reads PID files created by developer run scripts and terminates any running
   * backend or Vite dev processes before removing the PID files.
   *
   * Only meaningful for a packaged/non-dev launch that spawned its own
   * backend directly (this manager's `start()` did the spawning, not
   * `SKIP_BACKEND`): it's a safety net for a stray process left behind by a
   * *previous* run of this same single-instance workflow. It must never run
   * under `SKIP_BACKEND` (dev mode via `run_astrometrics.sh`), because then
   * `.run_pids/backend.pid` and `.run_pids/vite.pid` name a backend and Vite
   * server that `run_astrometrics.sh` -- not this Electron instance --
   * launched and owns, and that script's own `stop_backend_if_launched_here`
   * already handles tearing them down safely. Multiple concurrent dev
   * sessions on the same checkout share that one pidfile; killing on sight
   * here would mean closing any one session's window silently kills every
   * other session's backend and Vite server too.
   *
   * @private
   */
  _cleanupOrphanedRunPids() {
    try {
      const appRoot = this.app?.getAppPath ? this.app.getAppPath() : process.cwd();
      const pidDir = path.join(appRoot, '.run_pids');
      if (!fs.existsSync(pidDir)) return;

      const pidFiles = ['backend.pid', 'vite.pid'];
      for (const file of pidFiles) {
        const filePath = path.join(pidDir, file);
        if (!fs.existsSync(filePath)) continue;

        try {
          const raw = fs.readFileSync(filePath, 'utf8').trim();
          const targetPid = parseInt(raw, 10);
          if (targetPid && !isNaN(targetPid)) {
            log.info(`Cleaning up background process from ${file} (pid: ${targetPid})...`);
            // Attempt to kill process group first, fallback to individual PID
            try {
              process.kill(-targetPid, 'SIGTERM');
            } catch {
              try {
                process.kill(targetPid, 'SIGTERM');
              } catch {
                // Already dead
              }
            }
          }
          fs.unlinkSync(filePath);
        } catch (err) {
          log.debug(`Failed to cleanly process ${filePath}:`, err);
        }
      }
    } catch (err) {
      log.debug('Failed to inspect .run_pids directory:', err);
    }
  }

  _getAppPath(...parts) {
    return path.join(this.app.getAppPath(), ...parts);
  }

  /**
   * Logs the spawned backend's output and watches it for the line that says the backend is ready.
   *
   * Output is logged one whole line at a time, at the level the backend wrote into the line (see
   * `backend_log_level.js`), so a normal start-up message on stderr is not logged as an error.
   *
   * @private
   * @param {(() => void) | undefined} onReady - Called each time a line says the backend is ready.
   * @return {void}
   */
  _setupListeners(onReady) {
    const readers = { stdout: new BackendLineReader('stdout'), stderr: new BackendLineReader('stderr') };

    const handleLines = (lines) => {
      for (const { line, level } of lines) {
        log[level](`[Backend]: ${line}`);
        if (line.includes('Application startup complete') || line.includes('Astrometrics Backend Running')) {
          log.info('Backend signaled readiness!');
          if (onReady) onReady();
        }
      }
    };

    this.backendProcess.stdout.on('data', (data) => handleLines(readers.stdout.push(data)));
    this.backendProcess.stderr.on('data', (data) => handleLines(readers.stderr.push(data)));

    this.backendProcess.on('error', (err) => log.error('Backend process error:', err));
    this.backendProcess.on('close', (code) => {
      handleLines(readers.stdout.flush());
      handleLines(readers.stderr.flush());
      this.backendExited = true;
      log.info(`Backend exited with code ${code}`);
    });
  }
}
