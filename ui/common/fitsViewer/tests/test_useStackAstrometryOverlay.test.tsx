/**
 * @fileoverview Tests for `useStackAstrometryOverlay`, the Astrometry switch logic that Image Processing and
 * the Image Viewer share: every named star is returned (those with photometry flagged), the count line is
 * written from the backend's counts, the first click on a stack with no names starts the job, and a stack
 * with no plate solution is a status. A viewer that draws the stack file asks for the stack's own pixels.
 */
import React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStackAstrometryOverlay } from '../hooks/useStackAstrometryOverlay';

const callBackendMock = vi.fn();
const NO_JOBS: never[] = [];
vi.mock('../../context/AstrometricsContext', () => ({ useAstrometrics: () => ({ activeJobs: NO_JOBS }) }));
vi.mock('../../services/backendApi', () => ({
  callBackend: async (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../services/imaging/stackReviewService', () => ({ fetchJob: async () => ({ id: 'j1', status: 'started' }) }));

const STARS = [
  { id: 'd0', name: 'V* XY Peg', x: 1, y: 1, library_id: 'Gaia DR3 1', has_photometry: true, match_kind: 'matched' as const },
  { id: 'd1', name: 'HD 214181', x: 2, y: 2, library_id: 'Gaia DR3 2', has_photometry: false, match_kind: 'matched' as const },
];
const NAMED = {
  running: false, job_id: null, progress: null, message: null, error: null,
  identification: { stars: STARS, named_count: 2, photometry_count: 1, notes: [] },
};
const NONE = { running: false, job_id: null, progress: null, message: null, error: null, identification: null };

/** Wraps a hook in a fresh query client. */
function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

describe('useStackAstrometryOverlay', () => {
  beforeEach(() => callBackendMock.mockReset());

  it('returns every named star, flagged when it has photometry, and the count line', async () => {
    callBackendMock.mockResolvedValue(NAMED);
    const { result } = renderHook(() => useStackAstrometryOverlay('M 81', '/stack.fits', true), { wrapper });
    await waitFor(() => expect(result.current.stars).toHaveLength(2));
    expect(result.current.stars.map((star) => star.has_photometry)).toEqual([true, false]);
    expect(result.current.countText).toBe('2 named stars, 1 with photometry');
    expect(result.current.isLoading).toBe(false);
    expect(callBackendMock).not.toHaveBeenCalledWith('astronomy:list', expect.anything());
  });

  it('reads nothing while the switch is off or no stack is shown', () => {
    const off = renderHook(() => useStackAstrometryOverlay('M 81', '/stack.fits', false), { wrapper });
    const noStack = renderHook(() => useStackAstrometryOverlay('M 81', null, true), { wrapper });
    expect(off.result.current.stars).toEqual([]);
    expect(noStack.result.current.stars).toEqual([]);
    expect(callBackendMock).not.toHaveBeenCalled();
  });

  it('starts the naming job on the first click when the stack has no names', async () => {
    callBackendMock.mockImplementation(async (method: string) => (
      method === 'analysis:identify_stack' ? { status: 'started', job_id: 'j1' } : NONE
    ));
    const { result, rerender } = renderHook(
      ({ enabled }) => useStackAstrometryOverlay('M 81', '/stack.fits', enabled),
      { wrapper, initialProps: { enabled: false } },
    );
    act(() => result.current.requestNames());
    rerender({ enabled: true });
    await waitFor(() => expect(callBackendMock).toHaveBeenCalledWith(
      'analysis:identify_stack', { target_id: 'M 81', stack_path: '/stack.fits' },
    ));
  });

  it('does not start a job when the stack already has names', async () => {
    callBackendMock.mockResolvedValue(NAMED);
    const { result, rerender } = renderHook(
      ({ enabled }) => useStackAstrometryOverlay('M 81', '/stack.fits', enabled),
      { wrapper, initialProps: { enabled: false } },
    );
    act(() => result.current.requestNames());
    rerender({ enabled: true });
    await waitFor(() => expect(result.current.stars).toHaveLength(2));
    expect(callBackendMock).not.toHaveBeenCalledWith('analysis:identify_stack', expect.anything());
  });

  it('asks for the stack pixels only when the viewer draws the stack file', async () => {
    callBackendMock.mockResolvedValue(NAMED);
    const picture = renderHook(() => useStackAstrometryOverlay('M 81', '/stack.fits', true), { wrapper });
    await waitFor(() => expect(picture.result.current.stars).toHaveLength(2));
    expect(callBackendMock).toHaveBeenLastCalledWith(
      'analysis:get_stack_identification', { target_id: 'M 81', stack_path: '/stack.fits' }
    );
    const stack = renderHook(() => useStackAstrometryOverlay('M 81', '/stack.fits', true, true), { wrapper });
    await waitFor(() => expect(stack.result.current.stars).toHaveLength(2));
    expect(callBackendMock).toHaveBeenLastCalledWith(
      'analysis:get_stack_identification', { target_id: 'M 81', stack_path: '/stack.fits', on_stack: true }
    );
  });

  it('reports a stack with no plate solution as a status and draws nothing', async () => {
    callBackendMock.mockResolvedValue({
      ...NONE,
      identification: { stars: [], named_count: 0, photometry_count: 0, notes: [], no_plate_solution: true },
    });
    const { result } = renderHook(() => useStackAstrometryOverlay('M 81', '/stack.fits', true), { wrapper });
    await waitFor(() => expect(result.current.noPlateSolution).toBe(true));
    expect(result.current.stars).toEqual([]);
    expect(result.current.reason).toMatch(/no plate solution/i);
  });
});
