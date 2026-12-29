/**
 * @file test_reloadAfterTargetUpdate.test.tsx
 * @description Checks that the open star is read again in the background when its target is
 * updated (for example after an analysis job ends), that other targets are ignored, and that
 * a display paused during an update reads the star again once when it runs again.
 */

import { Activity } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, waitFor } from '@testing-library/react';
import { emit } from '../../common/utils/eventBus';

const fetchAstronomyData = vi.fn();
vi.mock('../../common/services/astronomyService', () => ({
  fetchAstronomyData: (...args: unknown[]) => fetchAstronomyData(...args),
}));

import { useSpectrumData } from '../hooks/useSpectrumData';

/** A star record of a target, with a marker for which read it came from. */
const starRecord = (version: number) => ({
  id: 'HD 174638',
  target_ids: ['M 57'],
  plot_data: { wavelengths: [1, 2], intensities: [version, version] },
});

describe('useSpectrumData reload on targetsUpdated', () => {
  beforeEach(() => {
    fetchAstronomyData.mockReset();
    let reads = 0;
    fetchAstronomyData.mockImplementation(async () => starRecord(++reads));
  });

  /** Opens the star and waits for its first record. */
  const openStar = async () => {
    const hook = renderHook(() => useSpectrumData('HD 174638'));
    await waitFor(() => expect(hook.result.current.astronomyData?.spectrumFlux[0]).toBe(1));
    return hook;
  };

  it('reads the open star again when its target is updated', async () => {
    const hook = await openStar();
    act(() => emit('targetsUpdated', { id: 'M 57' }));
    await waitFor(() => expect(hook.result.current.astronomyData?.spectrumFlux[0]).toBe(2));
    expect(hook.result.current.loading).toBe(false);
  });

  it('ignores an update of another target', async () => {
    const hook = await openStar();
    act(() => emit('targetsUpdated', { id: 'M 81' }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fetchAstronomyData).toHaveBeenCalledTimes(1);
    expect(hook.result.current.astronomyData?.spectrumFlux[0]).toBe(1);
  });

  it('reads the star once when it runs again after an update it missed', async () => {
    let shown = '';
    /** Shows the open star and what it reads. */
    const Probe = () => {
      const { astronomyData } = useSpectrumData('HD 174638');
      shown = String(astronomyData?.spectrumFlux[0] ?? '');
      return null;
    };
    /** Wraps the probe in an Activity that is visible or hidden. */
    const Wrapper = ({ mode }: { mode: 'visible' | 'hidden' }) => (
      <Activity mode={mode}>
        <Probe />
      </Activity>
    );
    const view = render(<Wrapper mode="visible" />);
    await waitFor(() => expect(shown).toBe('1'));
    view.rerender(<Wrapper mode="hidden" />);
    // The display is paused: no listener hears this.
    emit('targetsUpdated', { id: 'M 57' });
    expect(fetchAstronomyData).toHaveBeenCalledTimes(1);
    view.rerender(<Wrapper mode="visible" />);
    await waitFor(() => expect(fetchAstronomyData).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(shown).toBe('2'));
    expect(fetchAstronomyData).toHaveBeenCalledTimes(2);
  });
});
