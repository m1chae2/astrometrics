/**
 * @fileoverview Unit tests for BackendManager.waitUntilWarm.
 *
 * The desktop shell holds its splash screen until the backend reports that its
 * star catalog is loaded, so a slow or broken backend must never be able to
 * keep the app from opening: every path here either returns true (ready) or
 * false (gave up), and none of them hangs.
 */

import fs from 'fs';
import os from 'os';
import path from 'path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('electron-log', () => ({ default: { info: vi.fn(), warn: vi.fn(), error: vi.fn() } }));

import { BackendManager } from '../../electron/backend_manager.js';

const FAST_POLL = { pollIntervalMs: 1 };

const readyResponse = (status: number) => ({ ok: status >= 200 && status < 300, status });

describe('BackendManager.waitUntilWarm', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('keeps polling while the backend answers 503, then returns true once it is ready', async () => {
    fetchMock
      .mockResolvedValueOnce(readyResponse(503))
      .mockResolvedValueOnce(readyResponse(503))
      .mockResolvedValueOnce(readyResponse(200));

    const manager = new BackendManager({});
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('keeps polling through connection errors while the backend is still starting', async () => {
    fetchMock
      .mockRejectedValueOnce(new Error('ECONNREFUSED'))
      .mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValueOnce(readyResponse(200));

    const manager = new BackendManager({});
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('does not wait on a backend that has no /api/ready route', async () => {
    fetchMock.mockResolvedValue(readyResponse(404));

    const manager = new BackendManager({});
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('gives up after the timeout so the app still opens', async () => {
    fetchMock.mockResolvedValue(readyResponse(503));

    const manager = new BackendManager({});
    expect(await manager.waitUntilWarm({ timeoutMs: 30, ...FAST_POLL })).toBe(false);
  });

  it('stops immediately when the spawned backend has already exited', async () => {
    fetchMock.mockResolvedValue(readyResponse(503));

    const manager = new BackendManager({});
    manager.backendExited = true;
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('polls the configured backend port', async () => {
    vi.stubEnv('ASTROMETRICS_PORT', '5123');
    fetchMock.mockResolvedValue(readyResponse(200));

    const manager = new BackendManager({});
    await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL });
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:5123/api/ready');
  });

  it('gives up early and reports "unreachable" when nothing ever answers', async () => {
    fetchMock.mockRejectedValue(new Error('ECONNREFUSED'));

    const manager = new BackendManager({});
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, unreachableTimeoutMs: 20, ...FAST_POLL })).toBe(false);
    expect(manager.warmUpFailureReason).toBe('unreachable');
  });

  it('reports "timeout" when the backend answers but never becomes ready', async () => {
    fetchMock.mockResolvedValue(readyResponse(503));

    const manager = new BackendManager({});
    await manager.waitUntilWarm({ timeoutMs: 30, ...FAST_POLL });
    expect(manager.warmUpFailureReason).toBe('timeout');
  });

  it('reports "exited" and clears the reason again on a later successful wait', async () => {
    const manager = new BackendManager({});
    manager.backendExited = true;
    await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL });
    expect(manager.warmUpFailureReason).toBe('exited');

    manager.backendExited = false;
    fetchMock.mockResolvedValue(readyResponse(200));
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(true);
    expect(manager.warmUpFailureReason).toBeNull();
  });

  it('stop() terminates spawned backend process and cleans up any run pids', () => {
    const mockTerminate = vi.fn();
    const mockPlatform = { terminateProcessTree: mockTerminate };
    const manager = new BackendManager({}, mockPlatform as any);
    manager.backendProcess = { killed: false, pid: 1234 } as any;

    // Replaced, not just watched: the real method reads .run_pids/ in the
    // current directory and kills whatever it names, which here is the
    // developer's own running backend and Vite server.
    const cleanupSpy = vi.spyOn(manager as any, '_cleanupOrphanedRunPids').mockImplementation(() => {});
    manager.stop();

    expect(mockTerminate).toHaveBeenCalledWith(manager.backendProcess);
    expect(cleanupSpy).toHaveBeenCalled();
  });

  it('the run-pid cleanup only touches the app folder it is given, never the real repo', () => {
    const appFolder = fs.mkdtempSync(path.join(os.tmpdir(), 'backend-manager-test-'));
    fs.mkdirSync(path.join(appFolder, '.run_pids'));
    const pidFile = path.join(appFolder, '.run_pids', 'backend.pid');
    fs.writeFileSync(pidFile, '999999');
    const killSpy = vi.spyOn(process, 'kill').mockImplementation(() => true);
    const manager = new BackendManager({ getAppPath: () => appFolder } as any);

    (manager as any)._cleanupOrphanedRunPids();

    expect(killSpy).toHaveBeenCalledWith(-999999, 'SIGTERM');
    expect(fs.existsSync(pidFile)).toBe(false);
    killSpy.mockRestore();
    fs.rmSync(appFolder, { recursive: true, force: true });
  });

  it('reports "exited" when the pid file of a script-launched backend names a dead process', async () => {
    fetchMock.mockRejectedValue(new Error('ECONNREFUSED'));
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'warmup-pid-'));
    fs.mkdirSync(path.join(root, '.run_pids'));
    // A pid far above the kernel's maximum cannot belong to a live process.
    fs.writeFileSync(path.join(root, '.run_pids', 'backend.pid'), '99999999');
    vi.stubEnv('SKIP_BACKEND', '1');

    const manager = new BackendManager({ getAppPath: () => root });
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(false);
    expect(manager.warmUpFailureReason).toBe('exited');
    fs.rmSync(root, { recursive: true, force: true });
  });

  it('keeps polling while the script-launched backend process is alive but not yet listening', async () => {
    fetchMock.mockRejectedValueOnce(new Error('ECONNREFUSED')).mockResolvedValueOnce(readyResponse(200));
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'warmup-pid-'));
    fs.mkdirSync(path.join(root, '.run_pids'));
    fs.writeFileSync(path.join(root, '.run_pids', 'backend.pid'), String(process.pid));
    vi.stubEnv('SKIP_BACKEND', '1');

    const manager = new BackendManager({ getAppPath: () => root });
    expect(await manager.waitUntilWarm({ timeoutMs: 5000, ...FAST_POLL })).toBe(true);
    fs.rmSync(root, { recursive: true, force: true });
  });

  it('waits past both limits while the script-launched backend is alive and has not answered yet', async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'warmup-pid-'));
    fs.mkdirSync(path.join(root, '.run_pids'));
    fs.writeFileSync(path.join(root, '.run_pids', 'backend.pid'), String(process.pid));
    vi.stubEnv('SKIP_BACKEND', '1');
    const startedAt = Date.now();
    fetchMock.mockImplementation(async () => {
      if (Date.now() - startedAt < 80) throw new Error('ECONNREFUSED');
      return readyResponse(200);
    });

    const manager = new BackendManager({ getAppPath: () => root });
    expect(await manager.waitUntilWarm({ timeoutMs: 20, unreachableTimeoutMs: 20, ...FAST_POLL })).toBe(true);
    fs.rmSync(root, { recursive: true, force: true });
  });

  it('reports "starting", not "unreachable", when a live backend never answers', async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'warmup-pid-'));
    fs.mkdirSync(path.join(root, '.run_pids'));
    fs.writeFileSync(path.join(root, '.run_pids', 'backend.pid'), String(process.pid));
    vi.stubEnv('SKIP_BACKEND', '1');
    fetchMock.mockRejectedValue(new Error('ECONNREFUSED'));

    const manager = new BackendManager({ getAppPath: () => root });
    const options = { timeoutMs: 20, unreachableTimeoutMs: 20, startingTimeoutMs: 60, ...FAST_POLL };
    expect(await manager.waitUntilWarm(options)).toBe(false);
    expect(manager.warmUpFailureReason).toBe('starting');
    fs.rmSync(root, { recursive: true, force: true });
  });

  it('ignores a pid file naming a dead process in a TPM harness run, which owns its own backend', () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'warmup-pid-'));
    fs.mkdirSync(path.join(root, '.run_pids'));
    // A pid far above the kernel's maximum cannot belong to a live process.
    fs.writeFileSync(path.join(root, '.run_pids', 'backend.pid'), '99999999');
    vi.stubEnv('SKIP_BACKEND', '1');
    const manager = new BackendManager({ getAppPath: () => root });

    vi.stubEnv('ASTROMETRICS_TPM_HARNESS', '');
    expect((manager as any)._externalBackendHasDied()).toBe(true);

    vi.stubEnv('ASTROMETRICS_TPM_HARNESS', '1');
    expect((manager as any)._externalBackendHasDied()).toBe(false);
    fs.rmSync(root, { recursive: true, force: true });
  });
});

describe('BackendManager.start with no backend', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  /** Verifies a missing backend opens the "not running" path at once instead of hanging the splash screen */
  it('marks the backend as exited and calls onReady when no backend is found', () => {
    vi.stubEnv('SKIP_BACKEND', '');
    const platform = { resolveBackendExecutable: () => null };
    const manager = new BackendManager({ isPackaged: true, getAppPath: () => '/opt/app' }, platform as any);
    const onReady = vi.fn();
    manager.start(onReady);
    expect(manager.backendExited).toBe(true);
    expect(onReady).toHaveBeenCalledTimes(1);
    expect((manager as any).backendProcess).toBeFalsy();
  });
});
