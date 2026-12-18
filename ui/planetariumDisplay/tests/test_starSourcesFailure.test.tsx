/**
 * @fileoverview Tests that a failed request for library stars is visible: it is logged, the last good
 * stars stay, a chip says so, and the next change of view asks again.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, render, screen, waitFor } from '@testing-library/react';

const callBackend = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackend(...args) }));
vi.mock('../../common/utils/catalogVersionStore', () => ({ useCatalogVersion: () => 0 }));
vi.mock('../hooks/useOnlineCatalogSources', () => ({ LOCAL_CATALOG_QUERY_DEBOUNCE_MS: 0 }));

import { usePlanetariumSources } from '../hooks/usePlanetariumSources';
import { StarSourcesStatus } from '../components/StarSourcesStatus';

const star = { id: 'S1', name: 'Vega', type: 'star', ra: 1, dec: 2 };

describe('library star requests that fail', () => {
  afterEach(() => {
    callBackend.mockReset();
    vi.restoreAllMocks();
  });

  it('log the reason, keep the last stars and ask again on the next view', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    callBackend.mockResolvedValueOnce([star]).mockRejectedValueOnce(new Error('timed out'));
    const { result, rerender } = renderHook(({ ra }) => usePlanetariumSources(ra, 0, 1, 6, true), {
      initialProps: { ra: 10 },
    });
    await waitFor(() => expect(result.current.sources).toHaveLength(1));

    rerender({ ra: 200 });
    await waitFor(() => expect(result.current.error).toBe('timed out'));
    expect(result.current.sources).toHaveLength(1);
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('planetarium:get_sources failed: timed out'));

    callBackend.mockResolvedValueOnce([star, { ...star, id: 'S2' }]);
    await act(async () => rerender({ ra: 201 }));
    await waitFor(() => expect(result.current.sources).toHaveLength(2));
    expect(result.current.error).toBeNull();
  });

  it('show a chip only while the request has failed', () => {
    const { rerender } = render(<StarSourcesStatus error={null} />);
    expect(screen.queryByText('Stars not updated')).toBeNull();
    rerender(<StarSourcesStatus error="timed out" />);
    expect(screen.getByText('Stars not updated')).toBeTruthy();
  });
});
