/**
 * @fileoverview Tests for the idle timers of issue #246: the scan of the observatory computer
 * slows while it is offline, and the clocks and polls stop while their display or the window is
 * hidden or has nothing to update.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import React from 'react';
import {
  REMOTE_SCAN_INTERVAL_MS,
  REMOTE_SCAN_OFFLINE_INTERVAL_MS,
  remoteScanInterval,
} from '../common/queries/useRemoteTargetsQuery';
import { useGuidingRms } from '../statusHeader/hooks/useGuidingRms';
import { useTargetsBelowHorizon } from '../planetariumDisplay/hooks/useTargetsBelowHorizon';
import { useTimeController, HIDDEN_PLAY_STEP_MS } from '../planetariumDisplay/hooks/useTimeController';
import { usePollTick } from '../common/hooks/usePollTick';
import { DisplayActiveContext } from '../common/context/DisplayActiveContext';

/** Wraps children in a display that is shown or hidden according to `activeRef.value`. */
const displayWrapper = (activeRef: { value: boolean }) =>
  ({ children }: { children: React.ReactNode }) => (
    <DisplayActiveContext.Provider value={activeRef.value}>{children}</DisplayActiveContext.Provider>
  );

describe('remoteScanInterval', () => {
  /** A reachable or unknown answer keeps the normal pace. */
  it('scans every 30 seconds while the observatory computer answers', () => {
    expect(remoteScanInterval(undefined)).toBe(REMOTE_SCAN_INTERVAL_MS);
    expect(remoteScanInterval({ folders: ['M_31'], reachable: true })).toBe(REMOTE_SCAN_INTERVAL_MS);
    expect(remoteScanInterval({ folders: [] })).toBe(REMOTE_SCAN_INTERVAL_MS);
  });

  /** An unreachable answer slows the scan; the next reachable answer undoes it. */
  it('slows down only while the last answer said unreachable', () => {
    expect(remoteScanInterval({ folders: [], reachable: false })).toBe(REMOTE_SCAN_OFFLINE_INTERVAL_MS);
    expect(REMOTE_SCAN_OFFLINE_INTERVAL_MS).toBeGreaterThan(REMOTE_SCAN_INTERVAL_MS);
    expect(remoteScanInterval({ folders: ['M_31'], reachable: true })).toBe(REMOTE_SCAN_INTERVAL_MS);
  });
});

describe('idle timers with fake time', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-11T00:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  /** With a dash on screen there is nothing to expire, so no timer is set. */
  it('useGuidingRms sets no timer while there is no fresh sample', () => {
    const before = vi.getTimerCount();
    const { result } = renderHook(() => useGuidingRms([]));
    expect(result.current).toBeNull();
    expect(vi.getTimerCount()).toBe(before);
  });

  /** A fresh sample is shown, then turns into a dash when it goes stale. */
  it('useGuidingRms turns a stale sample into a dash', () => {
    const nowSeconds = Date.now() / 1000;
    const { result } = renderHook(() => useGuidingRms([{ rmsRa: 0.3, rmsDec: 0.4, time: nowSeconds }]));
    expect(result.current?.total).toBeCloseTo(0.5);
    act(() => { vi.advanceTimersByTime(65_000); });
    expect(result.current).toBeNull();
  });

  /** Live horizon checks stop in a hidden display and run once on its return. */
  it('useTargetsBelowHorizon pauses while the display is hidden', () => {
    const display = { value: false };
    const targets = [{ id: 'a', name: 'M 31', ra: 10, dec: 40 }] as never;
    const location = { latitude: 45, longitude: -111 } as never;
    const { result, rerender } = renderHook(
      () => useTargetsBelowHorizon(targets, location, true, null),
      { wrapper: displayWrapper(display) },
    );
    const first = result.current;
    act(() => { vi.advanceTimersByTime(180_000); });
    expect(result.current).toBe(first);

    display.value = true;
    rerender();
    expect(result.current).not.toBe(first);
  });

  /** Time playback steps slowly while the display is hidden but loses no time. */
  it('useTimeController steps once a second while hidden', () => {
    const display = { value: false };
    const { result } = renderHook(() => useTimeController(), { wrapper: displayWrapper(display) });
    act(() => { result.current.setIsTimePlaying(true); });
    const start = result.current.timeOffsetMinutes;
    act(() => { vi.advanceTimersByTime(HIDDEN_PLAY_STEP_MS * 3); });
    // Three steps, not thirty; the offset still moved by the elapsed real time.
    expect(result.current.timeOffsetMinutes).toBeGreaterThan(start);
  });

  /** A hidden window stops the shared poll tick, and showing it again ticks once. */
  it('usePollTick pauses while the window is hidden', () => {
    const { result } = renderHook(() => usePollTick(1000));
    act(() => { vi.advanceTimersByTime(2000); });
    expect(result.current).toBe(2);

    let state: DocumentVisibilityState = 'hidden';
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => state);
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    act(() => { vi.advanceTimersByTime(5000); });
    expect(result.current).toBe(2);

    state = 'visible';
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(result.current).toBe(3);
    vi.restoreAllMocks();
  });
});
