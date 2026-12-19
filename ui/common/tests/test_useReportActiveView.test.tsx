/**
 * @file test_useReportActiveView.test.tsx
 * @description Checks that the main window reports its view to the backend each time it changes, never twice for
 * the same value, that an extra window reports nothing, and that a failed send shows nothing.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));

import { useReportActiveView } from '../hooks/useReportActiveView';

/** The `active_mode` values sent so far, in order. */
function sentViews(): unknown[] {
  return callBackendMock.mock.calls.map(([, params]) => (params as { active_mode: string }).active_mode);
}

describe('useReportActiveView', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
    callBackendMock.mockResolvedValue({});
  });

  /** The first view is sent in the form the backend takes, quietly. */
  it('reports the first view', () => {
    renderHook(() => useReportActiveView('Planetarium', true));
    expect(callBackendMock).toHaveBeenCalledWith(
      'handoff:update_state',
      { active_mode: 'Planetarium', origin_device: 'desktop' },
      { silent: true }
    );
  });

  /** A change is reported, and the same value is not reported twice. */
  it('reports each change once', () => {
    const { rerender } = renderHook(({ mode }) => useReportActiveView(mode, true), {
      initialProps: { mode: 'Planetarium' },
    });
    rerender({ mode: 'Planetarium' });
    rerender({ mode: 'Image Processing' });
    rerender({ mode: 'Image Processing' });
    expect(sentViews()).toEqual(['Planetarium', 'Image Processing']);
  });

  /** An extra window never overwrites the main window's view. */
  it('reports nothing from an extra window', () => {
    const { rerender } = renderHook(({ mode }) => useReportActiveView(mode, false), {
      initialProps: { mode: 'Image Processing' },
    });
    rerender({ mode: 'Planetarium' });
    expect(callBackendMock).not.toHaveBeenCalled();
  });

  /** A failed send is quiet. */
  it('ignores a failed send', async () => {
    callBackendMock.mockRejectedValue(new Error('down'));
    renderHook(() => useReportActiveView('Planetarium', true));
    await Promise.resolve();
    expect(callBackendMock).toHaveBeenCalledTimes(1);
  });
});
