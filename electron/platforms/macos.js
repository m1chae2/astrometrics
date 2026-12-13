/**
 * @fileoverview macOS platform adapter for Astrometrics.
 * Handles macOS dock menus, top menubar integration, native notification center,
 * and standard ~/Library/Logs log directory paths.
 */

import path from 'path';
import { Menu } from 'electron';
import { BasePlatform } from './base.js';

/**
 * macOS platform implementation.
 */
export class MacOSPlatform extends BasePlatform {
  /**
   * Sets app name.
   *
   * @param {Electron.App} app
   */
  configureIdentity(app) {
    app.name = 'Astrometrics';
  }

  /**
   * Configures macOS Dock menu.
   *
   * @param {Electron.App} app
   */
  setupUserTasks(app) {
    if (!app.dock) return;
    try {
      const dockMenu = Menu.buildFromTemplate([
        {
          label: 'Open Planetarium',
          click: () => {
            app.emit('open-url', {}, 'astrometrics://mode/Planetarium');
          }
        },
        {
          label: 'Observatory Manager',
          click: () => {
            app.emit('open-url', {}, 'astrometrics://mode/Observatory%20Manager');
          }
        },
        {
          label: 'Image Processing',
          click: () => {
            app.emit('open-url', {}, 'astrometrics://mode/Image%20Processing');
          }
        }
      ]);
      app.dock.setMenu(dockMenu);
    } catch {
      // Dock configuration failure
    }
  }

  /**
   * Resolves standard macOS ~/Library/Logs path.
   *
   * @param {Electron.App} app
   * @param {Object} log
   * @returns {string}
   */
  configureLogging(app, log) {
    super.configureLogging(app, log);
    const logPath = path.join(app.getPath('home'), 'Library', 'Logs', 'Astrometrics', 'main.log');
    log.transports.file.resolvePathFn = () => logPath;
    return logPath;
  }

  /**
   * Formats notification options for macOS Notification Center.
   *
   * @param {Object} options
   * @param {Electron.App} _app
   * @returns {Object}
   */
  adaptNotificationOptions(options, _app) {
    const adapted = {
      title: options.title || 'Astrometrics',
      body: options.body || '',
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
   * Finds the macOS backend: the bundled one in a packaged app, or `.venv` in
   * a copy of the source code.
   *
   * @param {string} appPath
   * @param {boolean} isPackaged
   * @returns {{ command: string, args: string[], isBinary: boolean } | null}
   */
  resolveBackendExecutable(appPath, isPackaged) {
    return this.findBackendExecutable(appPath, isPackaged, {
      binaryName: 'backend',
      venvPythons: [['.venv', 'bin', 'python3']]
    });
  }

  /**
   * Closing all windows on macOS does not quit the application.
   *
   * @returns {boolean}
   */
  shouldQuitOnWindowAllClosed() {
    return false;
  }

  /**
   * Configures macOS system menu bar with standard Application and Edit menus.
   *
   * @param {Electron.App} app
   * @param {Object} [options]
   * @returns {Electron.Menu|null}
   */
  setupApplicationMenu(app, { onOpenFile, isDev = false, menuModule = Menu } = {}) {
    if (!menuModule) return null;

    const template = [
      {
        label: app.name || 'Astrometrics',
        submenu: [
          { role: 'about' },
          { type: 'separator' },
          { role: 'services' },
          { type: 'separator' },
          { role: 'hide' },
          { role: 'hideOthers' },
          { role: 'unhide' },
          { type: 'separator' },
          { role: 'quit' }
        ]
      },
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
          { role: 'close' }
        ]
      },
      {
        label: 'Edit',
        submenu: [
          { role: 'undo' },
          { role: 'redo' },
          { type: 'separator' },
          { role: 'cut' },
          { role: 'copy' },
          { role: 'paste' },
          { role: 'selectAll' }
        ]
      },
      {
        label: 'View',
        submenu: [
          { role: 'reload' },
          { role: 'forceReload' },
          ...(isDev ? [{ role: 'toggleDevTools' }] : []),
          { type: 'separator' },
          { role: 'resetZoom' },
          { role: 'zoomIn' },
          { role: 'zoomOut' },
          { type: 'separator' },
          { role: 'togglefullscreen' }
        ]
      },
      {
        label: 'Window',
        submenu: [
          { role: 'minimize' },
          { role: 'zoom' },
          { type: 'separator' },
          { role: 'front' }
        ]
      }
    ];

    const menu = menuModule.buildFromTemplate(template);
    menuModule.setApplicationMenu(menu);
    return menu;
  }
}
