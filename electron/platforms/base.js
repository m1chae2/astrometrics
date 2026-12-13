/**
 * @fileoverview Base platform contract for Electron OS integration.
 * Defines the lifecycle, notification, tray, logging, and process resolution hooks
 * that concrete platform adapters (Windows, Linux, macOS) implement.
 */

import fs from 'fs';
import path from 'path';
import process from 'process';

/**
 * Base platform adapter providing default cross-platform behavior.
 */
export class BasePlatform {
  /**
   * Applies platform-specific command-line switches early during boot.
   * Called before `app.whenReady()`.
   *
   * @param {Electron.App} _app - The Electron app instance.
   */
  initCommandLine(_app) {
    // Default: No custom command line switches
  }

  /**
   * Configures OS identity, application name, and taskbar group identifiers.
   *
   * @param {Electron.App} app - The Electron app instance.
   */
  configureIdentity(app) {
    app.name = 'astrometrics';
  }

  /**
   * Registers the app as the handler of `astrometrics://` links. A source run
   * (`process.defaultApp`) registers Electron with the app's folder; an installed app
   * registers itself.
   *
   * @param {Electron.App} app - The Electron app instance.
   */
  registerProtocolClient(app) {
    if (process.defaultApp) {
      if (process.argv.length >= 2) {
        app.setAsDefaultProtocolClient('astrometrics', process.execPath, [path.resolve(process.argv[1])]);
      }
    } else {
      app.setAsDefaultProtocolClient('astrometrics');
    }
  }

  /**
   * Configures OS-level quick actions, Jump Lists, or dock menus.
   *
   * @param {Electron.App} _app - The Electron app instance.
   */
  setupUserTasks(_app) {
    // Default: No dynamic user tasks
  }

  /**
   * Configures platform-standard log directory paths and transports for electron-log.
   *
   * @param {Electron.App} app - The Electron app instance.
   * @param {Object} log - The electron-log instance.
   * @returns {string} The resolved log file path.
   */
  configureLogging(app, log) {
    log.transports.file.level = 'info';
    log.transports.file.maxSize = 5 * 1024 * 1024; // 5 MB maximum file size before rotation

    // Intercept and persist unhandled errors to disk without interrupting execution
    if (log.errorHandler && typeof log.errorHandler.startCatching === 'function') {
      log.errorHandler.startCatching({
        showDialog: false,
        onError({ error, processType }) {
          log.error(`[Unhandled ${processType} error]:`, error);
        }
      });
    }

    // Redact sensitive authentication tokens from disk logs
    if (log.hooks && Array.isArray(log.hooks)) {
      log.hooks.push((message) => {
        message.data = message.data.map((item) => {
          if (typeof item === 'string') {
            return item.replace(/ASTROMETRICS_SESSION_TOKEN=[^\s]+/g, 'ASTROMETRICS_SESSION_TOKEN=[REDACTED]');
          }
          return item;
        });
        return message;
      });
    }

    const logPath = path.join(app.getPath('userData'), 'logs', 'main.log');
    log.transports.file.resolvePathFn = () => logPath;
    return logPath;
  }

  /**
   * Adapts and validates native notification options for the host operating system.
   *
   * @param {Object} options - Raw notification options from renderer.
   * @param {Electron.App} _app - The Electron app instance.
   * @returns {Object} Platform-adapted options for new Notification(opts).
   */
  adaptNotificationOptions(options, _app) {
    return {
      title: options.title || 'Astrometrics',
      body: options.body || '',
      icon: options.icon,
      urgency: options.urgency || 'normal',
      tag: options.tag || undefined,
      silent: Boolean(options.silent),
      timeoutType: options.timeoutType || (options.urgency === 'critical' ? 'never' : 'default'),
      actions: options.actions
    };
  }

  /**
   * Resolves the command and arguments to start the backend.
   *
   * @param {string} appPath - Root application path.
   * @param {boolean} isPackaged - Whether the app is packaged.
   * @returns {{ command: string, args: string[], isBinary: boolean } | null} null when no backend is found.
   */
  resolveBackendExecutable(appPath, isPackaged) {
    throw new Error('resolveBackendExecutable must be implemented by platform adapter');
  }

  /**
   * Finds the backend program. A packaged app runs the bundled backend that
   * build/linux/build_astrometrics.sh puts in `dist/backend`. A copy of the
   * source code runs the backend with the Python of the project's virtual
   * environment, which the setup script makes.
   *
   * @param {string} appPath - Root application path.
   * @param {boolean} isPackaged - Whether the app is packaged.
   * @param {{ binaryName: string, venvPythons: string[][] }} names - The bundled
   *   backend's file name, and the virtual environment Pythons to try in order,
   *   each as path parts under `appPath`.
   * @returns {{ command: string, args: string[], isBinary: boolean } | null} null
   *   when neither is there. The caller then reports that the backend is missing.
   */
  findBackendExecutable(appPath, isPackaged, { binaryName, venvPythons }) {
    if (isPackaged) {
      const binary = path.join(appPath, 'dist', 'backend', binaryName);
      if (fs.existsSync(binary)) {
        return { command: binary, args: [], isBinary: true };
      }
    }
    const venvPython = venvPythons
      .map(parts => path.join(appPath, ...parts))
      .find(candidate => fs.existsSync(candidate));
    if (venvPython) {
      return { command: venvPython, args: ['-m', 'backend.main_backend'], isBinary: false };
    }
    return null;
  }

  /**
   * Says how to start the backend and where its log is, for the "backend not running" dialog.
   * The default is the Linux advice.
   *
   * @returns {string}
   */
  backendStartAdvice() {
    return 'Start it with build/linux/run_backend.sh start ' +
      '(check ~/.local/state/astrometrics/logs/run/backend.log if it stops), then retry.';
  }

  /**
   * Says whether a click on the tray icon must open the menu by code. The default is yes
   * (macOS and Windows); Linux shows the menu by itself.
   *
   * @returns {boolean}
   */
  needsTrayClickToOpenMenu() {
    return true;
  }

  /**
   * Determines whether closing all application windows should quit the process.
   *
   * @returns {boolean}
   */
  shouldQuitOnWindowAllClosed() {
    return true;
  }

  /**
   * Terminates a spawned backend process and all of its spawned child processes.
   *
   * @param {import('child_process').ChildProcess} childProcess
   */
  terminateProcessTree(childProcess) {
    if (!childProcess || childProcess.killed) return;
    try {
      childProcess.kill('SIGTERM');
    } catch {
      // Process may already be dead
    }
  }

  /**
   * Pauses heavy analysis and stacking subprocesses (e.g. Siril)
   * without closing the application, freeing CPU/RAM for high-priority tasks.
   *
   * @param {Object} [options]
   * @param {Function} [options.execFn] Injected exec function for testing.
   * @returns {boolean} Whether pause command was issued.
   */
  pauseBackgroundPipelines({ execFn } = {}) {
    // Default: POSIX SIGSTOP pause
    const runExec = execFn || (globalThis.childProcessExec || null);
    if (!runExec) return false;
    try {
      runExec('pkill -STOP -f siril-cli || true');
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Resumes paused analysis and stacking subprocesses.
   *
   * @param {Object} [options]
   * @param {Function} [options.execFn] Injected exec function for testing.
   * @returns {boolean} Whether resume command was issued.
   */
  resumeBackgroundPipelines({ execFn } = {}) {
    // Default: POSIX SIGCONT resume
    const runExec = execFn || (globalThis.childProcessExec || null);
    if (!runExec) return false;
    try {
      runExec('pkill -CONT -f siril-cli || true');
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Returns platform-specific BrowserWindow options (e.g. Window Controls Overlay).
   *
   * @returns {Electron.BrowserWindowConstructorOptions}
   */
  getWindowOptions() {
    return {
      frame: true
    };
  }

  /**
   * Sets up platform-specific application menu and keyboard accelerators.
   *
   * @param {Electron.App} app - The Electron app instance.
   * @param {Object} [options] - Menu options and callbacks.
   * @param {Function} [options.onOpenFile] - Callback when Open File accelerator is pressed.
   * @param {boolean} [options.isDev] - Whether running in development mode.
   * @param {Object} [options.menuModule] - Injected Menu module for testing.
   * @returns {Electron.Menu|null} The built application menu.
   */
  setupApplicationMenu(app, { onOpenFile, isDev = false, menuModule } = {}) {
    const MenuClass = menuModule || (globalThis.ElectronMenu || null);
    if (!MenuClass) return null;

    const template = [
      {
        label: 'File',
        submenu: [
          {
            label: 'Open FITS File...',
            accelerator: 'CmdOrCtrl+O',
            click: () => {
              if (typeof onOpenFile === 'function') {
                onOpenFile();
              }
            }
          },
          { type: 'separator' },
          {
            label: 'Close Window',
            accelerator: 'CmdOrCtrl+W',
            role: 'close'
          },
          {
            label: 'Quit Astrometrics',
            accelerator: 'CmdOrCtrl+Q',
            click: () => app.quit()
          }
        ]
      },
      {
        label: 'View',
        submenu: [
          { role: 'reload', accelerator: 'CmdOrCtrl+R' },
          { role: 'forceReload', accelerator: 'CmdOrCtrl+Shift+R' },
          ...(isDev ? [{ role: 'toggleDevTools', accelerator: 'CmdOrCtrl+Shift+I' }] : []),
          { type: 'separator' },
          { role: 'resetZoom', accelerator: 'CmdOrCtrl+0' },
          { role: 'zoomIn', accelerator: 'CmdOrCtrl+Plus' },
          { role: 'zoomOut', accelerator: 'CmdOrCtrl+-' },
          { type: 'separator' },
          { role: 'togglefullscreen', accelerator: 'F11' }
        ]
      },
      {
        label: 'Window',
        submenu: [
          { role: 'minimize', accelerator: 'CmdOrCtrl+M' },
          { role: 'zoom' }
        ]
      }
    ];

    const menu = MenuClass.buildFromTemplate(template);
    MenuClass.setApplicationMenu(menu);
    return menu;
  }
}
