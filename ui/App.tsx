import React, { useState, useEffect, Suspense, Profiler, ProfilerOnRenderCallback, Activity } from 'react';
import { PanelErrorBoundary } from './common/components/PanelErrorBoundary';
import { callBackend } from './common/services/backendApi';
import { bumpCatalogVersion } from './common/utils/catalogVersionStore';
import { isAffectedByMeasurement, QualityMeasuredPayload } from './common/queries/qualityQueryKeys';
import { DISPLAYS, UI_EVENTS, type DisplayName } from './common/types/backendTypes';
import {
  OBSERVATIONS_QUERY_KEY,
  TONIGHT_PACKAGE_QUERY_KEY,
  SUGGESTION_REFRESH_NOTICE_QUERY_KEY,
  SuggestionRefreshCounts,
} from './common/queries/observationQueryKeys';
import { emergencyParkMount } from './common/services/telescope/emergencyPark';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StatusHeader } from './statusHeader/StatusHeader';
import { TitleBar } from './titleBar/TitleBar';
import { TargetProvider, DeferWhileHidden } from './common/context/TargetContext';
import { HandoffProvider } from './common/context/HandoffContext';
import { PlanningProvider } from './observationManager/context/PlanningContext';
import { PlanningTimeProvider } from './common/context/PlanningTimeContext';
import { CurrentTargetAnnouncer } from './common/components/CurrentTargetAnnouncer';
import { TargetReadPrefetcher } from './imageProcessingDisplay/hooks/useTargetReadPrefetch';
import { handleLibraryChanged, LibraryChangedPayload } from './common/utils/libraryChanged';
import { handlePlanChanged, PLAN_UPDATED_FROM_ANOTHER_WINDOW, PlanChangedPayload } from './common/utils/planChanged';
import { IngestionJobsProvider } from './common/context/IngestionJobsContext';
import { RemoteStatusProvider } from './common/context/RemoteStatusContext';
import { AstrometricsProvider, useAstrometrics } from './common/context/AstrometricsContext';
import { useDisplayShortcuts } from './common/hooks/useDisplayShortcuts';
import { SunQuestionDialog } from './common/components/SunQuestionDialog';
import { fallbackDisplayMode } from './common/constants/displayFlags';
import { useIsModeReady } from './common/utils/appBootReadiness';
import { useMountedModes } from './common/hooks/useMountedModes';
import { postHandoff } from './common/utils/displayHandoffStore';
import { postNavigateTarget } from './common/utils/navigateTarget';
import { useReportActiveView } from './common/hooks/useReportActiveView';
import { isLastFocusedWindow } from './common/utils/lastFocusedWindow';
import './App.css';

import { Skeleton } from './common/components/Skeleton';
// Single shared cache for all shared-resource queries (see ui/common/queries/),
// so multiple views requesting the same data (e.g. the target list) share one
// in-flight request and one cached result instead of each fetching independently.
/**
 * Builds the app's query client with its shared freshness rules.
 * Exported so tests can count requests under the same rules.
 *
 * @return A new query client.
 */
export const createAppQueryClient = (): QueryClient => new QueryClient({
  defaultOptions: {
    queries: {
      // Data read in the last 30 seconds counts as fresh, so coming back to a
      // display does not read it all again. Every action that changes data
      // invalidates the queries it affects, and polls use refetchInterval,
      // so a user's own change is never hidden by this.
      staleTime: 30_000,
      // Alt-tabbing back to the app does not refetch. Fresh data comes from
      // polls, socket events and invalidation.
      refetchOnWindowFocus: false,
    },
  },
});
const queryClient = createAppQueryClient();


// Lazy load main display components with named export handling.
const ImageViewerDisplay = React.lazy(() =>
  import('./imageViewerDisplay/ImageViewerDisplay').then((m) => ({ default: m.ImageViewerDisplay }))
);
const AstronomyManager = React.lazy(() =>
  import('./astronomyManager/AstronomyManager').then((m) => ({
    default: m.AstronomyManager,
  }))
);
const ImageProcessingDisplay = React.lazy(() =>
  import('./imageProcessingDisplay/ImageProcessingDisplay').then((m) => ({
    default: m.ImageProcessingDisplay,
  }))
);
const ObservatoryManager = React.lazy(() =>
  import('./observatoryManager/ObservatoryManager').then((m) => ({
    default: m.ObservatoryManager,
  }))
);
const ObservationManager = React.lazy(() =>
  import('./observationManager/ObservationManager').then((m) => ({
    default: m.ObservationManager,
  }))
);
const PlanetariumDisplay = React.lazy(() =>
  import('./planetariumDisplay/PlanetariumDisplay').then((m) => ({
    default: m.PlanetariumDisplay,
  }))
);

/**
 * Slowest render time (ms) that goes unreported. 50 ms is about three frames:
 * long enough to be felt as a stutter. The old limit of one frame (16 ms) printed
 * a console warning for most ordinary renders, which buried real problems and
 * looked like errors. Set `localStorage.profilerThresholdMs` (for example to
 * 16) to see more while hunting for slow components.
 */
const DEFAULT_PROFILER_THRESHOLD_MS = 50;

const profilerThresholdMs = (): number => {
  try {
    const stored = Number(window.localStorage.getItem('profilerThresholdMs'));
    return stored > 0 ? stored : DEFAULT_PROFILER_THRESHOLD_MS;
  } catch {
    return DEFAULT_PROFILER_THRESHOLD_MS;
  }
};

/**
 * Profiler callback — dev only. React strips onRender calls in production builds.
 * Logs any render slower than `profilerThresholdMs()` so slow components
 * are visible in the DevTools console.
 */
const onRenderProfile: ProfilerOnRenderCallback = (
  id, phase, actualDuration, baseDuration
) => {
  if (actualDuration > profilerThresholdMs()) {
    console.info(
      `[Profiler] %c${id}%c (${phase}) | actual: ${actualDuration.toFixed(1)}ms | base: ${baseDuration.toFixed(1)}ms`,
      'color: #f97316; font-weight: bold',
      'color: inherit'
    );
  }
};

// All mode panels, keyed by the `mode` value that makes them the active/visible
// one. Only mounted panels are drawn (see useMountedModes below): the main window
// mounts the shown one first and the rest when the browser is next idle; an extra
// window mounts only the ones it shows. Once mounted, a panel stays mounted and is
// hidden via CSS when inactive, so switching back to it doesn't lose its local
// state or refetch its data. Adding a future display here automatically gets this
// same mounting for free (also add its name to DISPLAYS in backend/public_interface.py).
const DISPLAY_COMPONENTS: Record<DisplayName, { id: string; Component: React.ComponentType }> = {
  'Image Viewer': { id: 'ImageViewerDisplay', Component: ImageViewerDisplay },
  'Astronomy Manager': { id: 'AstronomyManager', Component: AstronomyManager },
  'Planetarium': { id: 'PlanetariumDisplay', Component: PlanetariumDisplay },
  'Image Processing': { id: 'ImageProcessingDisplay', Component: ImageProcessingDisplay },
  'Observatory Manager': { id: 'ObservatoryManager', Component: ObservatoryManager },
  'Observation Manager': { id: 'ObservationManager', Component: ObservationManager },
};

/**
 * The displays in screen order, each with its component. The names come from the backend's list, and
 * `DISPLAY_COMPONENTS` is typed against it, so a display with no component, or a component with no
 * name, fails `npm run type-check`.
 */
const MODE_PANELS: { mode: DisplayName; id: string; Component: React.ComponentType }[] = DISPLAYS.map((mode) => ({
  mode,
  ...DISPLAY_COMPONENTS[mode],
}));

/** Every display, in screen order. One array for the app's lifetime, as useMountedModes needs. */
const ALL_MODE_NAMES: readonly string[] = MODE_PANELS.map((panel) => panel.mode);

/**
 * When another window asks this one to show something and names no display,
 * these actions go to the display shown here. (A target picked from the tray
 * menu opens in Image Processing.)
 */
const DEFAULT_DISPLAY_FOR_REMOTE_ACTION: Readonly<Record<string, string>> = {
  targetSelected: 'Image Processing',
};

/**
 * The displays that may be paused while hidden (wrapped in React's `Activity`).
 *
 * A paused display keeps its state, but React stops rendering it and runs the
 * cleanup of all its effects (timers, socket listeners, query subscriptions,
 * animation loops). When it is shown again the effects start over. A display is
 * safe to pause when (a) nothing sends it a window event while it is hidden
 * (requests go through the hand-off store, `displayHandoffStore.ts`, which keeps
 * them until the display runs), (b) no background job runs inside it (frame
 * downloads run in `IngestionJobsContext`), (c) it does not free things in an
 * effect cleanup that its state still uses (the Image Viewer's pictures live in
 * `targetImageCache.ts`), and (d) no effect throws away the user's state when it
 * starts again. Pausing also stops work nobody can see: the Planetarium's
 * drawing loop, the Observatory Manager's status polling, and the sky map's
 * arrow-key listeners.
 *
 * Image Processing is included. Its effects that cleared the selected frame, the
 * analysis result, the checked files and the log now run only when the target
 * really changes (`useOnValueChange`), and its reads run again when it is shown.
 */
export const PAUSABLE_MODES: ReadonlySet<string> = new Set<DisplayName>([
  'Image Viewer',
  'Astronomy Manager',
  'Planetarium',
  'Observatory Manager',
  'Observation Manager',
  'Image Processing',
]);

/**
 * Calls `onMounted` once the content beside it is on the page. Inside a display's
 * loading boundary it runs only after the display's code has loaded and the
 * display has been built, after the display's own start-up effects.
 *
 * @param props.onMounted Called when the content is on the page.
 * @return Nothing on screen.
 */
const ContentMountedSignal: React.FC<{ onMounted?: () => void }> = ({ onMounted }) => {
  useEffect(() => {
    onMounted?.();
  }, [onMounted]);
  return null;
};

/**
 * One display's slot in the app. Shows it, or hides it with CSS and (for the
 * displays in `PAUSABLE_MODES`) pauses it with `Activity`.
 *
 * A display is never paused before it has reported that its first data is
 * loaded. The startup splash screen waits for that report, and a paused
 * display does not run its effects, so pausing early would hang the splash.
 *
 * Each slot has its own loading boundary (`Suspense`), so a display whose code
 * is still loading never hides a display that is already on screen.
 *
 * @param props.panelMode The mode this slot belongs to.
 * @param props.activeMode The mode the user is looking at.
 * @param props.onContentMounted Called once the display is on the page (its code
 *     has loaded and it has been built).
 * @param props.children The display.
 */
export const ModePanel: React.FC<{
  panelMode: string;
  activeMode: string;
  onContentMounted?: () => void;
  children: React.ReactNode;
}> = ({
  panelMode,
  activeMode,
  onContentMounted,
  children,
}) => {
  const isActive = activeMode === panelMode;
  const hasLoaded = useIsModeReady(panelMode);
  const paused = PAUSABLE_MODES.has(panelMode) && !isActive && hasLoaded;
  return (
    <div className={isActive ? 'app__mode-panel--visible' : 'app__mode-panel--hidden'}>
      <Activity mode={paused ? 'hidden' : 'visible'}>
        <PanelErrorBoundary panelName={panelMode}>
          <Suspense fallback={<Skeleton variant="block" label="Loading this display" />}>
            <DeferWhileHidden active={isActive}>{children}</DeferWhileHidden>
            <ContentMountedSignal onMounted={onContentMounted} />
          </Suspense>
        </PanelErrorBoundary>
      </Activity>
    </div>
  );
};

/**
 * Internal layout wrapper that handles dynamic mode switching,
 * URL parameter parsing, and WebSocket action routing (e.g. forced navigation).
 *
 * Uses `useMountedModes` to mount the shown display first and the hidden ones
 * right after, keeping them mounted (but hidden) to preserve state during navigation.
 */
// Whether this window is an auxiliary/secondary display (opened via "Open in
// new window") rather than the main window. Read once at module scope since
// it's fixed for the lifetime of a given window (its URL query string never
// changes).
const isAuxWindow = (() => {
  try {
    return Boolean(new URLSearchParams(window.location.search).get('windowId'));
  } catch {
    return false;
  }
})();

const AppContent: React.FC = () => {
  const [mode, setMode] = useState<string>(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const urlMode = params.get('mode');
      if (urlMode) return urlMode;
      if (isAuxWindow) return 'Image Processing';
      return window.localStorage.getItem('appMode') || 'Image Viewer';
    } catch {
      return 'Image Viewer';
    }
  });

  // The main window tells the backend each view it shows (restored, fallen back to, or chosen); extra windows must not overwrite it.
  useReportActiveView(mode, !isAuxWindow);

  const { config } = useAstrometrics();
  useDisplayShortcuts(mode, config);
  // The display the person last opened on purpose. It stays shown even when Settings turns it off,
  // so a click that opens a star in the Astronomy Manager works. The saved settings never change.
  const [requestedMode, setRequestedMode] = useState<string | null>(null);
  const [planNotice, setPlanNotice] = useState<string>('');

  // Every mode that has been mounted (and thus stays mounted, hidden via CSS,
  // rather than remounting from scratch when revisited). The main window mounts
  // the shown mode first and every other mode when the browser is next idle,
  // still behind the splash screen (which waits for every mode to report its
  // data loaded — see ui/common/utils/appBootReadiness.ts), so the splash still
  // covers the whole app. Auxiliary windows only ever show one mode, so they
  // mount the rest only when opened.
  const { mountedModes, reportDisplayMounted } = useMountedModes(ALL_MODE_NAMES, mode, !isAuxWindow);

  useEffect(() => {
    if (!config || !config['Frontend']) return;
    const fallbackMode = fallbackDisplayMode(config, mode, requestedMode);
    if (!fallbackMode) return;

    console.log(`[App] Mode '${mode}' is disabled in settings. Falling back to '${fallbackMode}'.`);
    setMode(fallbackMode);
    try {
      window.localStorage.setItem('appMode', fallbackMode);
    } catch {
      // Ignore localStorage access failures (e.g. in private browsing)
    }
  }, [mode, config, requestedMode]);

  useEffect(() => {
    // Track the socket action handler so we can remove the exact same reference on cleanup.
    let removeSocketAction: (() => void) | null = null;
    // Set on cleanup. The socket module loads asynchronously, so a cleanup (React
    // StrictMode runs one right after mounting) can come before the handler is added;
    // without this flag that handler would never be removed and each event ran twice.
    let disposed = false;
    let planNoticeTimer: ReturnType<typeof setTimeout> | null = null;

    // 1. Initialize Remote Logging
    import('./common/utils/remoteLogger').then(({ setupGlobalErrorListener }) => {
      setupGlobalErrorListener();
    });

    /**
     * Opens the display a `ui:show` request names, and selects its target and star.
     *
     * @param payload The `navigate-mode` event (from `ui:show` or an astrometrics:// link): `mode`, and optionally `target`, `star` and `fov_deg`.
     */
    const showRequestedDisplay = (payload: any) => {
      if (payload.mode) {
        setMode(payload.mode);
        window.dispatchEvent(new CustomEvent('astrometrics:modeChange', { detail: payload.mode }));
      }
      // A target sent with the display is selected there, as a pick from
      // its list does (see navigateTarget.ts for what each display does).
      // The Planetarium also centers its map on it and zooms to `fov_deg`
      // when that is given. Displays with no target list ignore it.
      if (typeof payload.mode === 'string' && typeof payload.target === 'string') {
        const fovDeg = typeof payload.fov_deg === 'number' ? payload.fov_deg : undefined;
        postNavigateTarget(payload.mode, payload.target, fovDeg, typeof payload.star === 'string' ? payload.star : null);
      }
    };

    // 2. Initialize Socket Control
    import('./common/utils/socketClient').then(({ socketClient, rpcSocket }) => {
      if (disposed) return;
      socketClient.connect();
      // App requests use this socket once it is open; until then they go over HTTP.
      void rpcSocket.connect();

      const handleAction = (action: string, payload: any) => {
        if (action === UI_EVENTS['navigate-mode']) {
          // The backend sent this to every window; only the one the user used last acts on it.
          void isLastFocusedWindow().then((isTargetWindow) => {
            if (isTargetWindow) showRequestedDisplay(payload);
          });
        } else if (action === 'handoff') {
          // The shared target and planning time are adopted by HandoffProvider,
          // TargetProvider and PlanningTimeProvider from this same event. Nothing
          // else is needed here, and no window event is sent, so a received
          // target is never published back.
        } else if (action === 'log') {
          window.dispatchEvent(new CustomEvent('astrometrics:log', { detail: payload }));
        } else if (action === 'refresh') {
          window.location.reload();
        } else if (action === 'catalog:changed') {
          // The backend rescanned the stellar catalog (see StellarService's
          // dataset-version check) because a write happened somewhere --
          // refetch now; these catalog queries have no polling timer (see catalogQueryPolicy).
          queryClient.invalidateQueries({ queryKey: ['astronomyList'] });
          queryClient.invalidateQueries({ queryKey: ['astronomyCount'] });
          queryClient.invalidateQueries({ queryKey: ['targetDataAvailability'] });
          queryClient.invalidateQueries({ queryKey: ['planetariumCounts'] });
          queryClient.invalidateQueries({ queryKey: ['filteredStars'] });
          queryClient.invalidateQueries({ queryKey: ['galaxyTargets'] });
          queryClient.invalidateQueries({ queryKey: ['detectedFieldObjects'] });
          // The Planetarium's sky sources are kept outside the query cache; this makes it read them again.
          bumpCatalogVersion();
        } else if (action === UI_EVENTS['plan:changed']) {
          // A plan write happened (maybe in another window): read the plans again.
          void queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
          if (handlePlanChanged(queryClient, payload as PlanChangedPayload)) {
            setPlanNotice(PLAN_UPDATED_FROM_ANOTHER_WINDOW);
            if (planNoticeTimer) clearTimeout(planNoticeTimer);
            planNoticeTimer = setTimeout(() => setPlanNotice(''), 5000);
          }
        } else if (action === UI_EVENTS['observations:changed']) {
          // An observation was created, edited, deleted or planned: read the lists again.
          queryClient.invalidateQueries({ queryKey: OBSERVATIONS_QUERY_KEY });
          queryClient.invalidateQueries({ queryKey: TONIGHT_PACKAGE_QUERY_KEY });
          const changePayload = payload as ({ kind?: string } & SuggestionRefreshCounts) | undefined;
          if (changePayload?.kind === 'refreshed') {
            // The Observations panel shows "Suggestions updated: ..." from the newest refresh result.
            queryClient.setQueryData(SUGGESTION_REFRESH_NOTICE_QUERY_KEY, { ...changePayload, receivedAt: Date.now() });
          }
        } else if (action === UI_EVENTS['capture-window']) {
          // The backend asked for a picture of the main window (for the user
          // guides). Only the main desktop window answers; Electron checks the path.
          const isAuxWindow = Boolean(new URLSearchParams(window.location.search).get('windowId'));
          const filePath = (payload as { path?: string } | undefined)?.path;
          if (!isAuxWindow && filePath && window.astrometrics?.app?.captureWindow) {
            void window.astrometrics.app.captureWindow(filePath);
          }
        } else if (action === UI_EVENTS['library:changed']) {
          // A write through the backend: the screens showing that kind of data read it again.
          handleLibraryChanged(queryClient, payload as LibraryChangedPayload);
        } else if (action === UI_EVENTS['job:ended']) {
          // What the job wrote (stacks, star names, calibration) is new to every screen.
          handleLibraryChanged(queryClient, { domain: 'jobs' });
        } else if (action === UI_EVENTS['quality:measured']) {
          // A measurement job stored new quality rows (after a sync, an
          // ingestion, or when asked for): the stored quality queries for that
          // target or those nights read again, and so do queries that name
          // neither.
          queryClient.invalidateQueries({
            predicate: (query) => isAffectedByMeasurement(query.queryKey, payload as QualityMeasuredPayload),
          });
        }
      };

      socketClient.on('action', handleAction);
      removeSocketAction = () => socketClient.off('action', handleAction);
    });

    /** Handles custom mode change events. */
    const onModeChange = (e: Event): void => {
      const detail = (e as CustomEvent).detail;
      setMode(detail);
      setRequestedMode(detail);
      try {
        const isAuxWindow = Boolean(new URLSearchParams(window.location.search).get('windowId'));
        if (!isAuxWindow) {
          window.localStorage.setItem('appMode', detail);
        }
      } catch {
        // Ignore localStorage access failures
      }
    };
    window.addEventListener('astrometrics:modeChange', onModeChange);

    // Native OS Integration: Listen to mode switches from Ubuntu dock / Windows Jump List / Tray
    let removeNavMode: (() => void) | undefined;
    if (window.astrometrics?.app?.onNavigateMode) {
      removeNavMode = window.astrometrics.app.onNavigateMode((navMode) => {
        // A plain name opens that view; an object also selects a target in it.
        if (typeof navMode === 'string') showRequestedDisplay({ mode: navMode });
        else if (navMode) showRequestedDisplay(navMode);
      });
    }

    // Native OS Integration: Listen to remote actions routed from other windows
    let removeRemoteAction: (() => void) | undefined;
    if (window.astrometrics?.app?.onRemoteAction) {
      removeRemoteAction = window.astrometrics.app.onRemoteAction((data: any) => {
        const { action, payload, intent } = data || {};
        // Another window asked this one to show something. It goes through the
        // hand-off store like a local request, so a hidden display gets it too.
        const display: string | undefined =
          intent?.targetDisplay ?? (action ? DEFAULT_DISPLAY_FOR_REMOTE_ACTION[action] : undefined);
        if (action && display) {
          postHandoff(display, action, payload ?? intent?.payload, { element: intent?.targetElement });
        }
      });
    }

    // Native OS Integration: Emergency park telescope command from tray
    const onEmergencyPark = (): void => {
      void emergencyParkMount();
    };
    window.addEventListener('emergency-park-mount', onEmergencyPark);

    return () => {
      disposed = true;
      if (planNoticeTimer) clearTimeout(planNoticeTimer);
      removeSocketAction?.();
      removeNavMode?.();
      removeRemoteAction?.();
      window.removeEventListener('astrometrics:modeChange', onModeChange);
      window.removeEventListener('emergency-park-mount', onEmergencyPark);
    };
  }, []);

  // Update dynamic tray menu and report active mode to Electron main process
  useEffect(() => {
    if (window.astrometrics?.app?.updateTrayStatus) {
      window.astrometrics.app.updateTrayStatus({ activeMode: mode });
    }
    if (window.astrometrics?.app?.reportWindowMode) {
      window.astrometrics.app.reportWindowMode(mode);
    }
  }, [mode]);

  return (
    <div className="app">
      <TitleBar />
      <CurrentTargetAnnouncer />
      {/* Once start-up is over, reads the selected target's slow Image Processing data while the
          browser is idle, so the first visit to that display shows it at once. */}
      <TargetReadPrefetcher />
      <div
        aria-live="polite"
        role="status"
        data-testid="plan-notice"
        style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap' }}
      >
        {planNotice}
      </div>
      <>
        <Profiler id="StatusHeader" onRender={onRenderProfile}>
          <StatusHeader />
        </Profiler>
        <div className="app__content">
          {MODE_PANELS.filter(({ mode: panelMode }) => mountedModes.has(panelMode)).map(
            ({ mode: panelMode, id, Component }) => (
              <ModePanel key={id} panelMode={panelMode} activeMode={mode} onContentMounted={reportDisplayMounted}>
                <Profiler id={id} onRender={onRenderProfile}>
                  <Component />
                </Profiler>
              </ModePanel>
            )
          )}
        </div>
      </>
    </div>
  );
};

/**
 * Main Application component.
 * Manages the current application mode and orchestrates the top-level layout.
 */
export const App: React.FC = () => {
  return (
    <QueryClientProvider client={queryClient}>
      <AstrometricsProvider>
        <RemoteStatusProvider>
          <HandoffProvider>
            <TargetProvider>
              <IngestionJobsProvider>
                <PlanningTimeProvider>
                  <PlanningProvider>
                    <AppContent />
                  </PlanningProvider>
                </PlanningTimeProvider>
              </IngestionJobsProvider>
            </TargetProvider>
          </HandoffProvider>
        </RemoteStatusProvider>
        <SunQuestionDialog />
      </AstrometricsProvider>
    </QueryClientProvider>
  );
};

export default App;
