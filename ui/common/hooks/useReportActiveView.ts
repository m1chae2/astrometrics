/**
 * @file useReportActiveView.ts
 * @description Tells the backend which view the main window shows, each time it changes: the view restored at
 * start-up, a fall-back chosen by the settings, and a switch by the user. The backend serves it back as the active
 * view (`get_selection()`). Extra windows must not report: they would overwrite the main window's view.
 */
import { useEffect, useRef } from 'react';
import { callBackend } from '../services/backendApi';

/**
 * Reports the view the main window shows, once per value.
 *
 * @param mode The view this window shows now.
 * @param isMainWindow True for the main window, false for an extra window (one with a `windowId` in its address).
 */
export function useReportActiveView(mode: string, isMainWindow: boolean): void {
  const lastReportedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!isMainWindow || mode === lastReportedRef.current) return;
    lastReportedRef.current = mode;
    // A quiet background send: a backend that is restarting is not an error to show.
    Promise.resolve(
      callBackend('handoff:update_state', { active_mode: mode, origin_device: 'desktop' }, { silent: true })
    ).catch(() => undefined);
  }, [mode, isMainWindow]);
}
