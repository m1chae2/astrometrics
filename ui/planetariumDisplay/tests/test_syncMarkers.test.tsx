/**
 * @file test_syncMarkers.test.tsx
 * @description Tests that the sky map draws no tracking overlay (no labels, boxes or path over the
 * sky), draws the Sync markers only when they are chosen under Layers, and offers no tracking
 * risk heatmap.
 */

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen } from '@testing-library/react';

vi.mock('../../common/components/PlanningTimeIndicator', () => ({ PlanningTimeIndicator: () => null }));

import { PlanetariumToolbar } from '../components/PlanetariumToolbar';
import { AlignmentOverlay } from '../layers/AlignmentOverlay';
import type { ProjectionContext } from '../layers/overlayTypes';
import { DEFAULT_OVERLAY_TOGGLES } from '../hooks/useOverlayToggles';
import { findNearestSource } from '../utils/hitTesting';
import type { PlacedAlignment } from '../../common/types/planetariumTypes';

/** Two tracked targets of one night: what the old overlay boxed, labeled and joined with a line. */
const night = [
  { id: 'a', target_name: 'M 31', mean_ra_deg: 10, mean_dec_deg: 41, frame_count: 1190, initial_error_arcsec: 10,
    rms_total_arcsec: 1.4, elapsed_s: 3600, time_series: [] },
  { id: 'b', target_name: 'M 81', mean_ra_deg: 20, mean_dec_deg: 45, frame_count: 1, initial_error_arcsec: 20,
    rms_total_arcsec: 0, elapsed_s: 0, time_series: [] },
] as unknown as PlacedAlignment[];

/** A canvas that records what was drawn on it. */
function canvas() {
  return {
    save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(), closePath: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(),
    arc: vi.fn(), rect: vi.fn(), roundRect: vi.fn(), stroke: vi.fn(), fill: vi.fn(), fillText: vi.fn(),
    setLineDash: vi.fn(), measureText: vi.fn(() => ({ width: 10 })),
  };
}

/**
 * Draws the overlay for the night above.
 * @param showSyncMarkers Whether "Sync Markers" is chosen.
 * @return The canvas that was drawn on.
 */
function draw(showSyncMarkers: boolean) {
  const context = canvas();
  new AlignmentOverlay().draw(context as unknown as CanvasRenderingContext2D, {
    showSyncMarkers, alignmentTargets: night, observerLat: 45, polarAlignment: null,
    projectCoords: (ra: number, dec: number) => ({ x: ra * 10, y: dec * 10, visible: true, alt: 45 }),
  } as unknown as ProjectionContext);
  return context;
}

describe('the alignment layer', () => {
  /** With "Sync Markers" not chosen, the night draws nothing at all over the sky. */
  it('draws nothing until Sync Markers is chosen', () => {
    const context = draw(false);
    expect(context.stroke).not.toHaveBeenCalled();
    expect(context.fill).not.toHaveBeenCalled();
    expect(context.fillText).not.toHaveBeenCalled();
  });

  /** The markers are one diamond each: no names, no camera boxes, no path between them. */
  it('draws one marker each, with no text, box or path', () => {
    const context = draw(true);
    expect(context.closePath).toHaveBeenCalledTimes(night.length);
    expect(context.fillText).not.toHaveBeenCalled();
    expect(context.rect).not.toHaveBeenCalled();
    expect(context.roundRect).not.toHaveBeenCalled();
    expect(context.setLineDash).not.toHaveBeenCalled();
  });

  /** Sync markers start off. */
  it('is off until chosen', () => {
    expect(DEFAULT_OVERLAY_TOGGLES.showSyncMarkers).toBe(false);
  });

  /** A marker that is not drawn cannot be clicked. */
  it('can be clicked only while drawn', () => {
    const base = {
      sources: [], targets: [], showStars: true, showMyStars: true, showEnvironment: false,
      canvasWidth: 800, canvasHeight: 600, fov: 10, lst: 10, observerLat: 41, centerAlt: 90, centerAz: 0,
      clickX: 400, clickY: 300, alignmentTargets: night,
    };
    expect(findNearestSource({ ...base, showSyncMarkers: false })).toBeNull();
    expect(findNearestSource({ ...base, showSyncMarkers: true })?.name).toBe('Sync: M 31');
  });
});

describe('the Layers menu', () => {
  /** "Sync Markers" is a layer; the tracking risk heatmap is gone. */
  it('offers Sync Markers and no tracking risk heatmap', async () => {
    const noop = (): void => undefined;
    const onToggleSyncMarkers = vi.fn();
    render(
      <PlanetariumToolbar
        showStars onToggleStars={noop} showFOV onToggleFOV={noop} showEnvironment onToggleEnvironment={noop}
        showGrid onToggleGrid={noop} showMyStars onToggleMyStars={noop} showConstellations onToggleConstellations={noop}
        showTelescope onToggleTelescope={noop} showSyncMarkers={false} onToggleSyncMarkers={onToggleSyncMarkers}
        currentFOV={10}
      />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Layers/ }));
    expect(screen.queryByRole('checkbox', { name: /Tracking Risk/ })).toBeNull();
    await user.click(screen.getByRole('checkbox', { name: 'Sync Markers' }));
    expect(onToggleSyncMarkers).toHaveBeenCalledWith(true);
  });
});
