/**
 * @fileoverview Electron preload script.
 * Exposes a minimal, safe API to the renderer via contextBridge to ensure
 * security and isolation between the main and renderer processes.
 */

/* Electron preload scripts run as CommonJS, so `require` is the only way to
   reach the electron module here. The previously named rules no longer fire
   under the current eslint config; `no-require-imports` is the one that does. */
/* eslint-disable @typescript-eslint/no-require-imports */
const { contextBridge, ipcRenderer } = require('electron');

/**
 * Whether this window was created without native OS decorations (see
 * BasePlatform#getWindowOptions), i.e. whether the renderer must draw its
 * own title bar. Passed as a command-line flag on window creation
 * (main.js#getWindowOptions) rather than fetched over IPC, so it's known
 * synchronously at first paint — no flash of the wrong chrome while an
 * async round trip resolves.
 */
const hasCustomTitleBar = process.argv.includes('--astrometrics-frameless=true');

/**
 * The backend's base URL, built from the port the main process passed in
 * `--astrometrics-backend-port` (taken from `ASTROMETRICS_PORT`). The renderer
 * uses this one address for every backend call, so a backend on any port works.
 * Empty when the flag is missing.
 */
const backendPortArgument = process.argv.find((argument) => argument.startsWith('--astrometrics-backend-port='));
const backendBaseUrl = backendPortArgument
	? `http://127.0.0.1:${backendPortArgument.split('=')[1]}`
	: '';

/**
 * Public API exposed to the renderer at window.astrometrics.
 * Provides access to restricted main-process functionality.
 */
const api = {
	app: {
		/**
		 * Request the main process to load the target manager UI.
		 */
		loadTargetManager() {
			ipcRenderer.send('load-target-manager');
		},

		/**
		 * Subscribe to notifications from the main process to load the target manager.
		 * @param {Function} callback Function to call when the event is received.
		 * @returns {Function} Function to unsubscribe from the event.
		 */
		onLoadTargetManager(callback) {
			const handler = (event, ...args) => callback(event, ...args);
			ipcRenderer.on('load-target-manager', handler);
			return () => ipcRenderer.removeListener('load-target-manager', handler);
		},

		/**
		 * Toggle the secondary window on or off.
		 * @param {boolean} enable True to open, false to close.
		 */
		toggleSecondaryWindow(enable) {
			ipcRenderer.send('toggle-secondary-window', enable);
		},

		/**
		 * Subscribe to secondary window closed event (e.g. if user closed it manually).
		 */
		onSecondaryWindowClosed(callback) {
			const handler = (event, ...args) => callback(event, ...args);
			ipcRenderer.on('secondary-window-closed', handler);
			return () => ipcRenderer.removeListener('secondary-window-closed', handler);
		},

		/**
		 * Open a new display window with an optional initial workspace mode.
		 * @param {string|Object} [options] Requested mode string or options object.
		 * @returns {Promise<{ windowId: number } | null>}
		 */
		openDisplayWindow(options) {
			const payload = typeof options === 'string' ? { mode: options } : (options || {});
			return ipcRenderer.invoke('open-display-window', payload);
		},

		/**
		 * Report the current window's active workspace mode to the main process.
		 * @param {string} mode Current mode name.
		 */
		reportWindowMode(mode) {
			ipcRenderer.send('window-mode-changed', mode);
		},

		/**
		 * Route a cross-display navigation action to another window presenting the target display.
		 * @param {Object} intent The navigation intent object.
		 * @returns {Promise<{ handledRemotely: boolean, targetWindowId?: number }>}
		 */
		routeDisplayAction(intent) {
			return ipcRenderer.invoke('route-display-action', intent);
		},

		/**
		 * Subscribe to remote actions forwarded from other application windows.
		 * @param {Function} callback Receives { action, payload, intent }.
		 * @returns {Function} Unsubscribe function.
		 */
		onRemoteAction(callback) {
			const handler = (_event, data) => callback(data);
			ipcRenderer.on('remote-action', handler);
			return () => ipcRenderer.removeListener('remote-action', handler);
		},

		/**
		 * Ask whether the user is looking at the app.
		 * @returns {Promise<'present' | 'away'>}
		 */
		getPresence() {
			return ipcRenderer.invoke('presence-get');
		},

		/**
		 * Subscribe to changes of the presence answer.
		 * @param {function('present' | 'away'): void} callback
		 * @returns {function(): void} Call to unsubscribe.
		 */
		onPresenceChange(callback) {
			const handler = (_event, state) => callback(state);
			ipcRenderer.on('presence-changed', handler);
			return () => ipcRenderer.removeListener('presence-changed', handler);
		},

		/**
		 * Show a native notification.
		 * @param {string} title
		 * @param {string} body
		 * @param {Object} [options]
		 * @param {'normal' | 'critical'} [options.urgency]
		 * @param {string} [options.tag]
		 * @param {boolean} [options.silent]
		 * @param {'default' | 'never'} [options.timeoutType]
		 * @param {string[]} [options.actions]
		 */
		showNotification(title, body, options = {}) {
			ipcRenderer.send('show-notification', { title, body, ...options });
		},

		/**
		 * Update dynamic tray menu with live mount status and active workspace.
		 * @param {Object} status
		 * @param {string} [status.mountStatus]
		 * @param {string} [status.activeTarget]
		 * @param {string} [status.activeMode]
		 */
		updateTrayStatus(status) {
			ipcRenderer.send('update-tray-status', status);
		},

		/**
		 * Enable or disable power-save blocker to prevent system sleep during imaging/guiding.
		 * @param {boolean} enable
		 */
		setPowerSaveBlocker(enable) {
			ipcRenderer.send('set-power-save-blocker', { enable });
		},

		/**
		 * Subscribe to mode navigation events triggered by OS jump lists, dock actions, or tray.
		 * @param {Function} callback (mode: string) => void
		 * @returns {Function} Unsubscribe function
		 */
		onNavigateMode(callback) {
			const handler = (_event, mode) => callback(mode);
			ipcRenderer.on('navigate-mode', handler);
			return () => ipcRenderer.removeListener('navigate-mode', handler);
		},

		/**
		 * Subscribe to OS theme change events (e.g. dark/light system mode toggle).
		 * @param {Function} callback (isDark: boolean) => void
		 * @returns {Function} Unsubscribe function
		 */
		onSystemThemeChanged(callback) {
			const handler = (_event, isDark) => callback(isDark);
			ipcRenderer.on('system-theme-changed', handler);
			return () => ipcRenderer.removeListener('system-theme-changed', handler);
		},

		/**
		 * Subscribe to notification action button clicks.
		 * @param {Function} callback ({ index: number }) => void
		 * @returns {Function} Unsubscribe function
		 */
		onNotificationAction(callback) {
			const handler = (_event, data) => callback(data);
			ipcRenderer.on('notification-action-clicked', handler);
			return () => ipcRenderer.removeListener('notification-action-clicked', handler);
		},

		/**
		 * Update taskbar progress.
		 * @param {number} progress 0-1
		 * @param {string} mode 'normal', 'error', 'none'
		 */
		setProgress(progress, mode) {
			ipcRenderer.send('set-progress', { progress, mode });
		},

		/**
		 * Subscribe to open-file request (from OS association).
		 * @param {Function} callback (path: string) => void
		 */
		onOpenFile(callback) {
			const handler = (event, path) => callback(path);
			ipcRenderer.on('open-file', handler);
			return () => ipcRenderer.removeListener('open-file', handler);
		},

		/**
		 * Tells the main process every mode has finished its initial data load
		 * (see ui/common/utils/appBootReadiness.ts), so the splash screen can be
		 * dismissed. Main window only; other windows never complete the full set
		 * of modes, so they never call this.
		 */
		reportAppFullyLoaded() {
			ipcRenderer.send('app-fully-loaded');
		},

		/**
		 * Save a picture of the main window as a PNG file, for the user guides.
		 * The main process writes only to the user guides' picture folder or the
		 * backend's scratch folder, and resolves to null for any other path.
		 * @param {string} filePath The PNG file to write.
		 * @returns {Promise<string|null>} The path written, or null.
		 */
		captureWindow(filePath) {
			return ipcRenderer.invoke('capture-window', { filePath });
		}
	},
	window: {
		/**
		 * Whether this window has no native title bar and must render its own
		 * (icon, drag region, minimize/maximize/close buttons).
		 */
		hasCustomTitleBar,

		/** Minimize the current window. */
		minimize() {
			ipcRenderer.send('window-minimize');
		},

		/** Toggle the current window between maximized and restored. */
		toggleMaximize() {
			ipcRenderer.send('window-toggle-maximize');
		},

		/** Close the current window. */
		close() {
			ipcRenderer.send('window-close');
		},

		/**
		 * Query whether the current window is currently maximized.
		 * @returns {Promise<boolean>}
		 */
		async isMaximized() {
			return ipcRenderer.invoke('window-is-maximized');
		},

		/**
		 * Subscribe to maximize/restore transitions of the current window,
		 * including ones triggered outside a custom title bar's own button
		 * (e.g. a window-manager double-click or edge-snap).
		 * @param {Function} callback (isMaximized: boolean) => void
		 * @returns {Function} Unsubscribe function
		 */
		onMaximizedChange(callback) {
			const handler = (_event, isMaximized) => callback(isMaximized);
			ipcRenderer.on('window-maximized-changed', handler);
			return () => ipcRenderer.removeListener('window-maximized-changed', handler);
		},

		/**
		 * Query whether the current window currently has OS focus.
		 * @returns {Promise<boolean>}
		 */
		async isFocused() {
			return ipcRenderer.invoke('window-is-focused');
		},

		/**
		 * Subscribe to focus/blur transitions of the current window, so a
		 * custom title bar can dim to match native OS-drawn title bars.
		 * @param {Function} callback (isFocused: boolean) => void
		 * @returns {Function} Unsubscribe function
		 */
		onFocusChange(callback) {
			const handler = (_event, isFocused) => callback(isFocused);
			ipcRenderer.on('window-focus-changed', handler);
			return () => ipcRenderer.removeListener('window-focus-changed', handler);
		},

		/**
		 * Query whether the current window is currently fullscreen.
		 * @returns {Promise<boolean>}
		 */
		async isFullscreen() {
			return ipcRenderer.invoke('window-is-fullscreen');
		},

		/**
		 * Subscribe to fullscreen enter/leave transitions of the current window.
		 * @param {Function} callback (isFullscreen: boolean) => void
		 * @returns {Function} Unsubscribe function
		 */
		onFullscreenChange(callback) {
			const handler = (_event, isFullscreen) => callback(isFullscreen);
			ipcRenderer.on('window-fullscreen-changed', handler);
			return () => ipcRenderer.removeListener('window-fullscreen-changed', handler);
		}
	},
	backend: {
		/** The backend's base URL, or '' when the main process gave no port. */
		baseUrl: backendBaseUrl,

		/**
		 * Get the session token required by the backend's WebSocket endpoints.
		 * Supplied by the main process, which minted it and passed it to the
		 * backend on spawn; a file:// renderer cannot read the CORS-protected
		 * HTTP endpoint that serves the same value to browser clients.
		 * @returns {Promise<string>} The session token, or '' if unavailable.
		 */
		async sessionToken() {
			return ipcRenderer.invoke('backend-session-token');
		}
	},
	dialog: {
		/**
		 * Show an open-file dialog with the specified options.
		 * @param {Object} [options] Electron showOpenDialog options.
		 * @returns {Promise<string[]|null>} Resolves to file paths or null if cancelled.
		 */
		async openFile(options) {
			return ipcRenderer.invoke('dialog-open-file', options);
		},

		/**
		 * Show a save-file dialog with the specified options.
		 * @param {Object} [options] Electron showSaveDialog options.
		 * @returns {Promise<string|null>} Resolves to selected file path or null if cancelled.
		 */
		async saveFile(options) {
			return ipcRenderer.invoke('dialog-save-file', options);
		},

		/**
		 * Open an independent pop-up figure window for a Matplotlib plot.
		 * The main process opens only the backend's own `/figure/<number>` page,
		 * or a PNG file from the backend's scratch folder. It refuses anything
		 * else and resolves to null.
		 * @param {string|{plotPath?: string, interactiveUrl?: string, width?: number, height?: number}} target
		 *   Path to PNG figure, or interactive descriptor with the figure's size in pixels.
		 * @returns {Promise<{ windowId: number }|null>}
		 */
		async openFigureWindow(target) {
			return ipcRenderer.invoke('open-figure-window', target);
		}
	},
	terminal: {
		/**
		 * Execute Python script in supervised terminal environment.
		 * @param {string} code Python code snippet.
		 * @param {Object} [options] Execution options.
		 * @returns {Promise<Object>} Execution envelope with status, stdout, stderr, result, plots, workspace.
		 */
		async executeScript(code, options = {}) {
			return ipcRenderer.invoke('python-terminal-execute', { code, ...options });
		},

		/**
		 * Fetch current active workspace variable manifest.
		 * @returns {Promise<Array<Object>>}
		 */
		async getWorkspace() {
			return ipcRenderer.invoke('python-terminal-get-workspace');
		},

		/**
		 * Query completions for an input prefix.
		 * @param {string} text Prefix string.
		 * @returns {Promise<string[]>}
		 */
		async getCompletions(text) {
			return ipcRenderer.invoke('python-terminal-completions', { text });
		},

		/**
		 * Subscribe to streaming stdout/stderr chunks from execution.
		 * @param {Function} callback ({ stdout, stderr }) => void
		 * @returns {Function} Unsubscribe function
		 */
		onOutput(callback) {
			const handler = (_event, chunk) => callback(chunk);
			ipcRenderer.on('python-terminal-output', handler);
			return () => ipcRenderer.removeListener('python-terminal-output', handler);
		},

		/**
		 * Subscribe to figures/plots emitted by matplotlib.
		 * @param {Function} callback (plotPath: string) => void
		 * @returns {Function} Unsubscribe function
		 */
		onFigure(callback) {
			const handler = (_event, plotPath) => callback(plotPath);
			ipcRenderer.on('python-terminal-figure', handler);
			return () => ipcRenderer.removeListener('python-terminal-figure', handler);
		},

		/**
		 * Subscribe to workspace variable manifest updates.
		 * @param {Function} callback (workspace: Array<Object>) => void
		 * @returns {Function} Unsubscribe function
		 */
		onWorkspaceUpdated(callback) {
			const handler = (_event, workspace) => callback(workspace);
			ipcRenderer.on('python-terminal-workspace-updated', handler);
			return () => ipcRenderer.removeListener('python-terminal-workspace-updated', handler);
		}
	}
};

// Freeze surface to prevent tampering from renderer scripts.
Object.freeze(api);
Object.freeze(api.app);
Object.freeze(api.window);
Object.freeze(api.dialog);
Object.freeze(api.terminal);

contextBridge.exposeInMainWorld('astrometrics', api);
