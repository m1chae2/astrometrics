/**
 * @file test_astrometrySwitch.test.tsx
 * @description Tests the Image Viewer's Astrometry switch (it replaces Detections): disabled with a reason for a
 * target with no imaging stack; on, it hands every named star of the stack to the viewer (stars with
 * photometry flagged) and the count line shows in its tooltip; a click on a star opens it in the Astronomy
 * Manager; the labels are hidden while a single opened frame is shown; a stack with no plate solution is a
 * status chip, not an error.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', () => ({ callBackend: (...args: unknown[]) => callBackendMock(...args) }));
vi.mock('../../common/services/imaging/stackReviewService', () => ({ fetchJob: async () => ({ id: 'j1', status: 'started' }) }));
vi.mock('../../common/services/imaging/measurementPath', () => ({ resolveProcessedImagePath: vi.fn() }));
vi.mock('../../common/components/SwitchDisplayButton', () => ({ SwitchDisplayButton: () => null }));
const navigateMock = vi.fn(async (..._args: unknown[]) => ({ handledRemotely: true }));
vi.mock('../../common/utils/displayCoordinator', () => ({ navigateToElement: (...args: unknown[]) => navigateMock(...args) }));
/** The props the viewer was last given. */
let viewerProps: Record<string, unknown> = {};
vi.mock('../../common/fitsViewer/FitsViewerManager', () => ({
  FitsViewerManager: React.forwardRef((props: Record<string, unknown>, _ref: React.Ref<unknown>) => { viewerProps = props; return <div data-testid="viewer" />; }),
}));

import { TargetViewerManager } from '../targetViewerManager/TargetViewerManager';
import { NO_STACK_TOOLTIP } from '../../common/fitsViewer/AstrometryToggle';
import type { AstrometryOverlayStar } from '../../common/services/astronomyService';

const STARS = [
  { id: 'd0', name: 'V* XY Peg', x: 1, y: 1, libraryId: 'Gaia DR3 1', hasPhotometry: true, matchKind: 'matched' },
  { id: 'd1', name: 'HD 214181', x: 2, y: 2, libraryId: 'Gaia DR3 2', hasPhotometry: false, matchKind: 'matched' },
];
const NAMED = {
  running: false, jobId: null, progress: null, message: null, error: null,
  identification: { stars: STARS, namedCount: 2, photometryCount: 1, notes: [] },
};

/** Draws the manager with a fresh query cache. */
function renderManager(props: Partial<React.ComponentProps<typeof TargetViewerManager>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TargetViewerManager selectedTarget="M 81" stackPath="/stack/M81.fits" {...props} />
    </QueryClientProvider>
  );
}

describe('Image Viewer Astrometry switch', () => {
  beforeEach(() => {
    callBackendMock.mockReset();
    navigateMock.mockClear();
    viewerProps = {};
    callBackendMock.mockResolvedValue(NAMED);
  });
  afterEach(cleanup);

  it('replaces the Detections switch', () => {
    renderManager();
    expect(screen.queryByRole('button', { name: 'Detections' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Astrometry' })).toBeTruthy();
    expect(viewerProps.showDetections).toBeUndefined();
  });

  it('is disabled with a reason for a target with no imaging stack', () => {
    renderManager({ stackPath: null });
    const toggle = screen.getByRole('button', { name: 'Astrometry' }) as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(toggle.title).toBe(NO_STACK_TOOLTIP);
    expect(callBackendMock).not.toHaveBeenCalled();
  });

  it('draws every named star, flags the ones with photometry, and says the counts', async () => {
    renderManager();
    expect(callBackendMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Astrometry' }));
    await waitFor(() => expect((viewerProps.overlayStars as unknown[] | undefined)?.length).toBe(2));
    expect(viewerProps.showOverlay).toBe(true);
    expect((viewerProps.overlayStars as AstrometryOverlayStar[]).map((star) => star.hasPhotometry)).toEqual([true, false]);
    await waitFor(() => expect((screen.getByRole('button', { name: 'Astrometry' }) as HTMLButtonElement).title)
      .toContain('2 named stars, 1 with photometry'));
    expect(callBackendMock).toHaveBeenCalledWith(
      'analysis:get_stack_identification', { target_id: 'M 81', stack_path: '/stack/M81.fits' },
    );
  });

  it('opens a clicked star in the Astronomy Manager', async () => {
    renderManager();
    fireEvent.click(screen.getByRole('button', { name: 'Astrometry' }));
    await waitFor(() => expect((viewerProps.overlayStars as unknown[] | undefined)?.length).toBe(2));
    (viewerProps.onStarClick as (star: AstrometryOverlayStar) => void)((viewerProps.overlayStars as AstrometryOverlayStar[])[1]);
    expect(navigateMock).toHaveBeenCalledWith(expect.objectContaining({
      targetDisplay: 'Astronomy Manager', action: 'astronomySelectStar',
      payload: { starId: 'Gaia DR3 2', targetId: 'M 81' },
    }));
  });

  it('hides the labels while a single opened frame is shown, and brings them back', async () => {
    const view = renderManager();
    fireEvent.click(screen.getByRole('button', { name: 'Astrometry' }));
    await waitFor(() => expect(viewerProps.showOverlay).toBe(true));
    const client = new QueryClient();
    view.rerender(
      <QueryClientProvider client={client}>
        <TargetViewerManager selectedTarget="M 81" stackPath="/stack/M81.fits" singleFrameShown />
      </QueryClientProvider>
    );
    expect(viewerProps.showOverlay).toBe(false);
    expect(viewerProps.overlayStars).toBeUndefined();
    view.rerender(
      <QueryClientProvider client={client}>
        <TargetViewerManager selectedTarget="M 81" stackPath="/stack/M81.fits" />
      </QueryClientProvider>
    );
    await waitFor(() => expect(viewerProps.showOverlay).toBe(true));
  });

  it('shows a stack with no plate solution as a status chip and draws nothing', async () => {
    callBackendMock.mockResolvedValue({ ...NAMED, identification: null, error: 'This stack has no plate solution' });
    renderManager();
    fireEvent.click(screen.getByRole('button', { name: 'Astrometry' }));
    await screen.findByText('No plate solution');
    expect(viewerProps.overlayStars).toEqual([]);
  });
});
