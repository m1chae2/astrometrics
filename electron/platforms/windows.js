/**
 * @fileoverview Windows 11 platform adapter for Astrometrics.
 * Handles AppUserModelId grouping, Windows Jump Lists, taskbar tray anchoring,
 * blur-based dismissals, and Windows backend resolution.
 */

import path from 'path';
import process from 'process';
import { execSync } from 'child_process';
import { BasePlatform } from './base.js';

/**
 * The app's fixed notification activator ID (a COM class ID). It must match `$ToastActivatorId`
 * in `build/windows/install_desktop_icon.ps1`, which writes it onto the Start menu shortcut.
 */
export const TOAST_ACTIVATOR_CLSID = '{2CEFF8B0-F01F-4064-B293-17520A983AE2}';

/** The workspaces the taskbar's Jump List opens, as `--mode` names and their descriptions. */
const JUMP_LIST_MODES = [
  ['Planetarium', 'Open Planetarium', 'Navigate the celestial sphere'],
  ['Observatory Manager', 'Observatory Manager', 'Mount, guider, and equipment controls'],
  ['Image Processing', 'Image Processing', 'FITS stacking, astrometry, and spectroscopy']
];

/**
 * Gives the app's own folder, `%LOCALAPPDATA%\Astrometrics`, as the Python side does.
 *
 * Local, not Roaming (`%APPDATA%`): its files belong to this computer, and caches and logs
 * should not be copied to other computers with the user's profile.
 *
 * @param {Electron.App} app
 * @returns {string}
 */
export function windowsAppFolder(app) {
  const localAppData = process.env.LOCALAPPDATA || path.join(app.getPath('home'), 'AppData', 'Local');
  return path.join(localAppData, 'Astrometrics');
}

/**
 * Gives the state folder, which holds the logs: `$XDG_STATE_HOME/astrometrics` when that is
 * set (as on Linux), otherwise the app's own folder, `%LOCALAPPDATA%\Astrometrics`, as the
 * Python side does (on Windows the state folder and the data folder are the same folder).
 *
 * @param {Electron.App} app
 * @returns {string}
 */
export function windowsStateFolder(app) {
  if (process.env.XDG_STATE_HOME) return path.join(process.env.XDG_STATE_HOME, 'astrometrics');
  return windowsAppFolder(app);
}

/**
 * Gives the command that starts the app the way its Start menu shortcut does, and how that
 * command takes a workspace and an `astrometrics://` link.
 *
 * An installed (packaged) app is started by its own program, `astrometrics.exe`, which takes
 * `--mode="<name>"` and the link as a bare argument. A copy of the source code is started by
 * Windows PowerShell running `build\windows\run_astrometrics.ps1` with no window, which takes
 * `-Mode "<name>"` and `-Url <link>`: `electron.exe` alone would start without the Vite server.
 *
 * @param {Electron.App} app
 * @returns {{ program: string, args: string[], modeArgs: (mode: string) => string, urlArgs: string[] }}
 */
export function launcherCommand(app) {
  if (app.isPackaged) {
    return {
      program: process.execPath,
      args: [],
      modeArgs: (mode) => `--mode="${mode}"`,
      urlArgs: []
    };
  }
  const launcher = path.join(app.getAppPath(), 'build', 'windows', 'run_astrometrics.ps1');
  const program = path.join(
    process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'
  );
  return {
    program,
    args: ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', launcher],
    modeArgs: (mode) => `-Mode "${mode}"`,
    urlArgs: ['-Url']
  };
}

/**
 * Windows-specific platform implementation.
 */
export class WindowsPlatform extends BasePlatform {
  /**
   * Asks Windows for the high-performance graphics card (an NVIDIA or AMD card next to an
   * Intel one), so the Planetarium and the image viewer draw on it. Windows otherwise often
   * picks the power-saving card. On a computer with one card this changes nothing. Unlike
   * Linux's `auto` choice, it does not switch to the power-saving card on battery.
   *
   * @param {Electron.App} app
   */
  initCommandLine(app) {
    app.commandLine.appendSwitch('force_high_performance_gpu');
  }

  /**
   * Sets AppUserModelId for taskbar grouping and notification routing, and keeps Electron's
   * own files (its browser caches, window position) in `%LOCALAPPDATA%\Astrometrics\Electron` (its own folder, apart from the Python files).
   * Electron's default is the Roaming profile, which Windows copies between computers.
   *
   * @param {Electron.App} app
   */
  configureIdentity(app) {
    app.name = 'astrometrics';
    app.setAppUserModelId('astrometrics');
    // The notification activator ID that the Start menu shortcut also carries
    // (install_desktop_icon.ps1). Electron otherwise makes up a new one each run, finds no
    // shortcut carrying it, and makes its own Start menu shortcut named "Electron".
    if (typeof app.setToastActivatorCLSID === 'function') {
      app.setToastActivatorCLSID(TOAST_ACTIVATOR_CLSID);
    }
    app.setPath('userData', path.join(windowsAppFolder(app), 'Electron'));
  }

  /**
   * Says how to start the backend and where its log is, for the "backend not running" dialog.
   *
   * @param {boolean} [isPackaged=false] Whether this is the installed app, which starts the
   *   backend itself, or a copy of the source code, started by `run_astrometrics.ps1`.
   * @returns {string}
   */
  backendStartAdvice(isPackaged = false) {
    if (isPackaged) {
      return 'Start Astrometrics again from the Start menu. ' +
        'If it stops again, check logs\\main.log in %LOCALAPPDATA%\\Astrometrics, then retry.';
    }
    return 'Start Astrometrics again from its shortcut (build\\windows\\run_astrometrics.ps1). ' +
      'If it stops again, check logs\\run\\backend.err.log in %LOCALAPPDATA%\\Astrometrics, then retry.';
  }

  /**
   * Says that a click on the tray icon must open the menu by code: Windows does not show the
   * menu by itself.
   *
   * @returns {boolean}
   */
  needsTrayClickToOpenMenu() {
    return true;
  }

  /**
   * Writes Electron's log next to the backend's, in the state folder's `logs`, as on Linux.
   *
   * @param {Electron.App} app
   * @param {Object} log
   * @returns {string}
   */
  configureLogging(app, log) {
    super.configureLogging(app, log);
    const logPath = path.join(windowsStateFolder(app), 'logs', 'main.log');
    log.transports.file.resolvePathFn = () => logPath;
    return logPath;
  }

  /**
   * Registers the app as the handler of `astrometrics://` links. The installed app registers
   * its own program. A copy of the source code registers the launcher,
   * `build\windows\run_astrometrics.ps1`, as the desktop shortcut and the Jump List use it:
   * `electron.exe` alone would start without the Vite server. Windows adds the link after the
   * arguments, so it arrives as the launcher's `-Url`. When the app is already open, the new
   * Electron hands the link to the open window.
   *
   * @param {Electron.App} app
   */
  registerProtocolClient(app) {
    const { program, args, urlArgs } = launcherCommand(app);
    app.setAsDefaultProtocolClient('astrometrics', program, [...args, ...urlArgs]);
  }

  /**
   * Configures the Windows Jump List tasks on the taskbar icon.
   *
   * Each task starts the app the way its shortcut does (see `launcherCommand`), with a
   * workspace. When the app is already open, the new instance hands the mode to the open
   * window (the `second-instance` event); from a copy of the source code, the launcher also
   * reuses the running backend and Vite server.
   *
   * @param {Electron.App} app
   */
  setupUserTasks(app) {
    const { program, args, modeArgs } = launcherCommand(app);
    // Paths are quoted, since a folder name may hold a space.
    const quoted = args.map((arg) => (/[\s\\/]/.test(arg) ? `"${arg}"` : arg)).join(' ');
    const icon = path.join(app.getAppPath(), 'assets', 'orbit.ico');
    try {
      app.setUserTasks(JUMP_LIST_MODES.map(([mode, title, description]) => ({
        program,
        arguments: [quoted, modeArgs(mode)].filter(Boolean).join(' '),
        title,
        description,
        iconPath: icon,
        iconIndex: 0
      })));
    } catch {
      // User tasks may fail if taskbar is unavailable during headless tests
    }
  }

  /**
   * Formats notification options for Windows Toast Notifications.
   *
   * @param {Object} options
   * @param {Electron.App} app
   * @returns {Object}
   */
  adaptNotificationOptions(options, app) {
    const defaultIcon = path.join(app.getAppPath(), 'assets', 'orbit-smooth-128.png');
    const adapted = {
      title: options.title || 'Astrometrics',
      body: options.body || '',
      icon: options.icon || defaultIcon,
      urgency: options.urgency || 'normal',
      tag: options.tag || undefined,
      silent: Boolean(options.silent),
      timeoutType: options.timeoutType || (options.urgency === 'critical' ? 'never' : 'default')
    };

    if (Array.isArray(options.actions) && options.actions.length > 0) {
      adapted.actions = options.actions.map(act =>
        typeof act === 'string' ? { type: 'button', text: act } : act
      );
    }
    return adapted;
  }

  /**
   * Finds the Windows backend: the bundled one in a packaged app, or the
   * virtual environment in a copy of the source code. build/windows/setup_windows.ps1
   * makes `.venv-win`, so a checkout shared with Linux (whose `.venv` is there
   * too) keeps both. A plain `.venv` is still used when it is the only one.
   *
   * @param {string} appPath
   * @param {boolean} isPackaged
   * @returns {{ command: string, args: string[], isBinary: boolean } | null}
   */
  resolveBackendExecutable(appPath, isPackaged) {
    return this.findBackendExecutable(appPath, isPackaged, {
      binaryName: 'backend.exe',
      venvPythons: [
        ['.venv-win', 'Scripts', 'python.exe'],
        ['.venv', 'Scripts', 'python.exe']
      ]
    });
  }

  /**
   * Terminates the backend process and all descendant worker processes
   * on Windows using taskkill /T /F.
   *
   * @param {import('child_process').ChildProcess} childProcess
   */
  terminateProcessTree(childProcess) {
    if (!childProcess || childProcess.killed || !childProcess.pid) return;
    try {
      execSync(`taskkill /pid ${childProcess.pid} /T /F`, { stdio: 'ignore' });
    } catch {
      try {
        childProcess.kill('SIGTERM');
      } catch {
        // Process already terminated
      }
    }
  }

  /**
   * Enables Windows 11 Window Controls Overlay (WCO) and native Snap Layouts.
   *
   * @returns {Electron.BrowserWindowConstructorOptions}
   */
  getWindowOptions() {
    return {
      titleBarStyle: 'hidden',
      titleBarOverlay: {
        // Same colour as the status header (--grey-dark in ui/common/styles/theme.css),
        // so the caption buttons do not show as a darker block at the right end.
        color: '#242426',
        symbolColor: '#e0e0e0',
        height: 48
      }
    };
  }
}
