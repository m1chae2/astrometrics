/**
 * @fileoverview Electron main process for the Astrometrics application.
 * Orchestrates application lifecycle, window management, and backend services.
 */
import { app, ipcMain, protocol, BrowserWindow, Notification, Tray, Menu, nativeImage, session, nativeTheme, screen, dialog, powerMonitor, shell } from 'electron';
import path from 'path';
import fs from 'fs';
import process from 'process';
import os from 'os';
import log from 'electron-log';
import isDev from 'electron-is-dev';

// Modularized logic
import { registerIpcHandlers } from './ipc_handlers.js';
import { BackendManager } from './backend_manager.js';
import { createTrayMenu } from './tray_menu.js';
import { getPlatform } from './platforms/index.js';
import { PythonTerminalManager } from './python_terminal_manager.js';
import { loadWindowState, trackWindowState } from './window_state.js';
import { backendBaseUrl, backendPort } from './backend_client.js';
import { figureWindowContentSize, resolveFigureTarget } from './figure_target.js';
import { createFigureWindowRegistry } from './figure_windows.js';
import { startPerfMetrics } from './perf_metrics.js';
import { checkGpuAtStartup } from './gpu_startup_check.js';
import { APP_SCHEME_PRIVILEGES, chooseUiSource, createAppProtocolHandler } from './app_protocol.js';
import { harnessWebPreferences, harnessWindowOptions, showMainWindow } from './harness_mode.js';

const platform = getPlatform();
const pythonTerminalManager = new PythonTerminalManager({ platform });

// Early platform command-line arguments (e.g. Wayland window decorations)
platform.initCommandLine(app);

// Enforce resource constraints: cap V8 JavaScript heap size to 2GB to prevent memory bloat
app.commandLine.appendSwitch('js-flags', '--max-old-space-size=2048');

// Application identity and taskbar grouping
platform.configureIdentity(app);

/**
 * Extracts a candidate file path from application launch arguments.
 * Filters out Electron/Node binaries, switches, and current-directory tokens.
 *
 * @param {string[]} args Command-line arguments array.
 * @returns {string|null} Resolved file path if found, otherwise null.
 */
function extractFilePath(args) {
  if (!Array.isArray(args)) return null;
  for (const arg of args) {
    if (!arg || arg.startsWith('-') || arg === '.' || arg.startsWith('astrometrics://')) continue;
    // The program itself: `electron` on Linux, `electron.exe` on Windows.
    if (arg.endsWith('electron') || arg.endsWith('electron.exe') || arg.endsWith('electron.js') || arg.endsWith('main.js')) continue;
    // The installed Windows app's own program, astrometrics.exe.
    if (process.platform === 'win32' && path.resolve(arg).toLowerCase() === process.execPath.toLowerCase()) continue;
    return path.resolve(arg);
  }
  return null;
}

/**
 * Extracts a requested workspace mode from --mode=<Name> command-line arguments.
 *
 * @param {string[]} args Command-line arguments array.
 * @returns {string|null} The target mode name or null.
 */
function extractModeArg(args) {
  if (!Array.isArray(args)) return null;
  for (const arg of args) {
    if (arg && arg.startsWith('--mode=')) {
      return arg.slice(7).replace(/^['"]|['"]$/g, '');
    }
  }
  return null;
}

/**
 * Extracts a custom URL protocol string (astrometrics://...) from command line arguments.
 *
 * @param {string[]} args Command-line arguments array.
 * @returns {string|null} The URL string if found, otherwise null.
 */
function extractUrlArg(args) {
  if (!Array.isArray(args)) return null;
  for (const arg of args) {
    if (arg && typeof arg === 'string' && arg.startsWith('astrometrics://')) {
      return arg;
    }
  }
  return null;
}

/**
 * Parses an astrometrics:// protocol URL and dispatches the action to the frontend.
 * Examples:
 *   astrometrics://mode/Planetarium
 *   astrometrics://target/M31?mode=Planetarium
 *
 * @param {string} rawUrl
 * @param {Electron.BrowserWindow} win
 */
function handleProtocolUrl(rawUrl, win) {
  if (!rawUrl || !win || win.isDestroyed() || !win.webContents) return;
  try {
    const parsed = new URL(rawUrl);
    // Path routing: astrometrics://mode/<modeName> or astrometrics://target/<targetName>
    const host = parsed.hostname || parsed.host;
    const pathname = parsed.pathname.replace(/^\/+/, '');
    const searchParams = parsed.searchParams;

    if (host === 'mode' || pathname.startsWith('mode/')) {
      const mode = host === 'mode' ? decodeURIComponent(pathname) : decodeURIComponent(pathname.replace(/^mode\//, ''));
      if (mode) {
        win.webContents.send('navigate-mode', mode);
      }
    } else if (host === 'target' || pathname.startsWith('target/')) {
      const targetName = host === 'target' ? decodeURIComponent(pathname) : decodeURIComponent(pathname.replace(/^target\//, ''));
      const mode = searchParams.get('mode');
      if (mode) {
        win.webContents.send('navigate-mode', mode);
      }
      if (targetName) {
        win.webContents.send('remote-action', { action: 'targetSelected', payload: targetName });
      }
    }
  } catch (err) {
    log.warn('Failed to parse protocol URL:', rawUrl, err);
  }
}

let queuedFileToOpen = extractFilePath(process.argv);
let queuedModeToOpen = extractModeArg(process.argv);
let queuedUrlToOpen = extractUrlArg(process.argv);

// Register Custom URL Protocol (astrometrics://)
platform.registerProtocolClient(app);

// Configure OS user tasks / Jump Lists / Dock
platform.setupUserTasks(app);

// Single Instance Lock
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', (_event, commandLine) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();

      const urlArg = extractUrlArg(commandLine);
      if (urlArg) {
        handleProtocolUrl(urlArg, mainWindow);
      }

      const filePath = extractFilePath(commandLine);
      if (filePath && mainWindow.webContents) {
        mainWindow.webContents.send('open-file', filePath);
        app.addRecentDocument(filePath);
      }

      const modeArg = extractModeArg(commandLine);
      if (modeArg && mainWindow.webContents) {
        mainWindow.webContents.send('navigate-mode', modeArg);
      }
    }
  });
}

// OS Deep Linking listener (macOS and Linux portal/desktop events)
app.on('open-url', (event, url) => {
  event.preventDefault();
  if (mainWindow && !mainWindow.isDestroyed() && mainWindow.webContents) {
    handleProtocolUrl(url, mainWindow);
  } else {
    queuedUrlToOpen = url;
  }
});

// OS File Association listener (macOS and portal events)
app.on('open-file', (event, filePath) => {
  event.preventDefault();
  if (mainWindow && !mainWindow.isDestroyed() && mainWindow.webContents) {
    mainWindow.webContents.send('open-file', filePath);
    app.addRecentDocument(filePath);
  } else {
    queuedFileToOpen = filePath;
  }
});

// Configure Logging via platform adapter
platform.configureLogging(app, log);

// Define global references
let mainWindow = null;
let secondaryWindow = null;
const auxiliaryWindows = new Map();
const windowModes = new Map();
let splashWindow = null;
let splashShownAt = 0;
let isOpeningMainWindow = false;
// Whether the main window should maximize on first show: true unless a saved
// window-state file says the user last left it un-maximized at a specific size.
let shouldMaximizeMainWindow = true;
let tray = null;
let trayMenu = null;
const backendManager = new BackendManager(app);

// Global State
const __dirname = path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Z]:)/, '$1'));
const getAppPath = (...parts) => path.join(app.getAppPath(), ...parts);

// Where the UI loads from: the Vite server in development, otherwise the private app:// address
// (see app_protocol.js). The scheme must be declared before the app is ready.
const uiSource = chooseUiSource(isDev, process.env, getAppPath('dist'));
protocol.registerSchemesAsPrivileged([APP_SCHEME_PRIVILEGES]);

// Minimum time the splash window stays up, just enough to avoid a flash of
// unstyled content or a one-frame flicker of the main window before it's
// actually shown. The real gate on how long the splash stays up is every
// mode reporting its data loaded (see dismissSplashAndShowMainWindow and
// ui/common/utils/appBootReadiness.ts); this is just a floor under that.
const SPLASH_MIN_DURATION_MS = 500;

/**
 * Creates and shows the splash window immediately on app launch.
 *
 * Context isolation is strictly enabled and nodeIntegration disabled
 * to ensure that even the local splash HTML cannot execute arbitrary node code.
 */
function createSplashWindow() {
  splashWindow = new BrowserWindow({
    width: 320,
    height: 290,
    frame: false,
    transparent: true,
    resizable: false,
    movable: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    icon: getAppPath('assets', 'orbit.png'),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
    },
  });
  splashWindow.loadFile(getAppPath('electron', 'splash.html'));
  splashShownAt = Date.now();
}

/**
 * Maximum time to wait for the renderer's "every mode is fully loaded"
 * signal (see ui/common/utils/appBootReadiness.ts) before showing the main
 * window anyway. Without this, a single mode whose data-load never resolves
 * (e.g. a hung request) would leave the splash screen up forever.
 */
const APP_FULLY_LOADED_TIMEOUT_MS = 30000;

/** Set by createMainWindow(); cleared once dismissSplashAndShowMainWindow() runs. */
let appFullyLoadedTimeout = null;

/** Guards dismissSplashAndShowMainWindow() against running twice (real signal vs. timeout racing). */
let splashDismissed = false;

/**
 * Closes the splash window and reveals the main window, waiting out any
 * remaining time on SPLASH_MIN_DURATION_MS since the splash was shown.
 *
 * Called once every mode has reported its initial data loaded (normal path,
 * via the 'app-fully-loaded' IPC message) or once APP_FULLY_LOADED_TIMEOUT_MS
 * has elapsed without that happening (fallback path, so the app never looks
 * permanently hung on a stuck load).
 */
function dismissSplashAndShowMainWindow() {
  if (splashDismissed) return;
  splashDismissed = true;
  if (appFullyLoadedTimeout) {
    clearTimeout(appFullyLoadedTimeout);
    appFullyLoadedTimeout = null;
  }

  const elapsed = Date.now() - splashShownAt;
  const remaining = Math.max(SPLASH_MIN_DURATION_MS - elapsed, 0);
  setTimeout(() => {
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close();
    splashWindow = null;
    if (mainWindow && !mainWindow.isDestroyed()) {
      // maximize() before the window is shown; calling it while show:false is
      // still pending, some Linux window managers map (show) the window early.
      if (shouldMaximizeMainWindow) mainWindow.maximize();
      showMainWindow(mainWindow, process.env);
    }
  }, remaining);
}

/**
 * Opens the main window once the backend has finished loading its star catalog.
 *
 * The backend's "ready" signal can arrive more than once (it is matched against
 * streamed output), so this guards against starting a second wait or window
 * while one is already underway.
 */
async function openMainWindowWhenBackendIsWarm() {
  if (mainWindow || isOpeningMainWindow) return;
  isOpeningMainWindow = true;
  let isWarm = await backendManager.waitUntilWarm();
  // A backend that is missing or dead cannot be fixed by opening the window
  // anyway, so say so and offer a retry instead of showing an empty app.
  while (!isWarm && ['unreachable', 'exited'].includes(backendManager.warmUpFailureReason)) {
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.hide();
    const { response } = await dialog.showMessageBox({
      type: 'error',
      title: 'Astrometrics backend not running',
      message: 'The Astrometrics backend is not running.',
      detail: `Nothing answered on ${backendBaseUrl()}. ${platform.backendStartAdvice(app.isPackaged)}`,
      buttons: ['Retry', 'Quit'],
      defaultId: 0,
      cancelId: 1,
    });
    if (response !== 0) {
      app.quit();
      return;
    }
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.show();
    isWarm = await backendManager.waitUntilWarm();
  }
  createMainWindow();
}

/**
 * Shared window configuration for main and secondary windows.
 *
 * Enforces strict security boundaries by disabling `nodeIntegration` and
 * enabling `contextIsolation`. Exposes only the whitelisted IPC API defined
 * in `preload.js` to the React renderer context.
 */
const getWindowOptions = () => {
  const platformWindowOptions = platform.getWindowOptions();
  // Passed through as a renderer command-line flag (rather than an IPC round
  // trip) so the custom title bar's presence is known synchronously at first
  // paint, with no flash of the wrong chrome.
  const isFrameless = platformWindowOptions.frame === false;

  return {
    show: true,
    width: 1280,
    height: 800,
    minWidth: 1024,
    minHeight: 700,
    frame: true,
    backgroundColor: '#181818',
    icon: getAppPath('assets', 'orbit-smooth-256.png'),
    resizable: true,
    ...platformWindowOptions,
    // Only when the TPM harness asks for a window size (a headless run; see harness_mode.js).
    ...harnessWindowOptions(process.env),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
      // Only when the TPM harness started the app: no throttling of a hidden or covered page (see harness_mode.js).
      ...harnessWebPreferences(process.env),
      additionalArguments: [
        `--astrometrics-frameless=${isFrameless}`,
        `--astrometrics-backend-port=${backendPort()}`,
      ]
    }
  };
};

/**
 * Wires a BrowserWindow's maximize, focus, and fullscreen transitions to
 * notify its own renderer, so a custom title bar stays in sync with real
 * window state it doesn't otherwise observe directly: the maximize/restore
 * button icon (including transitions triggered outside that button, e.g. a
 * window-manager double-click or edge-snap), dimming to match OS-native title
 * bars when the window loses focus, and hiding itself in fullscreen the way
 * native chrome would.
 *
 * @param {Electron.BrowserWindow} win
 */
function watchWindowChromeState(win) {
  const send = (channel, value) => {
    if (!win.isDestroyed() && win.webContents) {
      win.webContents.send(channel, value);
    }
  };

  const notifyMaximized = () => send('window-maximized-changed', win.isMaximized());
  win.on('maximize', notifyMaximized);
  win.on('unmaximize', notifyMaximized);

  win.on('focus', () => send('window-focus-changed', true));
  win.on('blur', () => send('window-focus-changed', false));

  const notifyFullscreen = () => send('window-fullscreen-changed', win.isFullScreen());
  win.on('enter-full-screen', notifyFullscreen);
  win.on('leave-full-screen', notifyFullscreen);
}

/**
 * Creates the main application window.
 *
 * Initializes the React frontend and binds the IPC event handlers that bridge
 * the renderer process to the Python backend process (`backendManager`).
 */
async function createMainWindow() {
  const savedState = loadWindowState(app);
  const windowOptions = { ...getWindowOptions(), show: false };
  if (savedState) {
    windowOptions.width = savedState.width;
    windowOptions.height = savedState.height;
    // Only reuse the saved position if it still lands on a currently connected
    // display; a monitor removed/reconfigured since the last run (or an
    // absolute position Wayland never actually honored) could otherwise place
    // the window off-screen with no way for the user to reach it.
    const savedPositionIsOnScreen =
      typeof savedState.x === 'number' &&
      typeof savedState.y === 'number' &&
      screen.getAllDisplays().some((display) => {
        const { x, y, width, height } = display.workArea;
        return savedState.x >= x && savedState.y >= y && savedState.x < x + width && savedState.y < y + height;
      });
    if (savedPositionIsOnScreen) {
      windowOptions.x = savedState.x;
      windowOptions.y = savedState.y;
    }
  }
  shouldMaximizeMainWindow = !savedState || savedState.isMaximized;

  mainWindow = new BrowserWindow(windowOptions);
  mainWindow.setMenuBarVisibility(false);
  trackWindowState(mainWindow, app);
  watchWindowChromeState(mainWindow);

  // The splash stays up until the renderer reports every mode has finished
  // loading (see the 'app-fully-loaded' IPC handler wired below, and
  // ui/common/utils/appBootReadiness.ts), not just first paint -- with this
  // timeout as a safety net so a stuck load can't hang the app on the splash
  // screen forever.
  splashDismissed = false;
  if (appFullyLoadedTimeout) clearTimeout(appFullyLoadedTimeout);
  appFullyLoadedTimeout = setTimeout(() => {
    log.warn(`Main window did not report fully loaded within ${APP_FULLY_LOADED_TIMEOUT_MS}ms; showing it anyway.`);
    dismissSplashAndShowMainWindow();
  }, APP_FULLY_LOADED_TIMEOUT_MS);

  mainWindow.loadURL(uiSource.url);

  // Deliver any pending file association or workspace mode once the frontend is ready
  mainWindow.webContents.once('did-finish-load', () => {
    if (queuedFileToOpen) {
      mainWindow.webContents.send('open-file', queuedFileToOpen);
      queuedFileToOpen = null;
    }
    if (queuedModeToOpen) {
      mainWindow.webContents.send('navigate-mode', queuedModeToOpen);
      queuedModeToOpen = null;
    }
    if (queuedUrlToOpen) {
      handleProtocolUrl(queuedUrlToOpen, mainWindow);
      queuedUrlToOpen = null;
    }
  });

    registerIpcHandlers(
    mainWindow,
    createSecondaryWindow,
    backendManager,
    updateTrayMenu,
    {
      createDisplayWindow,
      closeSecondaryWindow,
      setWindowMode,
      windowModes,
      createFigureWindow,
      onAppFullyLoaded: dismissSplashAndShowMainWindow,
    },
    platform,
    pythonTerminalManager
  );

  mainWindow.on('closed', () => {
    mainWindow = null;

    // Check if any auxiliary user windows remain
    const hasRemainingUserWindows = auxiliaryWindows.size > 0;
    if (!hasRemainingUserWindows) {
      log.info('Last application window closed. Cleaning up tray and terminating app...');
      if (trayMenu) {
        trayMenu.stop();
        trayMenu = null;
      }
      if (tray && !tray.isDestroyed()) {
        tray.destroy();
        tray = null;
      }
      if (platform.shouldQuitOnWindowAllClosed()) {
        app.quit();
      }
    }
  });
}

/**
 * Creates an auxiliary display window for multi-screen and multi-window workflows.
 *
 * Automatically detects available secondary monitors and positions the new
 * window on the secondary display when present.
 *
 * @param {Object} [options]
 * @param {string} [options.mode] Target display mode to open with (e.g. 'Image Processing').
 * @param {number} [options.displayIndex] Optional specific monitor index.
 * @returns {BrowserWindow} The created window.
 */
function createDisplayWindow(options = {}) {
  const { mode = '', displayIndex } = options;
  const windowOptions = { ...getWindowOptions() };

  // If multiple displays exist, target a secondary monitor
  const allDisplays = screen.getAllDisplays();
  if (allDisplays.length > 1) {
    const primaryDisplay = screen.getPrimaryDisplay();
    let targetDisplay;
    if (typeof displayIndex === 'number' && allDisplays[displayIndex]) {
      targetDisplay = allDisplays[displayIndex];
    } else {
      targetDisplay = allDisplays.find((d) => d.id !== primaryDisplay.id) || allDisplays[1];
    }

    if (targetDisplay) {
      windowOptions.x = targetDisplay.bounds.x + 50;
      windowOptions.y = targetDisplay.bounds.y + 50;
      windowOptions.width = Math.min(windowOptions.width, targetDisplay.bounds.width - 100);
      windowOptions.height = Math.min(windowOptions.height, targetDisplay.bounds.height - 100);
    }
  }

  const win = new BrowserWindow(windowOptions);
  win.setMenuBarVisibility(false);
  watchWindowChromeState(win);
  const winId = win.id;
  auxiliaryWindows.set(winId, win);

  if (mode) {
    windowModes.set(win.webContents.id, mode);
  }

  const queryParams = new URLSearchParams();
  if (mode) queryParams.set('mode', mode);
  queryParams.set('windowId', String(winId));
  const queryString = queryParams.toString() ? `?${queryParams.toString()}` : '';

  win.loadURL(`${uiSource.url}${queryString}`);

  win.on('closed', () => {
    auxiliaryWindows.delete(winId);
    windowModes.delete(win.webContents.id);
    if (secondaryWindow === win) {
      secondaryWindow = null;
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('secondary-window-closed');
      }
    }

    // If main window was already closed and this was the last auxiliary window
    if ((!mainWindow || mainWindow.isDestroyed()) && auxiliaryWindows.size === 0) {
      log.info('Last auxiliary window closed. Cleaning up tray and terminating app...');
      if (trayMenu) {
        trayMenu.stop();
        trayMenu = null;
      }
      if (tray && !tray.isDestroyed()) {
        tray.destroy();
        tray = null;
      }
      if (platform.shouldQuitOnWindowAllClosed()) {
        app.quit();
      }
    }
  });

  return win;
}

/** One open window per figure, so a figure shown again reuses its window. */
const figureWindows = createFigureWindowRegistry();

/**
 * Opens a pop-up figure window for a Matplotlib plot, or brings forward the
 * window that already shows it (it is reloaded to show the latest drawing).
 * Supports both interactive WebAgg URLs and fallback static PNG images.
 *
 * Only the backend's own `/figure/<number>` page, or a PNG file in the
 * backend's scratch folder, may open (see `figure_target.js`). Anything else
 * is logged and refused, and no window opens.
 *
 * @param {string|{plotPath?: string, interactiveUrl?: string}} target
 *   Filesystem path, interactive URL, or descriptor object.
 * @returns {BrowserWindow|null} The window that shows the figure, or null when the target was refused.
 */
function createFigureWindow(target) {
  const { interactiveUrl, plotPath, figureSize, rejected } = resolveFigureTarget(target);
  for (const reason of rejected) {
    log.warn(reason);
  }
  if (!interactiveUrl && !plotPath) {
    return null;
  }

  const figureKey = interactiveUrl || plotPath;
  return figureWindows.openOrReuse(
    figureKey,
    () => buildFigureWindow(interactiveUrl, plotPath, figureSize),
    (win) => {
      if (interactiveUrl) {
        win.loadURL(interactiveUrl);
      } else {
        win.loadURL(figureImagePageUrl(plotPath));
      }
    }
  );
}

/**
 * Makes the window for one figure and loads the figure into it.
 *
 * @param {string|null} interactiveUrl The figure's interactive page, if any.
 * @param {string|null} plotPath The figure's PNG file, used without a page.
 * @param {{width: number, height: number}|null} figureSize The figure's size
 *   in pixels, used to fit the window to the interactive page.
 * @returns {BrowserWindow} The new window.
 */
function buildFigureWindow(interactiveUrl, plotPath, figureSize) {
  // Fit the window to the interactive page, which draws the figure at its
  // own size. The PNG page shrinks its picture to fit, so it keeps the usual
  // size. The work area comes from the screen the app window is on.
  const parentWindow = BrowserWindow.getFocusedWindow() || mainWindow;
  const display = parentWindow && !parentWindow.isDestroyed()
    ? screen.getDisplayMatching(parentWindow.getBounds())
    : screen.getPrimaryDisplay();
  const contentSize = figureWindowContentSize(interactiveUrl ? figureSize : null, display.workAreaSize);

  const figureWin = new BrowserWindow({
    width: contentSize.width,
    height: contentSize.height,
    useContentSize: true,
    title: 'Astrometrics Figure',
    backgroundColor: '#0a0d14',
    icon: getAppPath('assets', 'orbit.png'),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
    },
  });

  figureWin.setMenuBarVisibility(false);

  if (interactiveUrl) {
    figureWin.loadURL(interactiveUrl);
  } else {
    figureWin.loadURL(figureImagePageUrl(plotPath));
  }

  const windowId = `figure-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  auxiliaryWindows.set(windowId, figureWin);

  figureWin.on('closed', () => {
    auxiliaryWindows.delete(windowId);
  });

  return figureWin;
}

/**
 * Builds the page that shows a figure's PNG picture.
 *
 * @param {string} plotPath The PNG file to show.
 * @returns {string} A `data:` address of the page.
 */
function figureImagePageUrl(plotPath) {
    let imageSrc = '';
    try {
      const imgBuffer = fs.readFileSync(plotPath);
      imageSrc = `data:image/png;base64,${imgBuffer.toString('base64')}`;
    } catch (err) {
      log.error(`Failed to read figure image at ${plotPath}:`, err);
    }

    const htmlContent = `
      <!DOCTYPE html>
      <html>
        <head>
          <title>Astrometrics Figure</title>
          <style>
            body {
              margin: 0;
              padding: 16px;
              background-color: #0a0d14;
              display: flex;
              align-items: center;
              justify-content: center;
              height: calc(100vh - 32px);
              overflow: auto;
              box-sizing: border-box;
            }
            img {
              max-width: 100%;
              max-height: 100%;
              object-fit: contain;
              box-shadow: 0 4px 20px rgba(0, 0, 0, 0.6);
              border-radius: 4px;
            }
          </style>
        </head>
        <body>
          ${imageSrc ? `<img src="${imageSrc}" alt="Figure" />` : '<div style="color: #e95420; font-family: monospace;">Figure image not found</div>'}
        </body>
      </html>
    `;
    return `data:text/html;charset=utf-8,${encodeURIComponent(htmlContent)}`;
}

/**
 * Creates or focuses the secondary window for dual-screen setups.
 *
 * Functions identically to the main window but doesn't handle the backend
 * lifecycle. Useful for separating the Planetarium from the Processing views.
 *
 * @param {string} [mode] Optional initial mode for the secondary window.
 * @returns {BrowserWindow}
 */
function createSecondaryWindow(mode) {
  if (secondaryWindow && !secondaryWindow.isDestroyed()) {
    secondaryWindow.focus();
    return secondaryWindow;
  }
  secondaryWindow = createDisplayWindow({ mode });
  return secondaryWindow;
}

/**
 * Closes the secondary window if currently open.
 */
function closeSecondaryWindow() {
  if (secondaryWindow && !secondaryWindow.isDestroyed()) {
    secondaryWindow.close();
    secondaryWindow = null;
  }
}

/**
 * Updates the tracked active mode for a window's webContents.
 *
 * @param {number} webContentsId The sender webContents ID.
 * @param {string} mode The active workspace display mode.
 */
function setWindowMode(webContentsId, mode) {
  if (mode) {
    windowModes.set(webContentsId, mode);
  } else {
    windowModes.delete(webContentsId);
  }
}

/**
 * Passes the renderer's live details to the tray menu.
 *
 * @param {Object} [status] Optional live workspace details.
 * @param {string} [status.activeTarget] e.g. "M31 Andromeda Galaxy"
 */
function updateTrayMenu(status = {}) {
  if (trayMenu) trayMenu.setTarget(status.activeTarget || null);
}

// App Initialization

app.on('ready', () => {
  if (uiSource.mode === 'app') {
    protocol.handle('app', createAppProtocolHandler(uiSource.distRoot));
  }

  // Performance runs only: samples process metrics when ASTROMETRICS_PERF_METRICS names a file.
  startPerfMetrics(app, { ipcMain });

  // Logs which graphics card the app really got and, if NVIDIA failed, restarts once on Intel.
  void checkGpuAtStartup(app, { logger: log, BrowserWindow });

  // Astrometrics always renders dark (night-vision friendly for observatory use),
  // independent of the desktop's own light/dark setting, so OS theme changes are
  // not forwarded to renderers.
  nativeTheme.themeSource = 'dark';

  createSplashWindow();

  // ---------------------------------------------------------------------------
  // Content Security Policy
  // Locks down what the renderer can load/connect to. No unsafe-eval permitted.
  // Dev allows the Vite dev server; production is restricted to localhost only.
  // ---------------------------------------------------------------------------
  // The backend's address comes from ASTROMETRICS_PORT, like every other
  // backend call, so a backend on another port is not blocked here.
  const backendHost = `127.0.0.1:${backendPort()}`;
  const devCsp = [
    "default-src 'self'",
    `connect-src 'self' http://${backendHost} ws://${backendHost} http://127.0.0.1:5173 ws://127.0.0.1:5173`,
    // @vitejs/plugin-react injects an inline preamble script for Fast Refresh (HMR).
    // unsafe-inline is required in dev; production is bundled with no inline scripts.
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: blob: http://${backendHost}`,
    "font-src 'self' data:",
  ].join('; ');

  const prodCsp = [
    "default-src 'self'",
    `connect-src 'self' http://${backendHost} ws://${backendHost}`,
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    // The backend's own origin, so an <img> may load a /static picture directly (never file:).
    `img-src 'self' data: blob: http://${backendHost}`,
    "font-src 'self' data:",
  ].join('; ');

  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    callback({
      responseHeaders: {
        ...details.responseHeaders,
        'Content-Security-Policy': [uiSource.mode === 'dev' ? devCsp : prodCsp],
      },
    });
  });

  // Intercept window.open and top-level navigation on all webContents
  // Ensures external links (http/https) open in the user's OS browser and
  // internal links cannot cause accidental top-level app navigations or reloads.
  app.on('web-contents-created', (_event, contents) => {
    contents.setWindowOpenHandler(({ url }) => {
      if (url.startsWith('http:') || url.startsWith('https:')) {
        shell.openExternal(url).catch((err) => log.warn('Failed opening external URL:', err));
        return { action: 'deny' };
      }
      return { action: 'allow' };
    });

    contents.on('will-navigate', (event, navigationUrl) => {
      // Allow Vite HMR / dev server and initial file:// root
      const parsedUrl = new URL(navigationUrl);
      if (parsedUrl.protocol === 'http:' || parsedUrl.protocol === 'https:') {
        if (!isDev || (parsedUrl.hostname !== '127.0.0.1' && parsedUrl.hostname !== 'localhost')) {
          event.preventDefault();
          shell.openExternal(navigationUrl).catch((err) => log.warn('Failed opening external URL:', err));
        }
      } else if (parsedUrl.protocol === 'app:' && parsedUrl.hostname !== '.') {
        event.preventDefault();
      } else if (parsedUrl.protocol === 'file:' && !navigationUrl.endsWith('index.html')) {
        // Prevent navigating the main webContents to local markdown/docs files directly
        event.preventDefault();
      }
    });
  });

  // Setup platform application menu with standard desktop accelerators (Ctrl+O, Ctrl+Q, F11)
  platform.setupApplicationMenu(app, {
    onOpenFile: async () => {
      const targetWindow = BrowserWindow.getFocusedWindow() || mainWindow;
      if (!targetWindow || targetWindow.isDestroyed()) return;
      try {
        const result = await dialog.showOpenDialog(targetWindow, {
          title: 'Open FITS Image',
          filters: [
            { name: 'FITS Images', extensions: ['fits', 'fit', 'fts'] },
            { name: 'All Files', extensions: ['*'] }
          ],
          properties: ['openFile']
        });
        if (!result.canceled && result.filePaths && result.filePaths.length > 0) {
          const filePath = result.filePaths[0];
          targetWindow.webContents.send('open-file', filePath);
          app.addRecentDocument(filePath);
        }
      } catch (err) {
        log.warn('Open file accelerator failed:', err);
      }
    },
    isDev,
    menuModule: Menu
  });

  // System Resource Guardian: Automatically pause background compute pipelines
  // (Siril stacking, plate solvers) when switching to battery power or locking screen,
  // preserving battery life and telescope tracking stability without requiring user action.
  try {
    powerMonitor.on('on-battery', () => {
      log.info('System switched to battery power: auto-pausing heavy background compute pipelines.');
      platform.pauseBackgroundPipelines();
      pythonTerminalManager.pause();
    });

    powerMonitor.on('on-ac', () => {
      log.info('System connected to AC power: auto-resuming background compute pipelines.');
      platform.resumeBackgroundPipelines();
      pythonTerminalManager.resume();
    });

    powerMonitor.on('lock-screen', () => {
      log.info('Screen locked: auto-pausing heavy background compute pipelines.');
      platform.pauseBackgroundPipelines();
      pythonTerminalManager.pause();
    });

    powerMonitor.on('unlock-screen', () => {
      log.info('Screen unlocked: auto-resuming background compute pipelines.');
      platform.resumeBackgroundPipelines();
      pythonTerminalManager.resume();
    });
  } catch (err) {
    log.debug('Power monitor initialization skipped:', err);
  }

  // Start backend and transition to UI once it has finished warming up. The
  // splash stays up until then, and further still until every mode reports
  // its own data loaded (see dismissSplashAndShowMainWindow), so nothing
  // opens onto an empty or half-loaded app.
  backendManager.start(openMainWindowWhenBackendIsWarm);

  // System Tray
  try {
    const trayIconPath = getAppPath('assets', 'tray-icon-22.png');
    const trayIcon = nativeImage.createFromPath(trayIconPath);
    tray = new Tray(trayIcon);
    tray.setToolTip('Astrometrics');

    // Native tray menu: the desktop draws it under the icon.
    trayMenu = createTrayMenu({
      tray,
      Menu,
      getMainWindow: () => mainWindow,
      quit: () => app.quit(),
      notify: (title, body) => new Notification({ title, body }).show(),
      needsClickToOpenMenu: platform.needsTrayClickToOpenMenu(),
      log,
    });
  } catch (err) {
    log.warn('Tray creation failed:', err);
  }
});

app.on('window-all-closed', () => {
  pythonTerminalManager.stopAll();
  backendManager.stop();
  if (platform.shouldQuitOnWindowAllClosed()) app.quit();
});

app.on('before-quit', () => {
  pythonTerminalManager.stopAll();
  if (trayMenu) {
    trayMenu.stop();
    trayMenu = null;
  }
  if (tray && !tray.isDestroyed()) {
    tray.destroy();
    tray = null;
  }
  backendManager.stop();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createMainWindow();
});
