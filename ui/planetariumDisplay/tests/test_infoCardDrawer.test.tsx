/**
 * @file test_infoCardDrawer.test.tsx
 * @description The Planetarium card's Details drawer shows local times, and no loading bar stays for good.
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, renderHook } from '@testing-library/react';
import { LOADING_LIMIT_MS, useLoadingLimit } from '../hooks/useLoadingLimit';
import { nextLocalTime } from '../utils/cardFacts';

describe('Planetarium card', () => {
  afterEach(() => { vi.useRealTimers(); });

  it('takes a loading bar away after a while, and starts again for another object', () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ id }) => useLoadingLimit(id), { initialProps: { id: 'NGC 2403' } });
    expect(result.current).toBe(true);
    act(() => { vi.advanceTimersByTime(LOADING_LIMIT_MS); });
    expect(result.current).toBe(false);
    rerender({ id: 'M 81' });
    expect(result.current).toBe(true);
  });

  it('writes a UTC time of day as local clock time', () => {
    const now = new Date(Date.UTC(2026, 11, 25, 6, 0));
    const expected = new Date(Date.UTC(2026, 11, 25, 8, 44, 28))
      .toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    expect(nextLocalTime('08:44:28', now)).toBe(expected);
  });
});
