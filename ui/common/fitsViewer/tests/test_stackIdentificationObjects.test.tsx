/**
 * @fileoverview Tests that the objects (galaxies, nebulae, groups) of a stack's star names reach the
 * `useStackIdentification` hook typed, and that an older stack or an overlay that is off gives an empty list.
 */
import React from 'react';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AstrometryOverlayObject, StackIdentificationState } from '../../services/astronomyService';

const fetchStackIdentification = vi.fn();
const NO_JOBS: never[] = [];
vi.mock('../../context/AstrometricsContext', () => ({ useAstrometrics: () => ({ activeJobs: NO_JOBS }) }));
vi.mock('../../services/astronomyService', () => ({
  fetchStackIdentification: (...args: unknown[]) => fetchStackIdentification(...args),
  startStackIdentification: vi.fn(),
}));
vi.mock('../hooks/useJobEndWatcher', () => ({ useJobEndWatcher: vi.fn() }));
vi.mock('../../utils/reportError', () => ({ reportError: vi.fn() }));

import { useStackIdentification } from '../hooks/useStackIdentification';

const OBJECT: AstrometryOverlayObject = {
  name: 'NGC 7331', simbad_id: 'NGC  7331', kind: 'galaxy', x: 44, y: 36, major_axis_px: 30, minor_axis_px: 12,
  angle_deg: 25, ra_deg: 339.27, dec_deg: 34.41, major_axis_arcmin: 10.5, minor_axis_arcmin: 3.7,
  shape_assumed: false, members: [], reference_width: 70, reference_height: 60,
};

/** Builds the backend's answer with the given identification. */
function answer(identification: StackIdentificationState['identification']): StackIdentificationState {
  return { running: false, job_id: null, progress: null, message: null, error: null, identification };
}

/** Renders the hook inside a fresh query client. */
function renderIdentification(enabled: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    React.createElement(QueryClientProvider, { client }, children);
  return renderHook(() => useStackIdentification('NGC 7331', '/lib/stack.fits', enabled), { wrapper });
}

describe('useStackIdentification objects', () => {
  beforeEach(() => fetchStackIdentification.mockReset());

  it('gives the objects of the answer', async () => {
    fetchStackIdentification.mockResolvedValue(
      answer({ stars: [], named_count: 0, photometry_count: 0, objects: [OBJECT] }));
    const { result } = renderIdentification(true);
    await waitFor(() => expect(result.current.isLoaded).toBe(true));
    expect(result.current.objects).toEqual([OBJECT]);
  });

  it('gives an empty list for an older stack and while the overlay is off', async () => {
    fetchStackIdentification.mockResolvedValue(answer({ stars: [], named_count: 0, photometry_count: 0 }));
    const { result } = renderIdentification(true);
    await waitFor(() => expect(result.current.isLoaded).toBe(true));
    expect(result.current.objects).toEqual([]);
    expect(renderIdentification(false).result.current.objects).toEqual([]);
  });
});
