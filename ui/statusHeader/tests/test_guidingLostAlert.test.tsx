/**
 * @fileoverview Tests that the status header announces the backend's alerts: once per alert, with a
 * desktop notification, not again after a reload of the window, and not during start-up.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import type { SystemAlert } from '../../common/types/backendTypes';

const emitToast = vi.fn();
let appReady = true;
let alerts: SystemAlert[] = [];
/** One object for every draw, as the context gives it; a new one each time would redraw the hook for ever. */
const telescope = { connectionStatus: 'Connected' };

vi.mock('../../common/utils/emitToast', () => ({ emitToast: (...args: unknown[]) => emitToast(...args) }));
vi.mock('../../common/utils/appBootReadiness', () => ({
  isAppReady: () => appReady,
  useIsAppReady: () => appReady,
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ telescope, alerts, connected: true }),
}));

import { useStatusData } from '../hooks/useStatusData';

/** A "Guiding lost" alert with the given id. */
function lost(id: string): SystemAlert {
  return { id, kind: 'guiding_lost', message: 'Guiding lost. Check the guide star and the guider.', since: '2026-12-24T03:00:00+00:00' };
}

describe('backend alerts', () => {
  beforeEach(() => {
    emitToast.mockReset();
    window.sessionStorage.clear();
    appReady = true;
    alerts = [];
  });

  /** A new alert is a warning that also asks for a desktop notification, and it is told once. */
  it('announces a new alert once, with a notification', () => {
    const { rerender } = renderHook(() => useStatusData());
    expect(emitToast).not.toHaveBeenCalled();
    alerts = [lost('a')];
    rerender();
    alerts = [lost('a')];
    rerender();
    expect(emitToast.mock.calls).toEqual([
      ['Guiding lost. Check the guide star and the guider.', 'warning', 'guiding', { notify: true, tag: 'a' }],
    ]);
  });

  /** Alerts of different kinds raised together are each told, in their own words and notification. */
  it('announces two alerts at the same time', () => {
    const filter = { ...lost('f'), kind: 'wrong_filter', message: 'The wrong filter is in place.' };
    alerts = [lost('a'), filter];
    renderHook(() => useStatusData());
    expect(emitToast.mock.calls).toEqual([
      ['Guiding lost. Check the guide star and the guider.', 'warning', 'guiding', { notify: true, tag: 'a' }],
      ['The wrong filter is in place.', 'warning', 'filter', { notify: true, tag: 'f', silent: true }],
    ]);
  });

  /** A device that dropped out stays on screen and is sent to the desktop, without a sound. */
  it('announces a disconnected device with a notification', () => {
    const words = 'The focuser is disconnected. Check its cable, then connect it in the Observatory Manager.';
    alerts = [{ ...lost('device_lost:ZWO EAF:1'), kind: 'device_lost', message: words }];
    renderHook(() => useStatusData());
    expect(emitToast.mock.calls).toEqual([
      [words, 'warning', 'observatory', { notify: true, tag: 'device_lost:ZWO EAF:1', silent: true }],
    ]);
  });

  /** A second loss has its own id and is told again. */
  it('announces the next alert', () => {
    alerts = [lost('a')];
    const { rerender } = renderHook(() => useStatusData());
    alerts = [];
    rerender();
    alerts = [lost('b')];
    rerender();
    expect(emitToast).toHaveBeenCalledTimes(2);
  });

  /** A window that was reloaded, or connected again, does not repeat what it already told. */
  it('does not announce the same alert again after a reload', () => {
    alerts = [lost('a')];
    renderHook(() => useStatusData()).unmount();
    renderHook(() => useStatusData());
    expect(emitToast).toHaveBeenCalledTimes(1);
  });

  /** An alert raised during start-up is told only once the app is ready. */
  it('stays quiet until the app is ready', () => {
    appReady = false;
    alerts = [lost('a')];
    const { rerender } = renderHook(() => useStatusData());
    expect(emitToast).not.toHaveBeenCalled();
    appReady = true;
    rerender();
    expect(emitToast).toHaveBeenCalledTimes(1);
  });
});
