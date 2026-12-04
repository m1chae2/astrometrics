/**
 * @file test_colorViewKept.test.tsx
 * @description Checks that switching the Image Viewer from color to black and white and back keeps
 * the viewer mounted with a picture at every step. The viewer keeps its zoom and position only
 * while it always has a picture to draw; one empty step takes it apart and the next picture fits.
 */

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const COLOR_PATH = '/stacks/M 27/M_27_L_Stacked_color_preview.fits';
const fetchColorPreviewPictureMock = vi.fn(async () => new Blob(['c'], { type: 'application/fits' }));
vi.mock('../../common/services/imaging/imageService', () => ({
  fetchColorPreviewPath: vi.fn(async () => COLOR_PATH),
  fetchColorPreviewPicture: (...args: unknown[]) => (fetchColorPreviewPictureMock as (...a: unknown[]) => Promise<Blob>)(...args),
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn(async () => null) }));
vi.mock('../../common/context/AstrometricsContext', () => ({
  useAstrometrics: () => ({ connected: true, activeJobs: [] }),
}));
vi.mock('../../common/utils/appBootReadiness', () => ({ useReportModeReady: () => undefined }));
vi.mock('../../common/context/TargetContext', () => ({
  useTargetContext: () => ({
    selectedTarget: 'M 27', pendingTarget: '', setPendingTarget: () => undefined,
    setSelectedTarget: () => undefined, reloadKey: 0, forceReload: () => undefined,
    commonName: '', catalogId: '', setCatalogId: () => undefined, setCommonName: () => undefined,
  }),
}));
vi.mock('../../common/context/RemoteStatusContext', () => ({ useRemoteStatusContext: () => ({ remoteTargets: new Set() }) }));
vi.mock('../../common/hooks/useTargetListLogic', () => ({
  useTargetListLogic: () => ({
    items: [{ id: 'M 27', value: 'M 27', label: 'M 27' }],
    filterPanel: {}, filterText: '', setFilterText: () => undefined, highlightedIds: new Set(), isLoading: false,
  }),
}));
vi.mock('../../common/radioList/TargetListFilterPanel', () => ({ TargetListFilterPanel: () => null }));
const monoBlob = new Blob(['m']);
vi.mock('../hooks/useTargetImage', () => ({
  useTargetImage: () => ({ imageUrl: 'blob:mono', imageBlob: monoBlob, previewBlob: null, loading: false, error: null }),
}));
vi.mock('../hooks/useNeighborPrefetch', () => ({ useNeighborPrefetch: () => undefined }));

/** What the viewer was given at each draw: its picture, or null when it had none. */
const drawn: Array<string | null> = [];
vi.mock('../targetViewerManager/TargetViewerManager', () => ({
  TargetViewerManager: (props: { imageUrl?: string | null; imageBlob?: Blob | null; previewBlob?: Blob | null; onPictureChoiceChange?: (c: 'mono' | 'color') => void }) => {
    drawn.push(props.imageUrl ?? (props.imageBlob || props.previewBlob ? 'blob' : null));
    return (
      <div>
        <span data-testid="shown">{props.imageUrl ?? 'none'}</span>
        <button onClick={() => props.onPictureChoiceChange?.('mono')}>mono</button>
        <button onClick={() => props.onPictureChoiceChange?.('color')}>color</button>
      </div>
    );
  },
}));
vi.mock('../citedFrames/CitedFramesPanel', () => ({ CitedFramesPanel: () => null }));
vi.mock('../targetDetailsManager/TargetDetailsManager', () => ({ TargetDetailsManager: () => null }));

import { ImageViewerDisplay } from '../ImageViewerDisplay';
import { clearTargetImageCache } from '../hooks/targetImageCache';

describe('Image Viewer keeps its view across the picture switch', () => {
  afterEach(() => {
    cleanup();
    clearTargetImageCache();
  });

  /** Color, then black and white, then color again: the viewer never gets an empty picture. */
  it('always gives the viewer a picture when switching color, black and white, color', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:color');
    URL.revokeObjectURL = vi.fn();
    localStorage.clear();
    render(<ImageViewerDisplay />);
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe('blob:color'));
    fireEvent.click(screen.getByText('mono'));
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe('blob:mono'));
    // From here on, every draw must hold the kept color picture. Not one may show the black-and-white
    // picture standing in, because that frame is where the old hook lost the view.
    const drawsBeforeSwitchBack = drawn.length;
    fireEvent.click(screen.getByText('color'));
    await waitFor(() => expect(screen.getByTestId('shown').textContent).toBe('blob:color'));
    const afterSwitchBack = drawn.slice(drawsBeforeSwitchBack);
    expect(afterSwitchBack.length).toBeGreaterThan(0);
    expect(afterSwitchBack.every((picture) => picture === 'blob:color')).toBe(true);
    expect(drawn).not.toContain(null);
    // The color picture was read once; the way back uses the kept one.
    expect(fetchColorPreviewPictureMock).toHaveBeenCalledTimes(1);
  });
});
